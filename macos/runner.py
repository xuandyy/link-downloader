"""Main-thread command runner for the Mac regression CLI."""
import os
import signal
import subprocess
import tempfile
import time


def _signal_group(proc, sig, deadline):
    # On macOS a disappearing group can briefly report EPERM before ESRCH.
    while True:
        try:
            os.killpg(proc.pid, sig)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # Retry within this cleanup phase, never restart its grace period.
            proc.poll()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(.02, remaining))


def _cleanup(proc, term_grace):
    # A leader may have exited while its descendants still own files or ports.
    for sig, grace in ((signal.SIGTERM, term_grace), (signal.SIGKILL, 2)):
        deadline = time.monotonic() + grace
        if not _signal_group(proc, sig, deadline):
            proc.wait()
            return
        while time.monotonic() < deadline:
            proc.poll()  # Reap the leader so an empty group can disappear.
            if not _signal_group(proc, 0, deadline):
                proc.wait()
                return
            time.sleep(.02)
    raise OSError('测试进程组未能在限时内退出')


def run(args, *, env, cwd, timeout, term_grace=1):
    """Capture merged text, waiting for group cleanup even on Ctrl+C or timeout."""
    interrupted = False

    def interrupt(*_):
        nonlocal interrupted
        interrupted = True

    # A file avoids waiting for EOF from inherited pipes after the leader exits.
    with tempfile.TemporaryFile(dir=env.get('TMPDIR')) as output:
        # Defer Ctrl+C during startup and cleanup, including repeated interrupts.
        # A parent check terminates our group with SIGTERM. Our own command
        # runs in a new session, so forward cleanup before leaving this one.
        previous = signal.signal(signal.SIGINT, interrupt)
        previous_term = signal.signal(signal.SIGTERM, interrupt)
        try:
            proc = subprocess.Popen(args, cwd=cwd, env=env, start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + timeout
                while not interrupted and proc.poll() is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        proc.wait(timeout=min(.1, remaining))
                    except subprocess.TimeoutExpired:
                        pass
                timed_out = proc.returncode is None
            finally:
                _cleanup(proc, term_grace)
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous)
        if interrupted:
            raise KeyboardInterrupt
        output.seek(0)
        text = output.read().decode('utf-8', errors='replace')
        if timed_out:
            raise subprocess.TimeoutExpired(args, timeout, output=text)
        return subprocess.CompletedProcess(args, proc.returncode, text)
