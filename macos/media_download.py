"""Translate upstream task ownership and worker completion to protocol events."""
import copy
import os
from pathlib import Path
import threading
import time
import tempfile

from app import core
from app.task_files import TaskFiles, signature
from macos.media_core import MediaError


class _OwnedFiles(TaskFiles):
    """Do not adopt a replacement when upstream collects files after cancellation."""
    def __init__(self, directory):
        super().__init__(directory)
        self.opened_files = {}
        self.changed = False

    def opened(self, path, stream):
        stat = os.fstat(stream.fileno())
        with self._lock:
            self.opened_files[os.path.abspath(path)] = [stat.st_dev, stat.st_ino]

    def move_part(self, source, target):
        source, target = map(os.path.abspath, (source, target))
        with self._lock:
            stamp = signature(source)
            if (not stamp or self.opened_files.get(source) != stamp[:2]
                    or not self._inside(source) or not self._inside(target)):
                self.changed = True
                raise MediaError('ownership_changed')
            try:
                os.link(source, target, follow_symlinks=False)
            except FileExistsError:
                self.changed = True
                raise MediaError('ownership_changed') from None
            if signature(target) != stamp or signature(source) != stamp:
                self.changed = True
                raise MediaError('ownership_changed')
            os.unlink(source)
            self.opened_files[target] = self.opened_files.pop(source)

    def remember(self, path):
        # Upstream collect() also finds sidecars by name. A matching name
        # alone is never evidence that this task created the file.
        with self._lock:
            stamp = signature(path)
            if not stamp:
                return
            if self.opened_files.get(path) != stamp[:2]:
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

    merge = ffmpeg.FFmpegMergerPP.run

    def guarded_merge(self, info):
        task = getattr(_current, 'task', None)
        if not task:
            return merge(self, info)
        files = task.files
        target = Path(info['filepath'])
        inputs = {path: signature(path) for path in info['__files_to_merge']}
        for path, stamp in inputs.items():
            if not stamp or files.opened_files.get(os.path.abspath(path)) != stamp[:2]:
                files.changed = True
                raise MediaError('ownership_changed')
        # Let yt-dlp perform its normal mux in a fresh directory. Its final
        # rename would otherwise replace an occupied staging name on Darwin.
        private = Path(tempfile.mkdtemp(prefix='.merge-', dir=target.parent))
        output = private / target.name
        try:
            merge(self, dict(info, filepath=str(output)))
            if any(signature(path) != stamp for path, stamp in inputs.items()):
                files.changed = True
                raise MediaError('ownership_changed')
            stamp = signature(output)
            if not stamp:
                raise MediaError('merge_failed')
            try:
                os.link(output, target, follow_symlinks=False)
            except FileExistsError:
                files.changed = True
                raise MediaError('ownership_changed') from None
            files.opened_files[str(target)] = stamp[:2]
            if signature(output) == stamp:
                output.unlink()
        finally:
            try:
                private.rmdir()
            except OSError:
                pass  # Never recursively delete an interrupted merge.
        # TaskFiles cleans the original streams after checking their identity.
        return [], info

    ffmpeg.FFmpegMergerPP.run = guarded_merge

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
            task.files.opened(path, stream)
        return stream, path

    original_rename = FileDownloader.try_rename

    def tracked_rename(self, source, target):
        task = getattr(_current, 'task', None)
        if task and source.endswith('.part') and source != target:
            return task.files.move_part(source, target)
        return original_rename(self, source, target)

    FileDownloader.try_rename = tracked_rename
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
                    event.update(status='failed', code='ownership_changed' if task.files.changed else 'download_failed')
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
            # The manager signals settlement just before its last callback.
            # Complete the notification here if that callback has not run yet.
            with self.lock:
                if task in self.active:
                    if task.status == core.PAUSED:
                        key, update = self.active.pop(task)
                        update(dict(taskId=key, status='failed', code='interrupted'))
                    else:
                        self._updated(task)
