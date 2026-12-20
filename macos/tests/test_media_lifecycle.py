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

from macos.tests.media_samples import MediaSamples
from macos.tests.test_media_cli import CLI, ROOT
from macos.tests.test_media_engine import SAMPLES


class MediaLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = self.home / 'repo'
        (root / 'macos/engine').mkdir(parents=True)
        for source in (ROOT / 'macos/engine').glob('media_*.py'):
            (root / 'macos/engine' / source.name).write_bytes(source.read_bytes())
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
                               NO_PROXY='*', VD_MEDIA_LOOPBACK_ONLY='1'), bufsize=0))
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
        self.group_gone = False
        self.addCleanup(self.cleanup_group)

    def cleanup_group(self):
        # On a failed test, only clean up the isolated group we just verified.
        if self.group_gone:
            return  # Its numeric ID may have been reused.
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
                self.group_gone = True
                break
            except PermissionError:
                # Darwin can report EPERM while the group is disappearing.
                # Keep probing against the original deadline. Only ESRCH proves exit.
                if time.monotonic() >= deadline:
                    raise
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


class InheritedWriterTest(unittest.TestCase):
    def setUp(self):
        import sys
        from macos.tests import test_media_cli
        self.client = client = test_media_cli.CLITest()
        self.addCleanup(client.doCleanups)
        client.setUp()
        root = client.isolated_tools()
        tools = root / 'ffmpeg'
        (tools / 'ffprobe').symlink_to(ROOT / 'ffmpeg/ffprobe')
        for name in ('ffmpeg', 'ffprobe'):
            (tools / (name + '.exe')).symlink_to(name)
        self.marker = root / 'writer'
        self.block = root / 'block'
        wrapper = tools / 'ffmpeg'
        wrapper.write_text(f"""#!/bin/sh
case " $* " in
    *" -i "*" -i "*) ;;
    *) exec {shlex.quote(str(ROOT / 'ffmpeg/ffmpeg'))} "$@" ;;
esac
exec {shlex.quote(sys.executable)} -I -B - "$@" <<'PYTHON'
import os, sys, time
args = sys.argv[1:]
marker = {str(self.marker)!r}
output = int(args[-2])
if os.path.exists(marker):
    marker += '.peer'
if not os.fork():
    # Simulate a writer that outlives the tool. Hold the actual output fd
    # but no pipes which an implementation might rely upon for tracking.
    os.closerange(3, output)
    os.closerange(output + 1, 1024)
    os.pwrite(output, b'', 0)
    with open(marker, 'w') as f:
        print(os.getpid(), file=f)
    time.sleep(10)
    os._exit(0)
while not os.path.exists(marker):
    time.sleep(.01)
if os.path.exists({str(self.block)!r}):
    for _ in range(500):
        if os.path.exists(marker+'.resume'):
            break
        time.sleep(.02)
tool = {str(ROOT / 'ffmpeg/ffmpeg')!r}
os.execv(tool, [tool, *args])
PYTHON
""")
        wrapper.chmod(0o700)
        client.start(root)
        self.item, = client.parse(client.samples().dash())
        self.folder = client.home / 'output'
        self.folder.mkdir()

    def start(self, blocked=False):
        if blocked:
            self.block.touch()
        tid = self.client.download(self.item, self.folder)
        deadline = time.monotonic() + 8
        while not self.marker.exists() or not self.marker.read_text().endswith('\n'):
            self.assertLess(time.monotonic(), deadline, 'inherited writer not started')
            time.sleep(.02)
        self.writer = int(self.marker.read_text())
        return tid

    def assert_writer_gone(self):
        with self.assertRaises(ProcessLookupError, msg='writer remained after terminal event'):
            os.kill(self.writer, 0)

    def test_delivered_requires_writer_exit(self):
        target = self.client.completed(self.start())
        self.assert_writer_gone()
        self.assertGreater(target.stat().st_size, 1000)
        self.assertFalse(list(self.client.staging.iterdir()))

    def test_cancel_requires_writer_exit(self):
        self.client.cancel(self.start(blocked=True))
        self.assert_writer_gone()
        self.assertFalse(list(self.folder.iterdir()))
        self.assertFalse(list(self.client.staging.iterdir()))

    def test_cancel_does_not_stop_parallel_mux(self):
        first = self.start(blocked=True)
        client = self.client
        rid = client.send('download', resultId=self.item['resultId'], formatId=self.item['formats'][0]['formatId'],
                          directory=str(self.folder))
        while (reply := client.receive()).get('id') != rid:
            self.assertEqual(reply['status'], 'progress')
        second = reply['result']['taskId']
        peer = self.marker.with_suffix('.peer')
        deadline = time.monotonic() + 8
        while not peer.exists() or not peer.read_text().endswith('\n'):
            self.assertLess(time.monotonic(), deadline, 'parallel mux not running')
            time.sleep(.02)
        pid = int(peer.read_text())
        rid = client.send('cancel', taskId=first)
        accepted = seen_progress = False
        while True:
            msg = client.receive()
            if msg.get('id') == rid:
                accepted = msg['result']['accepted']
            elif msg['status'] == 'progress':
                self.assertIn(msg['taskId'], (first, second))
                seen_progress |= msg['taskId'] == second
            else:
                self.assertTrue(accepted)
                self.assertEqual((msg['taskId'], msg['status']), (first, 'cancelled'))
                break
        self.assert_writer_gone()
        os.kill(pid, 0)
        (peer.parent / 'writer.peer.resume').touch()
        while (msg := client.receive())['status'] == 'progress':
            self.assertEqual(msg['taskId'], second)
            seen_progress = True
        self.assertTrue(seen_progress)
        self.assertEqual((msg['taskId'], msg['status']), (second, 'delivered'))
        self.assertEqual(list(self.folder.iterdir()), [Path(msg['path'])])
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_engine_death_stops_inherited_writer(self):
        self.start(blocked=True)
        os.kill(self.client.engine_pid(), signal.SIGKILL)
        self.assertNotEqual(self.client.cli.wait(timeout=5), 0)
        self.client.assert_gone(self.writer)


class ToolShutdownTest(unittest.TestCase):
    def test_unverifiable_group_has_a_deadline(self):
        from unittest.mock import patch
        from macos.engine.media_core import MediaError
        from macos.engine.media_process import ManagedTool

        now = 100.0
        probes = []

        def monotonic():
            return now

        def sleep(delay):
            nonlocal now
            now = round(now + delay, 9)

        # A group number can be reused. Probe only, never signal another owner.
        def unconfirmed(group, sig):
            self.assertEqual(sig, 0)
            probes.append(now)
            raise PermissionError()

        with patch.object(os, 'killpg', unconfirmed), self.assertRaisesRegex(MediaError, 'unknown_outcome'):
            with ManagedTool(['/usr/bin/false'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, monotonic=monotonic, sleep=sleep) as tool:
                self.assertNotEqual(tool.wait(3), 0)
        self.assertGreater(len(probes), 1)
        self.assertEqual(probes[0], 100.0)
        self.assertLess(probes[-2], 101.0)
        self.assertEqual(probes[-1], 101.0)
        self.assertEqual(now, 101.0)
