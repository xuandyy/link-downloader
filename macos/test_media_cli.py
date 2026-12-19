"""Exercise the built Swift CLI against an isolated real engine."""
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'macos/Swift/.build/debug/media-cli'


class CLITest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.start()

    def start(self):
        self.cli = self.enterContext(subprocess.Popen(
            [CLI], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=ROOT, env=dict(HOME=str(self.home), APPDATA=str(self.home), TMPDIR=str(self.home),
                               NO_PROXY='*'), bufsize=0))
        self.addCleanup(self.cli.kill)
        self.buffer = bytearray()
        self.assertEqual(self.receive()['result']['major'], 1)

    def receive(self, timeout=15):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            remaining = deadline - time.monotonic()
            self.assertGreater(remaining, 0)
            self.assertTrue(select.select([self.cli.stdout], [], [], remaining)[0], 'CLI timeout')
            chunk = os.read(self.cli.stdout.fileno(), 65536)
            self.assertTrue(chunk, 'unexpected EOF')
            self.buffer.extend(chunk)
        line, _, self.buffer = self.buffer.partition(b'\n')
        return json.loads(line)

    def engine_pid(self):
        return int(subprocess.check_output(['/usr/bin/pgrep', '-P', str(self.cli.pid)], timeout=3))

    def test_kill_client(self):
        pid = self.engine_pid()
        self.cli.kill()
        self.cli.wait(timeout=5)
        self.assert_gone(pid)

    def assert_gone(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(.02)
        self.fail('engine survived client')

    def test_kill_engine(self):
        os.kill(self.engine_pid(), 9)
        self.assertNotEqual(self.cli.wait(timeout=5), 0)
        self.assertIn(b'unknown_outcome', self.cli.stderr.read())

    def test_cli_reader_stops(self):
        pid = self.engine_pid()
        fd = self.cli.stdin.fileno()
        os.set_blocking(fd, False)
        lines = b'{"id":4,"method":"hello","params":{"major":1}}\n' * 20000
        while lines and select.select([], [fd], [], 1)[1]:
            try:
                lines = lines[os.write(fd, lines):]
            except BrokenPipeError:
                break
        self.assertNotEqual(self.cli.wait(timeout=10), 0)
        self.assertIn(b'unknown_outcome', self.cli.stderr.read())
        self.assert_gone(pid)
