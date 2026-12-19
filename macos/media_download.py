"""Translate upstream task ownership and worker completion to protocol events."""
import copy
import os
from pathlib import Path
import threading
import time

from app import core
from macos.media_core import MediaError


class Downloads:
    def __init__(self, settings):
        self.active = {}
        self.lock = threading.RLock()
        self.manager = core.DownloadManager(lambda: settings, self._updated, lambda *args: None)

    def start(self, video, option, directory, task_id, update):
        folder = Path(directory)
        if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK | os.X_OK):
            raise MediaError('unsafe_destination')
        # Upstream can rewrite stream URLs on retry. A second download of the
        # same selection must never share mutable stream metadata with the first.
        task = core.DownloadTask(copy.deepcopy(video), option, str(folder))
        with self.lock:
            if len(self.active) >= 32:
                raise MediaError('busy')
            self.active[task] = task_id, update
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
                if task.status == core.DONE and task.outputs:
                    event.update(status='delivered', path=task.filepath)
                else:
                    event.update(status='failed', code='download_failed')
            update(event)

    def close(self):
        self.manager.pause_for_exit()
        with self.lock:
            pending = list(self.active)
        deadline = time.monotonic() + 3
        for task in pending:
            if not task._settled.wait(max(0, deadline - time.monotonic())):
                raise TimeoutError("Media worker did not stop")
