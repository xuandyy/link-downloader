"""Exercise real process trees without touching the invoking process group."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
from macos.scripts.runner import run


CHILD = """
import os, signal, time
from pathlib import Path
def on_term(*_):
    Path('term').touch()
signal.signal(signal.SIGTERM, on_term)
Path('child').write_text(str(os.getpid()))
time.sleep(20)
"""

PARENT = """
import os, subprocess, sys, time
from pathlib import Path
Path('parent').write_text(str(os.getpid()))
subprocess.Popen([sys.executable, '-I', '-c', sys.argv[1]],
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
while not Path('child').exists():
    time.sleep(.01)
print('ready', flush=True)
if sys.argv[2] == 'wait':
    time.sleep(20)
"""


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.tree = [sys.executable, '-I', '-c', PARENT, CHILD, 'wait']

    def execute(self, args, timeout=3):
        return run(args, env={'FIXTURE': 'sample'}, cwd=self.cwd, timeout=timeout)

    def test_status_and_combined_output(self):
        result = self.execute([sys.executable, '-I', '-c',
                               "import os, sys; print(os.environ['FIXTURE'], flush=True); "
                               "print('details', file=sys.stderr); sys.exit(3)"])
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout, 'sample\ndetails\n')

    def test_failed_start(self):
        initial = signal.getsignal(signal.SIGINT)
        with self.assertRaises(FileNotFoundError):
            self.execute([self.cwd / 'missing'])
        self.assertIs(signal.getsignal(signal.SIGINT), initial)

    def test_transient_permission_error_during_group_teardown(self):
        killpg = os.killpg
        calls = []

        def signal_group(pid, sig):
            calls.append(pid)
            if len(calls) == 1:
                raise PermissionError
            killpg(pid, sig)

        with patch.object(os, 'killpg', signal_group):
            self.assertEqual(self.execute([sys.executable, '-I', '-c', 'pass']).returncode, 0)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(len(set(calls)), 1)

    def test_timeout_survives_group_probe_permission_race(self):
        killpg = os.killpg
        denials = []

        def probe(pid, sig):
            if sig == 0 and len(denials) < 3:
                denials.append(pid)
                raise PermissionError
            killpg(pid, sig)

        with patch.object(os, 'killpg', probe):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.execute([sys.executable, '-I', '-c', 'import time; time.sleep(5)'], timeout=.5)
        self.assertTrue(denials)
        with self.assertRaises(ProcessLookupError):
            killpg(denials[0], 0)

    def test_persistent_group_permission_error_is_reported(self):
        # Use a command that exits on its own. Never strand a live child
        # when simulating a process group we cannot signal.
        with patch.object(os, 'killpg', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                run([sys.executable, '-I', '-c', 'pass'], cwd=self.cwd, env={}, timeout=3, term_grace=.1)

    def assert_reaped(self):
        self.assertTrue((self.cwd / 'term').exists(), 'SIGTERM was not delivered')
        for name in ('parent', 'child'):
            pid = int((self.cwd / name).read_text())
            with self.assertRaises(ProcessLookupError, msg=name):
                os.kill(pid, 0)

    def test_timeout_kills_stubborn_descendant_but_spares_sibling(self):
        with subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(15)']) as sibling:
            try:
                with self.assertRaises(subprocess.TimeoutExpired) as error:
                    self.execute(self.tree, timeout=1)
                self.assertIn('ready', error.exception.output)
                self.assert_reaped()
                self.assertIsNone(sibling.poll())
            finally:
                sibling.terminate()

    def test_successful_command_leaves_no_orphan(self):
        self.tree[-1] = 'exit'
        self.assertEqual(self.execute(self.tree).returncode, 0)
        self.assert_reaped()

    def test_interrupt_reaps_processes_before_propagating(self):
        wrapper = """
import os, sys
from macos.scripts.runner import run
try:
    run(sys.argv[2:], env=os.environ, cwd=sys.argv[1], timeout=10)
except KeyboardInterrupt:
    sys.exit(130)
"""
        args = [sys.executable, '-B', '-c', wrapper, self.cwd, *self.tree]
        with subprocess.Popen(args, cwd=ROOT) as controller:
            try:
                deadline = time.monotonic() + 4
                while not (self.cwd / 'child').exists():
                    self.assertIsNone(controller.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                controller.send_signal(signal.SIGINT)
                # Repeat during the grace period while the child ignores TERM.
                while not (self.cwd / 'term').exists():
                    self.assertIsNone(controller.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                controller.send_signal(signal.SIGINT)
                self.assertEqual(controller.wait(timeout=5), 130)
                self.assert_reaped()
            finally:
                if controller.poll() is None:
                    controller.terminate()


if __name__ == '__main__':
    unittest.main()
