"""Exercise the public media protocol over real pipes in an isolated environment."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SAMPLES = json.loads((HERE / 'media_protocol.json').read_text(encoding='utf-8'))


class MediaEngineTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.process = self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', str(HERE / 'media_engine.py')],
            cwd=home, env=dict(HOME=home, APPDATA=home, TMPDIR=home, NO_PROXY='*'),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        self.addCleanup(self.process.kill)

    def exchange(self, method):
        sample = SAMPLES[method]
        self.process.stdin.write(json.dumps(sample['request']).encode() + b'\n')
        self.process.stdin.flush()
        line = bytearray()
        while not line.endswith(b'\n'):
            self.assertTrue(select.select([self.process.stdout], [], [], 5)[0])
            chunk = os.read(self.process.stdout.fileno(), 4096)
            self.assertTrue(chunk, 'EOF before reply')
            line.extend(chunk)
            self.assertLessEqual(len(line), 4096)
        reply = json.loads(line.decode("utf-8"))
        # Python compares True equal to 1, but Swift decodes them differently.
        self.assertEqual(json.dumps(reply, sort_keys=True), json.dumps(sample["reply"], sort_keys=True))

    def test_eof(self):
        self.assertEqual(self.process.communicate(timeout=5), (b'', b''))
        self.assertEqual(self.process.returncode, 0)

    def test_eof_after_hello(self):
        self.exchange('hello')
        self.assertEqual(self.process.communicate(timeout=5), (b'', b''))
        self.assertEqual(self.process.returncode, 0)

    def test_shutdown_without_eof(self):
        self.exchange('hello')
        self.exchange('shutdown')
        self.assertEqual(self.process.wait(timeout=5), 0)
        self.assertEqual(self.process.communicate(timeout=5), (b'', b''))

    def test_invalid_input_diagnostic_is_private(self):
        out, err = self.process.communicate(b'{"secret":"fake-token"\n', timeout=5)
        self.assertEqual(out, b'')
        self.assertNotEqual(self.process.returncode, 0)
        self.assertTrue(err)
        self.assertNotIn(b'fake-token', err)
        self.assertNotIn(str(HERE).encode(), err)

    def test_incompatible_handshake(self):
        out, err = self.process.communicate(
            b'{"id":1,"method":"hello","params":{"major":2}}\n', timeout=5)
        self.assertEqual(json.loads(out), {'id': 1, 'error': {'code': 'incompatible_version'}})

    def test_request_errors_are_correlated(self):
        self.exchange('hello')
        out, err = self.process.communicate(
            b'{"id":9,"method":"future"}\n{"id":10}\n{"method":"shutdown"}\n'
            b'{"id":11,"method":"shutdown","optional":true}\n', timeout=5)
        self.assertEqual([json.loads(line) for line in out.splitlines()], [
            {'id': 9, 'error': {'code': 'unknown_method'}},
            {'id': 10, 'error': {'code': 'invalid_request'}},
            {'id': None, 'error': {'code': 'invalid_request'}},
            {'id': 11, 'result': True}])

    def test_stalled_reader_disconnects(self):
        self.exchange('hello')
        os.set_blocking(self.process.stdin.fileno(), False)
        data = b'{"id":42,"method":"hello","params":{"major":1}}\n' * 20000
        while data and select.select([], [self.process.stdin], [], 1)[1]:
            try:
                data = data[os.write(self.process.stdin.fileno(), data):]
            except BrokenPipeError:
                break
        self.assertNotEqual(self.process.wait(timeout=6), 0)
