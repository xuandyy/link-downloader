"""Translate upstream task ownership and worker completion to protocol events."""
import copy
import os
from pathlib import Path
import threading
import time
import tempfile

from app import core, fastdl
from app.task_files import TaskFiles, signature
from macos.media_core import MediaError


class _OwnedFiles(TaskFiles):
    """Do not adopt a replacement when upstream collects files after cancellation."""
    def __init__(self, directory):
        super().__init__(directory)
        self.opened_files = {}
        self.changed = False

    def open_part(self, path, mode):
        # A retry may reopen the same name using wb. Verify the descriptor
        # before truncating or appending, even if the path was swapped.
        path = os.path.abspath(path)
        with self._lock:
            previous = self.opened_files.get(path)
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
            if previous is None:
                flags |= os.O_CREAT | os.O_EXCL
            if mode == 'ab':
                flags |= os.O_APPEND
            try:
                fd = os.open(path, flags, 0o600)
            except OSError:
                self.changed = True
                raise MediaError('ownership_changed') from None
            try:
                stat = os.fstat(fd)
                identity = [stat.st_dev, stat.st_ino]
                if (previous is not None and previous != identity) or not self._inside(path):
                    self.changed = True
                    raise MediaError('ownership_changed')
                if mode == 'wb':
                    os.ftruncate(fd, 0)
                self.opened_files[path] = identity
                return os.fdopen(fd, mode)
            except BaseException:
                os.close(fd)
                raise

    def verify_part(self, path, fd):
        stamp = signature(path)
        opened = os.fstat(fd)
        if (not stamp or stamp[:2] != [opened.st_dev, opened.st_ino] or opened.st_nlink != 1
                or self.opened_files.get(os.path.abspath(path)) != stamp[:2] or not self._inside(path)):
            self.changed = True
            raise MediaError('ownership_changed')

    def move_part(self, source, target):
        source, target = map(os.path.abspath, (source, target))
        with self._lock:
            stamp = signature(source)
            if (not stamp or self.opened_files.get(source) != stamp[:2]
                    or not self._inside(source) or not self._inside(target)):
                self.changed = True
                raise MediaError('ownership_changed')
            with open(source, 'rb') as stream:
                if fastdl.is_page(stream.read(512)):
                    raise MediaError('invalid_media')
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

    def finished(self, path, *, changed=False):
        if not changed:
            stamp = signature(path)
            if not stamp or self.opened_files.get(os.path.abspath(path)) != stamp[:2]:
                self.changed = True
                raise MediaError('ownership_changed')
        super().finished(path, changed=changed)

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
    def _build_opts(self, task, logger):
        options = super()._build_opts(task, logger)
        # FastHttpFD may remove files by name on Range fallback even with
        # one connection when a partial exists. Keep the guarded HTTP path.
        options['mac_connections'] = options.pop('vd_connections', 1)
        options['vd_cancel_http'] = options['vd_should_stop']
        return options

    def _worker(self, task):
        _current.task = task
        try:
            super()._worker(task)
        finally:
            del _current.task


def _install_hooks():
    """Bind yt-dlp operations to the current upstream worker, only in this interpreter."""
    from yt_dlp.postprocessor import ffmpeg
    from macos import media_transfer
    media_transfer.install(_current)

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
        task = getattr(_current, 'task', None)
        if task and filename.endswith('.part') and open_mode in ('ab', 'wb'):
            return task.files.open_part(filename, open_mode), filename
        return original_open(self, filename, open_mode)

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
