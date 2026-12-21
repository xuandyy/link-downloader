"""Observe cancellation and failure isolation through the real Swift CLI."""
import os
from pathlib import Path
import shlex
import sys
import time
import unittest

from macos.tests import test_media_cli


class DownloadAdmissionTest(unittest.TestCase):
    def test_concurrent_first_downloads_install_hooks_once(self):
        import tempfile
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        from unittest.mock import patch
        from macos.engine import media_download

        downloads = media_download.Downloads(SimpleNamespace())
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(tempfile, 'tempdir', folder))
        self.enterContext(patch.object(media_download.Network, 'loopback_only', True))
        installing, release = threading.Event(), threading.Event()

        def install():
            if installing.is_set():
                release.set()  # A second installer entered while the first was still running.
            installing.set()
            self.assertTrue(release.wait(5))

        def submit(key):
            return downloads.start(SimpleNamespace(info={}), SimpleNamespace(size=1), folder, key, None)

        def admit(task):
            self.addCleanup(task.files.storage.close)
            self.assertTrue(release.is_set(), 'scheduled before installation finished')

        hooks = self.enterContext(patch.object(media_download, '_install_hooks', side_effect=install))
        downloads.manager.add = admit
        with ThreadPoolExecutor(max_workers=1) as pool:
            background = pool.submit(submit, 'resumed')
            self.assertTrue(installing.wait(5))
            # Never sleep to guess whether the second submission would block.
            # If admission is locked, let the first installation finish now.
            if downloads.lock.acquire(blocking=False):
                downloads.lock.release()
            else:
                release.set()
            self.assertEqual(submit('new'), dict(taskId='new'))
            self.assertEqual(background.result(timeout=5), dict(taskId='resumed'))
        hooks.assert_called_once_with()


class ConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.client = client = test_media_cli.CLITest()
        self.addCleanup(client.doCleanups)
        client.setUp()

    def shutdown(self):
        client = self.client
        stop = client.send('shutdown')
        self.assertEqual(client.receive(5), dict(id=stop, result=True))
        self.assertEqual(client.cli.wait(timeout=5), 0)

    def test_cancel_after_real_mux_write(self):
        client = self.client
        root = client.isolated_tools()
        tools = root / 'ffmpeg'
        (tools / 'ffprobe').symlink_to(test_media_cli.ROOT / 'ffmpeg/ffprobe')
        for name in ('ffmpeg', 'ffprobe'):
            (tools / (name + '.exe')).symlink_to(name)
        # Record the empty output descriptor's identity, then replace this
        # process with FFmpeg. Only the first input's playback speed changes.
        marker = root / 'output'
        wrapper = tools / 'ffmpeg'
        wrapper.write_text(f"""#!/bin/sh
exec {shlex.quote(sys.executable)} -I -B - "$@" <<'PY'
import os, sys
tool = {str(test_media_cli.ROOT / 'ffmpeg/ffmpeg')!r}
args = sys.argv[1:]
if args.count('-i') == 2:
    output = os.fstat(int(args[-2]))
    with open({str(marker)!r}, 'w') as f:
        print(os.getpid(), output.st_dev, output.st_ino, output.st_size, file=f)
    args[:0] = ['-readrate', '0.25']
os.execv(tool, [tool, *args])
PY
""")
        wrapper.chmod(0o700)
        client.start(root)
        item, = client.parse(client.samples().dash())
        folder = client.home / 'output'
        folder.mkdir()
        task = client.download(item, folder)
        deadline = time.monotonic() + 10
        while not marker.exists() or not marker.read_text().endswith('\n'):
            self.assertLess(time.monotonic(), deadline, 'mux did not start')
            time.sleep(.02)
        pid, dev, ino, size = map(int, marker.read_text().split())
        self.assertEqual(size, 0)
        output, = (p for p in client.staging.rglob('*')
                   if p.stat().st_dev == dev and p.stat().st_ino == ino)
        with output.open('rb') as handle:
            while os.fstat(handle.fileno()).st_size < 8:
                self.assertLess(time.monotonic(), deadline, 'FFmpeg did not write its header')
                time.sleep(.02)
            self.assertEqual(handle.read(8)[4:], b'ftyp')
            os.kill(pid, 0)
            self.assertFalse(list(folder.iterdir()))
            self.assertNotIn('code', client.cancel(task))
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            stopped = os.fstat(handle.fileno()).st_size
            self.shutdown()
            self.assertEqual(os.fstat(handle.fileno()).st_size, stopped)
        self.assertFalse(list(folder.iterdir()))
        self.assertFalse(list(client.staging.iterdir()))

    def test_failed_task_does_not_stop_peer(self):
        client = self.client
        samples, item, folder, left = client.slow_download()
        part, = client.staging.rglob('*.part')
        rid = client.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                          directory=str(folder))
        right = None
        deadline = time.monotonic() + 15
        while True:
            message = client.receive(deadline - time.monotonic())
            if message.get('id') == rid:
                right = message['result']['taskId']
                self.assertNotEqual(left, right)
                continue
            self.assertEqual(message['status'], 'progress')
            self.assertIn(message['taskId'], (left, right))
            if message['taskId'] == right and message['progress'] > 0:
                break
        # Both responses are paused mid-transfer. Replace only the first file.
        foreign = client.home / 'external'
        foreign.write_bytes(b'personal')
        foreign.replace(part)
        samples.release.set()
        results = {}
        while len(results) < 2:
            message = client.receive(deadline - time.monotonic())
            task = message['taskId']
            self.assertIn(task, (left, right))
            self.assertNotIn(task, results)
            if message['status'] != 'progress':
                results[task] = message
        self.assertEqual(results[left]['status'], 'failed')
        self.assertEqual(results[left]['code'], 'ownership_changed')
        self.assertEqual(results[right]['status'], 'delivered')
        target = Path(results[right]['path'])
        self.shutdown()
        self.assertEqual(list(folder.iterdir()), [target])
        self.assertEqual(target.read_bytes(), (samples.root / 'slow.mp4').read_bytes())
        self.assertEqual(part.read_bytes(), b'personal')

    def test_mux_output_cannot_be_reopened_for_writing(self):
        """Hold the real muxer result before the wrapper hands it back."""
        c = self.client
        root = c.isolated_tools()
        tools = root / 'ffmpeg'
        (tools / 'ffprobe').symlink_to(test_media_cli.ROOT / 'ffmpeg/ffprobe')
        for name in ('ffmpeg', 'ffprobe'):
            (tools / (name + '.exe')).symlink_to(name)
        marker = root / 'done'
        gate = root / 'release'
        binary = shlex.quote(str(test_media_cli.ROOT / 'ffmpeg/ffmpeg'))
        wrapper = tools / 'ffmpeg'
        wrapper.write_text(f"""#!/bin/sh
case " $* " in
  *" -i "*" -i "*)
    {binary} "$@" || exit 1
    echo ok > {shlex.quote(str(marker))}
    for n in {{1..150}}; do
        [ -e {shlex.quote(str(gate))} ] && exit 0
        /bin/sleep 0.05
    done
    exit 1 ;;
esac
exec {binary} "$@"
""")
        wrapper.chmod(0o700)
        c.start(root)
        samples = c.samples()
        item, = c.parse(samples.dash())
        out = c.home / 'result'
        out.mkdir()
        task = c.download(item, out)
        deadline = time.monotonic() + 8
        while not marker.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        output, = [p for p in c.staging.rglob('*.mp4') if '.f0.' not in p.name]
        expected = output.read_bytes()
        replacement = (samples.root / 'clip.mp4').read_bytes()
        self.assertNotEqual(expected, replacement)
        try:
            with self.assertRaises(PermissionError):
                output.write_bytes(replacement)
        finally:
            gate.touch()
        while (last := c.receive())['status'] == 'progress':
            self.assertEqual(last['taskId'], task)
        self.assertEqual(last['taskId'], task)
        self.assertEqual(last['status'], 'delivered')
        self.assertEqual(Path(last['path']).read_bytes(), expected)
        self.assertFalse(list(c.staging.iterdir()))
        self.shutdown()
