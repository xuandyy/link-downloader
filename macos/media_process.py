"""Lifetime of external tools in one dedicated macOS engine interpreter."""
import ctypes
import os
import signal
import subprocess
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
    """Keep all helpers in the engine's group, also reachable by Swift on SIGKILL."""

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
        if os.getpgrp() != self.group:
            raise OSError('Lost media process group')
        if _alone(self.group):
            return
        # A caught signal reverts to its default disposition on exec. The
        # engine stays up to verify exit *before* acknowledging shutdown.
        signal.signal(signal.SIGTERM, lambda *_: None)
        os.killpg(self.group, signal.SIGTERM)
        deadline = time.monotonic() + 1
        while not _alone(self.group):
            if time.monotonic() > deadline:
                # Fail closed even if the CLI is already dead. No positive
                # acknowledgement when shutdown could not be verified.
                os.killpg(self.group, signal.SIGKILL)
                raise TimeoutError('Media helpers did not exit')
            time.sleep(.01)
