"""The real CLI must stop cold probes, including their inherited writers."""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import tempfile
import time
import unittest

from macos.media_samples import MediaSamples
from macos.test_media_cli import CLI, ROOT
from macos.test_media_engine import SAMPLES


class MediaLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = self.home / 'repo'
        (root / 'macos').mkdir(parents=True)
        for source in (ROOT / 'macos').glob('media_*.py'):
            (root / 'macos' / source.name).write_bytes(source.read_bytes())
        for name in ('app', '.venv-macos'):
            (root / name).symlink_to(ROOT / name)
        tools = root / 'ffmpeg'
        tools.mkdir()
        self.marker = self.home / 'started'
        self.late = self.home / 'late'
        # Substitute only the commands yt-dlp runs during the first DASH parse.
        # A grandchild holds inherited pipes and would write after shutdown.
        for name in ('ffmpeg', 'ffprobe'):
            tool = tools / name
            tool.write_text(f"""#!/bin/sh
(/bin/sleep 8 && echo late >> {shlex.quote(str(self.late))}) &
echo $$ $! >> {shlex.quote(str(self.marker))}
wait
""")
            tool.chmod(0o700)
            (tools / (name + '.exe')).symlink_to(name)
        self.samples = self.enterContext(MediaSamples())
        self.sibling = self.enterContext(subprocess.Popen(['/bin/sleep', '30']))
        self.addCleanup(self.sibling.kill)
        self.cli = self.enterContext(subprocess.Popen(
            [CLI], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=root, env=dict(HOME=str(self.home), APPDATA=str(self.home), TMPDIR=str(self.home),
                               NO_PROXY='*'), bufsize=0))
        self.addCleanup(self.cli.kill)
        parse = dict(SAMPLES['interrupted']['request'], params=dict(url=self.samples.dash()))
        self.cli.stdin.write(json.dumps(parse).encode() + b'\n')
        deadline = time.monotonic() + 10
        while not self.marker.exists() or not self.marker.read_text().endswith('\n'):
            self.assertLess(time.monotonic(), deadline, 'cold probe did not start')
            time.sleep(.02)
        self.engine = int(subprocess.check_output(['/usr/bin/pgrep', '-P', str(self.cli.pid)], timeout=3))
        self.assertEqual(os.getpgid(self.engine), self.engine)
        self.assertNotEqual(os.getpgid(self.sibling.pid), self.engine)
        self.addCleanup(self.cleanup_group)

    def cleanup_group(self):
        # On a failed test, only clean up the isolated group we just verified.
        try:
            os.killpg(self.engine, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def assert_stopped(self):
        self.assertIsNone(self.sibling.poll())
        self.assertFalse(self.late.exists())
        deadline = time.monotonic() + 5
        while True:
            try:
                os.killpg(self.engine, 0)
            except ProcessLookupError:
                break
            self.assertLess(time.monotonic(), deadline, 'engine or managed helper still alive')
            time.sleep(.02)
        for pid in self.marker.read_text().split():
            with self.assertRaises(ProcessLookupError):
                os.kill(int(pid), 0)
        self.assertFalse(self.late.exists())

    def test_shutdown_during_cold_probe(self):
        lines = [SAMPLES['busy']['request'], dict(id=2, method='shutdown')]
        data, err = self.cli.communicate(b''.join(json.dumps(x).encode() + b'\n' for x in lines), timeout=6)
        self.assertEqual((self.cli.returncode, err), (0, b''))
        self.assertEqual([json.loads(line) for line in data.splitlines()][1:], [
            SAMPLES['interrupted']['reply'],
            SAMPLES['busy']['reply'],
            *SAMPLES['interrupted']['events'],
            dict(id=2, result=True)])
        self.assert_stopped()

    def test_eof_during_cold_probe(self):
        data, err = self.cli.communicate(timeout=6)
        self.assertEqual((self.cli.returncode, err), (0, b''))
        self.assertEqual(json.loads(data.splitlines()[-1]), dict(id=23, result=True))
        self.assert_stopped()

    def test_client_death_during_cold_probe(self):
        self.cli.kill()
        self.cli.wait(timeout=3)
        self.assert_stopped()

    def test_engine_death_during_cold_probe(self):
        os.kill(self.engine, signal.SIGKILL)
        self.assertNotEqual(self.cli.wait(timeout=6), 0)
        self.assertIn(b'unknown_outcome', self.cli.stderr.read())
        self.assert_stopped()
