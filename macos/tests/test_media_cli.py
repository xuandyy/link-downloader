"""Exercise the built Swift CLI against an isolated real engine."""
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / 'macos/Swift/.build/debug/media-cli'


class CLITest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.start()

    @property
    def staging(self):
        return self.home / '.vd-media'

    def start(self, root=ROOT, *, loopback_only=True):
        self.cli = self.enterContext(subprocess.Popen(
            [CLI], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=root, env=dict(HOME=str(self.home), APPDATA=str(self.home), TMPDIR=str(self.home),
                               NO_PROXY='*', VD_MEDIA_LOOPBACK_ONLY='1' if loopback_only else '0'), bufsize=0))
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

    def test_resident_session(self):
        # Consume each response before sending the next. Any sustained growth
        # after warm-up cannot be explained by a backlog at the reader.
        rss = []
        for _ in range(5):
            for _ in range(1000):
                rid = self.send('hello', major=1, extra='x' * 2048)
                message = self.receive()
                self.assertEqual(message['id'], rid)
                self.assertEqual(message['result']['major'], 1)
            rss.append(int(subprocess.check_output(
                ['/bin/ps', '-o', 'rss=', '-p', str(self.cli.pid)], timeout=3)))
        stop = self.send('shutdown')
        self.assertEqual(self.receive(), dict(id=stop, result=True))
        self.assertEqual(self.cli.wait(timeout=5), 0)
        # KiB per 1,000 round trips. Allow allocator noise, catch a retained
        # read buffer per response without prescribing a machine's peak RSS.
        self.assertLess(rss[-1] - rss[0], 4 * 1024, rss)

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
        from macos.tests.media_samples import MediaSamples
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
        self.assertEqual(list(self.staging.iterdir()), [])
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

    def scan_fault(self, persistent):
        # Give the destination a distinct spelling so that a realpath walk
        # of its components does not consume the fault meant for the final file.
        (self.home / 'actual').mkdir()
        (self.home / 'link').symlink_to(self.home / 'actual', target_is_directory=True)
        folder = self.home / 'link/out'
        folder.mkdir()
        root = self.isolated_tools()
        (root / 'macos/engine/media_engine.py').write_text(f"""
import errno, os, sys
sys.path.insert(0, {str(ROOT)!r})
from macos.engine import media_engine
original = os.lstat
def fault(path, *args, **kwargs):
    result = original(path, *args, **kwargs)
    if os.path.dirname(path) == {str(folder)!r}:
        with open('scan-error', 'w'):
            pass
        if not {persistent!r}:
            os.lstat = original
        raise OSError(errno.EIO, 'output scan unavailable')
    return result
os.lstat = fault
media_engine.main()
""")
        self.start(root)
        samples = self.samples()
        item, = self.parse(samples.url('clip.mp4'))
        task = self.download(item, folder)
        while (result := self.receive())['status'] == 'progress':
            pass
        self.assertEqual(result['taskId'], task)
        self.assertTrue((root / 'scan-error').exists())
        target, = folder.iterdir()
        self.assertEqual(target.read_bytes(), (samples.root / 'clip.mp4').read_bytes())
        return result, target

    def test_delivered_despite_empty_output_list(self):
        result, target = self.scan_fault(persistent=False)
        self.assertEqual(result['status'], 'delivered', result)
        self.assertEqual(Path(result['path']), target)
        self.assertEqual(result['identity']['inode'], target.stat().st_ino)
        self.assertFalse(list(self.staging.iterdir()))

    def test_unknown_when_published_path_unreadable(self):
        result, _ = self.scan_fault(persistent=True)
        self.assertEqual(result['status'], 'failed', result)
        self.assertEqual(result['code'], 'unknown_outcome')
        self.assertNotIn('path', result)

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

    def test_merge(self):
        item, = self.parse(self.samples().dash())
        folder = self.home / 'merged'
        folder.mkdir()
        target = self.completed(self.download(item, folder))
        info = json.loads(subprocess.check_output([
            ROOT / 'ffmpeg/ffprobe', '-v', 'error', '-of', 'json', '-show_streams',
            '-show_format', target], timeout=5))
        self.assertCountEqual([s['codec_type'] for s in info['streams']], ['video', 'audio'])
        self.assertAlmostEqual(float(info['format']['duration']), 2, delta=.2)
        subprocess.run([ROOT / 'ffmpeg/ffmpeg', '-v', 'error', '-xerror', '-nostdin',
                        '-i', target, '-map', '0:v', '-map', '0:a', '-f', 'null', '-'],
                       check=True, timeout=10)
        self.assertEqual(list(folder.iterdir()), [target])
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_mux_rejects_truncated_audio_even_when_http_length_matches(self):
        sample = self.samples()
        item, = self.parse(sample.dash())
        audio, = sample.root.glob('chunk-stream1-*.m4s')
        audio.write_bytes(audio.read_bytes()[:-1])
        folder = self.home / 'truncated'
        folder.mkdir()
        task = self.download(item, folder)
        while (event := self.receive())['status'] == 'progress':
            self.assertEqual(event['taskId'], task)
        self.assertEqual(event['status'], 'failed')
        self.assertFalse(list(folder.iterdir()))

    def isolated_tools(self):
        import shutil
        self.cli.communicate(timeout=5)
        root = self.home / 'repo'
        (root / 'macos/engine').mkdir(parents=True)
        for source in (ROOT / 'macos/engine').glob('media_*.py'):
            shutil.copyfile(source, root / 'macos/engine' / source.name)
        for name in ('app', '.venv-macos'):
            (root / name).symlink_to(ROOT / name)
        tools = root / 'ffmpeg'
        tools.mkdir()
        return root

    def test_invalid_frames_cannot_confirm_shutdown(self):
        root = self.isolated_tools()
        accepted = b'{"id":102,"result":{"taskId":"t1"}}\n'
        delivered = b'{"event":"task","taskId":"t1","status":"delivered","path":"/tmp/example"}\n'
        done = accepted + delivered
        ack = b'{"id":23,"result":true}\n'
        for method, replies, tail in (
                ('download', b'\xff\n' + done, ack),
                ('download', b'not JSON\n' + done, ack),
                ('download', b'[]\n' + done, ack),
                ('download', done, ack + b'{"id":'),
                ('download', done.replace(b'102', b'103'), ack),
                ('download', accepted, ack),
                ('download', accepted + delivered.replace(b't1', b't2'), ack),
                ('download', done + delivered, ack),
                ('download', done.replace(b'"delivered"', b'"delivered","status":"progress","progress":0.5'), ack),
                ('download', done.replace(b'"path":', b'"taskId":"unknown","path":'), ack),
                ('download', done.replace(b'"path":', br'"statu\u0073":"failed","path":'), ack),
                ('parse', b'{"id":102,"result":{"accepted":true}}\n', ack)):
            with self.subTest(method=method, replies=replies, tail=tail):
                (root / 'macos/engine/media_engine.py').write_text(f"""
import sys
input()
print('{{"id":17,"result":{{"major":1,"capabilities":[]}}}}', flush=True)
input()
sys.stdout.buffer.write({replies!r})
sys.stdout.flush()
input()
sys.stdout.buffer.write({tail!r})
""")
                self.start(root)
                request = dict(id=102, method=method, params={})
                out, err = self.cli.communicate(json.dumps(request).encode() + b'\n', timeout=5)
                self.assertNotEqual(self.cli.returncode, 0, out)
                self.assertIn(b'unknown_outcome', err)
                for line in out.splitlines():
                    self.assertIsInstance(json.loads(line), dict)

    def assert_blocked_engine_stops(self, script, request=b'', replies=()):
        root = self.isolated_tools()
        # Swift tests advance the precise deadlines. Here the real pipe must
        # disconnect and the real process must disappear before its safety alarm.
        (root / 'macos/engine/media_engine.py').write_text("""
import json, os, signal, sys
from pathlib import Path
signal.alarm(20)
assert json.loads(input())['method'] == 'hello'
print('{"id":17,"result":{"major":1,"capabilities":[]}}', flush=True)
""" + script + """
Path('blocked').touch()
signal.pause()
""")
        self.start(root)
        pid = self.engine_pid()
        out, err = self.cli.communicate(request, timeout=8)
        self.assertTrue((root / 'blocked').exists(), 'engine did not reach the blocked state')
        self.assert_gone(pid)
        self.assertNotEqual(self.cli.returncode, 0)
        self.assertEqual(json.loads(err), dict(error=dict(code='disconnected', outcome='unknown_outcome')))
        self.assertEqual([json.loads(line) for line in out.splitlines()], list(replies))

    def test_stalled_engine_input(self):
        # Drain the first large frame, then leave the second stuck mid-write.
        def frame(rid):
            return json.dumps(dict(id=rid, method='future', text='x' * 524288)).encode() + b'\n'

        self.assert_blocked_engine_stops("""
assert json.loads(input()) == dict(id=72, method='future', text='x' * 524288)
print('{"id":72,"error":{"code":"unknown_method"}}', flush=True)
assert os.read(0, 1) == b'{'
print('private diagnostic', file=sys.stderr, flush=True)
""", frame(72) + frame(73), [dict(id=72, error=dict(code='unknown_method'))])

    def test_shutdown_eof_without_exit(self):
        self.assert_blocked_engine_stops("""
assert json.loads(input()) == dict(id=23, method='shutdown', params={})
print('{"id":23,"result":true}', flush=True)
os.close(1)
""")

    def test_missing_tool(self):
        self.start(self.isolated_tools())
        item, = self.parse(self.samples().dash())
        rid = self.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                        directory=str(self.home))
        self.assertEqual(self.receive(), dict(id=rid, error=dict(code='missing_tool', tool='ffmpeg')))

    def paused_merge(self, fail=False):
        import shlex
        root = self.isolated_tools()
        tools = root / 'ffmpeg'
        (tools / 'ffprobe').symlink_to(ROOT / 'ffmpeg/ffprobe')
        for name in ('ffmpeg', 'ffprobe'):
            (tools / (name + '.exe')).symlink_to(name)
        wrapper = tools / 'ffmpeg'
        marker = root / 'processing'
        resume = root / 'resume'
        wrapper.write_text(f"""#!/bin/sh
case " $* " in
  *" -i "*" -i "*)
    echo $$ > {shlex.quote(str(marker))}
    for n in {{1..150}}; do
      [ -e {shlex.quote(str(resume))} ] && break
      /bin/sleep 0.05
    done
    {'exit 1' if fail else ':'}
    ;;
esac
exec {shlex.quote(str(ROOT / 'ffmpeg/ffmpeg'))} "$@"
""")
        wrapper.chmod(0o700)
        self.start(root)
        item, = self.parse(self.samples().dash())
        folder = self.home / 'outputs'
        folder.mkdir()
        task = self.download(item, folder)
        deadline = time.monotonic() + 10
        while not marker.exists() or not marker.read_text():
            self.assertLess(time.monotonic(), deadline, 'managed merge did not start')
            time.sleep(.02)
        return task, int(marker.read_text()), resume

    def test_control_during_merge(self):
        task, pid, resume = self.paused_merge()
        rid = self.send('hello', major=1)
        while True:
            msg = self.receive(4)
            if msg.get('id') == rid:
                self.assertEqual(msg['result']['major'], 1)
                break
            self.assertEqual(msg['status'], 'progress')
        os.kill(pid, 0)
        resume.touch()
        while True:
            msg = self.receive()
            self.assertEqual(msg['taskId'], task)
            if msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'delivered')
                break
        self.assert_gone(pid)

    def test_failed_merge_keeps_streams(self):
        task, pid, resume = self.paused_merge(fail=True)
        folder = self.home / 'outputs'
        personal = folder / 'clip.mp4'
        personal.write_bytes(b'untouched')
        resume.touch()
        while True:
            msg = self.receive()
            self.assertEqual(msg['taskId'], task)
            if msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'failed')
                break
        self.assert_gone(pid)
        self.assertEqual(personal.read_bytes(), b'untouched')
        self.assertGreaterEqual(sum(p.is_file() and p.stat().st_size > 1000
                                    for p in self.staging.rglob('*') if p.suffix != '.part'), 2)
        self.assertEqual(list(folder.iterdir()), [personal])

    def cancel(self, task):
        rid = self.send('cancel', taskId=task)
        accepted = False
        while True:
            msg = self.receive()
            if msg.get('id') == rid:
                self.assertEqual(msg, dict(id=rid, result=dict(accepted=True)))
                accepted = True
                continue
            self.assertEqual(msg['taskId'], task)
            if msg['status'] != 'progress':
                self.assertTrue(accepted)
                self.assertEqual(msg['status'], 'cancelled', msg)
                return msg

    def test_cancel_merge(self):
        task, pid, _ = self.paused_merge()
        self.assertNotIn("code", self.cancel(task))
        self.assert_gone(pid)
        self.assertFalse(list((self.home / "outputs").iterdir()))
        self.assertEqual(list(self.staging.iterdir()), [])

    def slow_download(self):
        samples = self.samples()
        item, = self.parse(samples.url('slow.mp4'))
        folder = self.home / 'slow'
        folder.mkdir()
        task = self.download(item, folder)
        self.assertTrue(samples.started.wait(5))
        while True:
            msg = self.receive()
            self.assertEqual(msg['status'], 'progress')
            if msg['progress'] > 0:
                break
        return samples, item, folder, task

    def test_cancel_replaced_part(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        replacement = self.home / 'external'
        replacement.write_bytes(b'personal')
        replacement.replace(part)
        event = self.cancel(task)
        samples.release.set()
        self.assertEqual(part.read_bytes(), b'personal')
        self.assertEqual(event.get('code'), 'ownership_changed')

    def test_cancel_and_retry(self):
        samples, item, folder, task = self.slow_download()
        neighbour = folder / 'slow.mp4.part'
        neighbour.write_bytes(b'personal')
        self.cancel(task)
        self.assertEqual(list(folder.iterdir()), [neighbour])
        self.assertEqual(list(self.staging.iterdir()), [])
        samples.release.set()
        retry = self.download(item, folder)
        self.assertNotEqual(retry, task)
        target = self.completed(retry)
        self.assertEqual(target.read_bytes(), (samples.root / 'slow.mp4').read_bytes())
        self.assertEqual(neighbour.read_bytes(), b'personal')
        self.assertCountEqual(folder.iterdir(), [target, neighbour])

    def test_cancel_preserves_unowned_sidecar(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        foreign = part.with_suffix('.ytdl')
        foreign.write_bytes(b'personal')
        event = self.cancel(task)
        samples.release.set()
        self.assertEqual(foreign.read_bytes(), b'personal')
        self.assertEqual(event.get('code'), 'ownership_changed')

    def test_parallel_same_name(self):
        samples = self.samples()
        item, = self.parse(samples.url('clip.mp4'))
        folder = self.home / 'parallel'
        folder.mkdir()
        params = dict(resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                      directory=str(folder))
        requests = {self.send('download', **params) for _ in range(2)}
        tasks, paths = set(), set()
        while requests or tasks:
            msg = self.receive()
            if 'id' in msg:
                requests.remove(msg['id'])
                tasks.add(msg['result']['taskId'])
            elif msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'delivered')
                tasks.remove(msg['taskId'])
                paths.add(Path(msg['path']))
        self.assertEqual(len(paths), 2)
        self.assertCountEqual(folder.iterdir(), paths)
        self.assertEqual(list(self.staging.iterdir()), [])
        for path in paths:
            self.assertEqual(path.read_bytes(), (samples.root / 'clip.mp4').read_bytes())

    def test_cancel_one_of_two(self):
        samples = self.samples()
        item, = self.parse(samples.url('slow.mp4'))
        left = self.download(item, self.home)
        self.assertTrue(samples.started.wait(5))
        rid = self.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                        directory=str(self.home))
        while True:
            msg = self.receive()
            if msg.get('id') == rid:
                right = msg['result']['taskId']
                break
            self.assertEqual(msg['status'], 'progress')
        while True:
            msg = self.receive()
            if msg['taskId'] == right and msg['progress'] > 0:
                break
        rid = self.send('cancel', taskId=left)
        accepted = False
        while True:
            msg = self.receive()
            if msg.get('id') == rid:
                accepted = msg['result']['accepted']
            elif msg['status'] != 'progress':
                self.assertEqual((msg['taskId'], msg['status']), (left, 'cancelled'))
                self.assertTrue(accepted)
                break
        samples.release.set()
        while True:
            msg = self.receive()
            self.assertEqual(msg['taskId'], right)
            if msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'delivered')
                self.assertEqual(Path(msg['path']).read_bytes(), (samples.root / 'slow.mp4').read_bytes())
                break

    def test_disconnect_while_merging(self):
        for victim in ('engine', 'client'):
            with self.subTest(victim=victim):
                task, pid, _ = self.paused_merge()
                engine = self.engine_pid()
                os.kill(engine if victim == 'engine' else self.cli.pid, 9)
                self.assertNotEqual(self.cli.wait(timeout=6), 0)
                self.assert_gone(pid)
                self.assert_gone(engine)
                if victim == 'engine':
                    self.assertIn(b'unknown_outcome', self.cli.stderr.read())
                    self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                    self.start()

    def test_invalid_request_during_download(self):
        samples, _, _, task = self.slow_download()
        self.cli.stdin.write(b'{"id":600}\n{"method":"hello"}\n'
                             b'{"id":601,"method":"shutdown","params":null}\n'
                             b'{"id":602,"method":"future"}\n'
                             b'{"id":603,"method":{"wrong":1}}\n')
        for rid in (600, None, 601, 602, 603):
            message = self.receive()
            while message.get('status') == 'progress':
                self.assertEqual(message['taskId'], task)
                message = self.receive()
            code = 'unknown_method' if rid == 602 else 'invalid_request'
            self.assertEqual(message, dict(id=rid, error=dict(code=code)))
        self.cancel(task)
        samples.release.set()
        stop = self.send('shutdown')
        self.assertEqual(self.receive(), dict(id=stop, result=True))
        self.assertEqual(self.cli.wait(timeout=5), 0)

    def test_stalled_parse_allows_cancellation(self):
        samples, _, _, task = self.slow_download()
        parse_id = self.send('parse', url=samples.url('blocked'))
        while True:
            msg = self.receive()
            if msg.get('id') == parse_id:
                self.assertTrue(msg['result']['accepted'])
                break
            self.assertEqual(msg['status'], 'progress')
        self.assertTrue(samples.blocked.wait(5))
        rid = self.send('cancel', taskId=task)
        while True:
            msg = self.receive(4)
            if msg.get('id') == rid:
                self.assertTrue(msg['result']['accepted'])
                break
            self.assertEqual(msg['status'], 'progress')
        while True:
            msg = self.receive(4)
            if msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'cancelled')
                break
        samples.release.set()
        self.assertEqual(self.receive()['event'], 'parse_end')

    def test_cancel_before_shutdown(self):
        samples, _, _, task = self.slow_download()
        lines = [dict(id=900, method='cancel', params=dict(taskId=task)),
                 dict(id=901, method='shutdown')]
        self.cli.stdin.write(b''.join(json.dumps(line).encode() + b'\n' for line in lines))
        terminal = []
        while True:
            msg = self.receive()
            if msg.get('id') == 901:
                self.assertTrue(msg['result'])
                break
            if msg.get('status') != 'progress':
                terminal.append(msg.get('status', msg.get('id')))
        self.assertEqual(terminal, [900, 'cancelled'])
        self.assertEqual(self.cli.wait(timeout=5), 0)

    def test_restart_invalidates_selection(self):
        item, = self.parse(self.samples().url('clip.mp4'))
        self.cli.communicate(timeout=5)
        self.start()
        rid = self.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                        directory=str(self.home))
        self.assertEqual(self.receive(), dict(id=rid, error=dict(code='invalid_selection')))

    def test_shutdown_during_parse(self):
        samples = self.samples()
        rid = self.send('parse', url=samples.url('blocked'))
        self.assertTrue(self.receive()['result']['accepted'])
        self.assertTrue(samples.blocked.wait(5))
        stop = self.send('shutdown')
        self.assertEqual(self.receive(4), dict(id=rid, event='parse_end', count=0, code='interrupted'))
        self.assertEqual(self.receive(4), dict(id=stop, result=True))
        self.assertEqual(self.cli.wait(timeout=4), 0)

    def expect_ownership_failure(self, task):
        while True:
            msg = self.receive()
            self.assertEqual(msg['taskId'], task)
            if msg['status'] != 'progress':
                self.assertEqual(msg['status'], 'failed')
                self.assertEqual(msg.get('code'), 'ownership_changed')
                return

    def test_replaced_before_delivery(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        foreign = self.home / 'private'
        foreign.write_bytes(b'personal')
        foreign.replace(part)
        samples.release.set()
        self.expect_ownership_failure(task)
        self.assertEqual(part.read_bytes(), b'personal')

    def test_occupied_before_delivery(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        target = part.with_suffix('')
        target.write_bytes(b'personal')
        samples.release.set()
        self.expect_ownership_failure(task)
        self.assertEqual(target.read_bytes(), b'personal')

    def test_replaced_merge_input(self):
        task, _, resume = self.paused_merge()
        folder = self.home / 'outputs'
        stream = next(p for p in self.staging.rglob('*')
                      if p.is_file() and p.suffix != '.part' and p.stat().st_size > 1000)
        foreign = self.home / 'private'
        foreign.write_bytes(stream.read_bytes())
        foreign.replace(stream)
        identity = stream.stat().st_ino
        resume.touch()
        self.expect_ownership_failure(task)
        self.assertEqual(stream.stat().st_ino, identity)

    def test_replaced_before_network_retry(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        foreign = self.home / 'private'
        foreign.write_bytes(b'personal')
        foreign.replace(part)
        samples.short.set()
        samples.release.set()
        self.expect_ownership_failure(task)
        self.assertEqual(part.read_bytes(), b'personal')

    def test_no_unsafe_range_fallback(self):
        samples = self.samples()
        samples.url('slow.mp4')
        (samples.root / 'slow.mp4').rename(samples.root / 'range.mp4')
        item, = self.parse(samples.url('range.mp4'))
        folder = self.home / 'range'
        folder.mkdir()
        task = self.download(item, folder)
        if samples.blocked.wait(1):
            part, = self.staging.rglob('*.part')
            other = self.home / 'private'
            other.write_bytes(b'personal')
            other.replace(part)
            samples.release.set()
            self.expect_ownership_failure(task)
            self.assertEqual(part.read_bytes(), b'personal')
        else:
            path = self.completed(task)
            self.assertEqual(path.read_bytes(), (samples.root / 'range.mp4').read_bytes())

    def test_directory_replaced_during_transfer(self):
        samples, _, folder, task = self.slow_download()
        moved = self.home / 'moved'
        folder.rename(moved)
        samples.release.set()
        while (result := self.receive())['status'] == 'progress':
            self.assertEqual(result['taskId'], task)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(folder.exists())
        self.assertFalse(list(moved.iterdir()))
        self.assertTrue(any(p.is_file() for p in self.staging.rglob('*')))

    def test_changed_prefix_during_transfer(self):
        samples, _, folder, task = self.slow_download()
        part, = self.staging.rglob('*.part')
        with part.open('r+b') as handle:
            identity = os.fstat(handle.fileno())
            handle.write(b'changed!')
        samples.release.set()
        while (result := self.receive())['status'] == 'progress':
            self.assertEqual(result['taskId'], task)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(list(folder.iterdir()))
        retained, = [p for p in self.staging.rglob('*') if os.path.samestat(identity, p.stat())]
        self.assertTrue(retained.read_bytes().startswith(b'changed!'))

    def test_ambiguous_optional_shutdown_fields(self):
        for future in (b'1e400', br'"\ud800"', b'[' * 530 + b']' * 530):
            self.cli.stdin.write(b'{"id":2,"method":"shutdown","params":{"future":' + future + b'}}\n')
            self.assertEqual(self.receive(), dict(id=None, error=dict(code='invalid_request')))
        rid = self.send('shutdown')
        self.assertEqual(self.receive(), dict(id=rid, result=True))
        self.assertEqual(self.cli.wait(timeout=5), 0)

    def test_bad_directory_preserves_active_download(self):
        samples, item, folder, first = self.slow_download()
        for directory in ('/' + 'x' * 1500, '/bad\0path'):
            rid = self.send('download', resultId=item['resultId'],
                            formatId=item['formats'][0]['formatId'], directory=directory)
            while (reply := self.receive()).get('status') == 'progress':
                self.assertEqual(reply['taskId'], first)
            self.assertEqual(reply, dict(id=rid, error=dict(code='unsafe_destination')))
        samples.release.set()
        while (last := self.receive()).get('status') == 'progress':
            self.assertEqual(last['taskId'], first)
        self.assertEqual(last['status'], 'delivered')
        self.assertEqual(last['taskId'], first)
        self.assertEqual(Path(last['path']).read_bytes(), (samples.root / 'slow.mp4').read_bytes())
