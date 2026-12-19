"""Translate upstream task ownership and worker completion to protocol events."""
import copy
import os
from pathlib import Path
import threading
import time

from app import core
from app.task_files import TaskFiles, signature
from macos.media_core import MediaError


class _OwnedFiles(TaskFiles):
    """Do not adopt a replacement when upstream collects files after cancellation."""
    def __init__(self, directory):
        super().__init__(directory)
        self.opened_files = set()
        self.changed = False

    def opened(self, stream):
        stat = os.fstat(stream.fileno())
        with self._lock:
            self.opened_files.add((stat.st_dev, stat.st_ino))

    def remember(self, path):
        # Upstream collect() also finds sidecars by name. A matching name
        # alone is never evidence that this task created the file.
        with self._lock:
            stamp = signature(path)
            if not stamp:
                return
            if tuple(stamp[:2]) not in self.opened_files:
                self.changed = True
                return
            if self._inside(path):
                self._files[path] = stamp


_current = threading.local()


class _Manager(core.DownloadManager):
    def _worker(self, task):
        _current.task = task
        try:
            super()._worker(task)
        finally:
            del _current.task


def _install_hooks():
    """Bind yt-dlp operations to the current upstream worker, only in this interpreter."""
    from yt_dlp.postprocessor import ffmpeg

    class ManagedProcess(ffmpeg.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            task = getattr(_current, 'task', None)
            if task:
                task.media_process = self
                if task._stop:
                    self.kill()

    from yt_dlp.downloader.common import FileDownloader
    original_open = FileDownloader.sanitize_open

    def tracked_open(self, filename, open_mode):
        stream, path = original_open(self, filename, open_mode)
        task = getattr(_current, 'task', None)
        if task and path.endswith('.part') and ('a' in open_mode or 'w' in open_mode):
            task.files.opened(stream)
        return stream, path

    FileDownloader.sanitize_open = tracked_open
    ffmpeg.Popen = ManagedProcess


def _stop_tool(task):
    process = getattr(task, 'media_process', None)
    if process and task._stop:
        process.kill()


class Downloads:
    def __init__(self, settings):
        self.installed = False
        self.active = {}
        self.lock = threading.RLock()
        self.manager = _Manager(lambda: settings, self._updated, lambda *args: None)

    def start(self, video, option, directory, task_id, update):
        folder = Path(directory)
        if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK | os.X_OK):
            raise MediaError('unsafe_destination')
        # Upstream can rewrite stream URLs on retry. A second download of the
        # same selection must never share mutable stream metadata with the first.
        task = core.DownloadTask(copy.deepcopy(video), option, str(folder))
        task.files = _OwnedFiles(str(folder))
        with self.lock:
            if len(self.active) >= 32:
                raise MediaError('busy')
            self.active[task] = task_id, update
        if not self.installed:
            _install_hooks()
            self.installed = True
        self.manager.add(task)

    def _updated(self, task):
        with self.lock:
            if task not in self.active:
                return
            task_id, update = self.active[task]
            event = dict(taskId=task_id, status='progress', progress=task.progress,
                         post=task.post, post_eta=task.post_eta)
            # _settled is signalled only after the worker releases its slot
            # and completes file operations. 100% can still mean postprocessing.
            if task.status in (core.DONE, core.FAILED, core.CANCELED, core.EXISTS) and task._settled.is_set():
                self.manager.remove(task)
                del self.active[task]
                if task.status == core.CANCELED:
                    event.update(status="cancelled")
                    if task.files.changed:
                        event.update(code="ownership_changed")
                elif task.status == core.DONE and task.outputs:
                    event.update(status='delivered', path=task.filepath)
                else:
                    event.update(status='failed', code='download_failed')
            update(event)

    def cancel(self, task_id):
        with self.lock:
            for task, (key, _) in self.active.items():
                if key == task_id and task.status in (core.QUEUED, core.RUNNING, core.MERGING):
                    self.manager.cancel(task)
                    _stop_tool(task)
                    return
        raise MediaError("invalid_task")

    def close(self):
        self.manager.pause_for_exit()
        with self.lock:
            pending = list(self.active)
        for task in pending:
            _stop_tool(task)
        deadline = time.monotonic() + 3
        for task in pending:
            if not task._settled.wait(max(0, deadline - time.monotonic())):
                raise TimeoutError("Media worker did not stop")
