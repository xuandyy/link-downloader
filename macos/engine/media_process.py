"""Lifetime of external tools in one dedicated macOS engine interpreter."""
from contextlib import closing
import ctypes
import os
import select
import signal
import subprocess
import sys
import threading
import time


def _alone(group):
    # libproc.h, sys/proc_info.h. Two slots suffice to distinguish the group
    # leader alone from a group with workers, even after their parent exits.
    pids = (ctypes.c_int * 2)()
    n = ctypes.CDLL(None).proc_listpids(2, group, pids, ctypes.sizeof(pids))  # PROC_PGRP_ONLY
    if n <= 0:
        raise OSError('Cannot verify media process group')
    return n == ctypes.sizeof(ctypes.c_int) and pids[0] == group


class ToolGroup:
    """Keep cold probes in the engine group and close the gate to new launches."""

    def __init__(self):
        self.group = os.getpid()
        if os.getpgrp() != self.group:
            os.setpgid(0, 0)
        if not _alone(self.group):
            raise OSError('Expected a dedicated media process group')
        self.lock = threading.Lock()
        self.closed = False

        # Match app.proc_job's interception point. In particular, yt-dlp's
        # first version probe runs before any downloader task exists.
        start = subprocess.Popen.__init__

        def guarded(process, *args, **kwargs):
            with self.lock:
                if self.closed:
                    raise OSError('Media session closing')
                if kwargs.get('start_new_session') or kwargs.get('process_group') not in (None, -1):
                    raise OSError('Detached media tool')
                start(process, *args, **kwargs)

        subprocess.Popen.__init__ = guarded

    def close(self):
        # Serialize the last spawn with closure. Descendants can inherit pipes
        # and continue writing even when the original Popen has already exited.
        with self.lock:
            self.closed = True
        _stop_group(self.group)


def _stop_group(group, direct=None):
    # Only the current leader may signal its own group. Its PID cannot be
    # reused until this cleanup completes, even if an intermediate tool died.
    if group != os.getpid() or os.getpgrp() != group:
        raise OSError('Lost media process group')
    if _alone(group):
        return
    signal.signal(signal.SIGTERM, lambda *_: None)
    os.killpg(group, signal.SIGTERM)
    deadline = time.monotonic() + 1
    while not _alone(group):
        if direct is not None:
            direct.poll()  # Reap our own child during cancellation.
        if time.monotonic() > deadline:
            # No positive acknowledgement when orderly shutdown fails.
            os.killpg(group, signal.SIGKILL)
            raise TimeoutError('Media helpers did not exit')
        time.sleep(.01)


class ManagedTool(subprocess.Popen):
    """One invocation with an independent cancellation and completion boundary."""

    def __init__(self, args, *, pass_fds=(), monotonic=time.monotonic, sleep=time.sleep, **kwargs):
        self._monotonic = monotonic
        self._sleep = sleep
        # Only the engine owns the write end. Its death and explicit cancellation
        # both wake the invocation leader, even if the engine cannot run finally.
        control, sender = os.pipe()
        self._stop = os.fdopen(sender, 'wb', buffering=0)
        try:
            launcher = [sys.executable, '-I', '-B', __file__, str(control),
                        ','.join(map(str, pass_fds)), *args]
            super().__init__(launcher, pass_fds=(control, *pass_fds), **kwargs)
        except BaseException:
            self._stop.close()
            raise
        finally:
            os.close(control)

    def kill(self):
        self._stop.close()

    def __exit__(self, *args):
        self._stop.close()
        super().__exit__(*args)
        # Escalation may kill the group leader along with the command.
        # Once reaped, its PID is no longer ours. Only probe the group.
        if self.returncode:
            deadline = self._monotonic() + 1
            while True:
                try:
                    os.killpg(self.pid, 0)
                except ProcessLookupError:
                    break
                except PermissionError:
                    pass  # Darwin can report EPERM briefly while exiting.
                if self._monotonic() >= deadline:
                    from macos.engine.media_core import MediaError
                    raise MediaError('unknown_outcome')
                self._sleep(.01)


def _invoke(control, handles, command):
    # A child can close a marker pipe and retain a writable file or mapping.
    # Keep the group leader alive until even reparented descendants have gone.
    os.setpgid(0, 0)
    with closing(select.kqueue()) as events:
        events.control([
            select.kevent(control, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
            select.kevent(signal.SIGCHLD, filter=select.KQ_FILTER_SIGNAL, flags=select.KQ_EV_ADD),
        ], 0, 0)
        if events.control(None, 1, 0):
            return 1
        proc = subprocess.Popen(command, pass_fds=handles)
        try:
            while proc.poll() is None:
                if any(e.filter == select.KQ_FILTER_READ for e in events.control(None, 2)):
                    return 1
            return 0 if proc.returncode == 0 else 1
        finally:
            _stop_group(os.getpid(), proc)


if __name__ == '__main__':
    descriptors = [int(fd) for fd in sys.argv[2].split(',') if fd]
    raise SystemExit(_invoke(int(sys.argv[1]), descriptors, sys.argv[3:]))
