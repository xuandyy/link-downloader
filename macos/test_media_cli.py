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

    def send(self, method, **params):
        self.sequence = getattr(self, 'sequence', 100) + 1
        request = dict(id=self.sequence, method=method, params=params)
        self.cli.stdin.write(json.dumps(request).encode() + b'\n')
        return self.sequence

    def test_unsupported_link(self):
        rid = self.send('parse', url='file:///fake')
        self.assertEqual(self.receive(), {'id': rid, 'error': {'code': 'unsupported_url'}})

    def samples(self):
        from macos.media_samples import MediaSamples
        return self.enterContext(MediaSamples())

    def parse(self, url):
        rid = self.send('parse', url=url)
        self.assertEqual(self.receive(), {'id': rid, 'result': {'accepted': True}})
        items = []
        while True:
            message = self.receive()
            self.assertEqual(message['id'], rid)
            if message['event'] == 'parse_end':
                self.assertNotIn('code', message)
                self.assertEqual(message['count'], len(items))
                return items
            self.assertEqual(message['event'], 'item')
            self.assertTrue(message['formats'][0]['formatId'])
            self.assertTrue(message['resultId'])
            items.append(message)

    def test_parse(self):
        item, = self.parse(self.samples().url('clip.mp4'))
        self.assertTrue(item['title'])

    def test_multi_and_release(self):
        first, second = self.parse(self.samples().url('multi.html'))
        self.assertNotEqual(first['resultId'], second['resultId'])
        rid = self.send('release', resultId=first['resultId'])
        self.assertEqual(self.receive(), dict(id=rid, result=True))
        rid = self.send('release', resultId=first['resultId'])
        self.assertEqual(self.receive(), dict(id=rid, error=dict(code='invalid_selection')))

    def test_empty_selection(self):
        samples = self.samples()
        (samples.root / 'empty.html').write_text('<title>No media</title>')
        rid = self.send('parse', url=samples.url('empty.html'))
        self.assertTrue(self.receive()['result']['accepted'])
        end = self.receive()
        self.assertEqual(end, dict(id=rid, event='parse_end', count=0, code='parse_failed'))

    def download(self, item, directory):
        rid = self.send('download', resultId=item['resultId'],
                        formatId=item['formats'][0]['formatId'], directory=str(directory))
        reply = self.receive()
        self.assertEqual(reply['id'], rid)
        self.assertIn('result', reply)
        return reply['result']['taskId']

    def completed(self, task):
        seen = False
        while True:
            message = self.receive()
            self.assertEqual(message['taskId'], task)
            if message['status'] == 'progress':
                self.assertGreaterEqual(message['progress'], 0)
                self.assertLessEqual(message['progress'], 1)
                seen = True
                continue
            self.assertEqual(message['status'], 'delivered', message)
            self.assertTrue(seen)
            return Path(message['path'])

    def test_single_file(self):
        import hashlib
        samples = self.samples()
        item, = self.parse(samples.url('clip.mp4'))
        folder = self.home / '中文 目录'
        folder.mkdir()
        target = self.completed(self.download(item, folder))
        self.assertEqual(target.parent, folder)
        self.assertEqual(hashlib.sha256(target.read_bytes()).digest(),
                         hashlib.sha256((samples.root / 'clip.mp4').read_bytes()).digest())
        self.assertEqual(list(folder.iterdir()), [target])
        subprocess.run([ROOT / 'ffmpeg/ffmpeg', '-v', 'error', '-xerror', '-nostdin',
                        '-i', target, '-f', 'null', '-'], check=True, timeout=10)

    def test_no_overwrite(self):
        samples = self.samples()
        item, = self.parse(samples.url('clip.mp4'))
        original = self.completed(self.download(item, self.home))
        original.write_bytes(b'personal')
        second = self.completed(self.download(item, self.home))
        self.assertEqual(original.read_bytes(), b'personal')
        self.assertNotEqual(original, second)
        self.assertEqual(second.read_bytes(), (samples.root / 'clip.mp4').read_bytes())

    def test_unsafe_destination(self):
        samples = self.samples()
        item, = self.parse(samples.url('clip.mp4'))
        folder = self.home / 'locked'
        folder.mkdir(mode=0o500)
        self.addCleanup(folder.chmod, 0o700)
        rid = self.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                        directory=str(folder))
        self.assertEqual(self.receive(), dict(id=rid, error=dict(code='unsafe_destination')))
        self.assertFalse(list(folder.iterdir()))
