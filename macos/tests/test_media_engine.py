"""Exercise the public media protocol over real pipes in an isolated environment."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest

MAC = Path(__file__).resolve().parents[1]
ENGINE = MAC / 'engine/media_engine.py'
SAMPLES = json.loads((MAC / 'tests/media_protocol.json').read_text(encoding='utf-8'))


class MediaEngineTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.process = self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', str(ENGINE)],
            cwd=home, env=dict(HOME=home, APPDATA=home, TMPDIR=home, NO_PROXY='*', VD_MEDIA_LOOPBACK_ONLY='1'),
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
        self.assertNotIn(str(MAC).encode(), err)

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

    def test_ambiguous_shutdown_is_rejected_and_session_survives(self):
        self.exchange('hello')
        requests = [
            b'{"id":1,"method":"release","method":"shutdown"}',
            b'{"id":2,"id":3,"method":"shutdown"}',
            b'{"id":4,"method":"shutdown","params":null,"params":{}}',
            b'{"id":true,"method":"shutdown"}',
            b'{"id":' + b'9' * 5000 + b',"method":"shutdown"}',
            b'{"id":6,"method":"shutdown","params":{"future":NaN}}',
            b'{"id":1.0,"method":"shutdown"}',
            b'{"id":12,"method":"shutdown","params":{"future":1e400}}',
            br'{"id":13,"method":"shutdown","params":{"future":"\ud800"}}',
            b'{"id":14,"method":"shutdown","params":{"future":' + b'['*530 + b']'*530 + b'}}',
            b'{"id":9007199254740992,"method":"shutdown"}',
        ]
        out, err = self.process.communicate(b'\n'.join(requests + [
            b'{"id":7,"method":"shutdown","params":null}',
            b'{"id":8,"method":"hello","params":{"major":1,"future":true}}',
            b'{"id":9,"method":"shutdown"}',
        ]) + b'\n', timeout=5)
        self.assertEqual((self.process.returncode, err), (0, b''))
        self.assertEqual([json.loads(line) for line in out.splitlines()],
                         [{'id': None, 'error': {'code': 'invalid_request'}}] * len(requests) + [
                             {'id': 7, 'error': {'code': 'invalid_request'}},
                             dict(SAMPLES['hello']['reply'], id=8),
                             {'id': 9, 'result': True}])

    def test_resolve_example(self):
        self.exchange('hello')
        self.exchange('resolve')
        self.assertEqual(SAMPLES['resolve']['reply']['result'], SAMPLES['parse']['request']['params'])
        self.exchange('shutdown')

    def test_real_request_examples(self):
        from macos.tests.media_samples import MediaSamples
        samples = self.enterContext(MediaSamples())
        self.exchange('hello')
        self.process.stdin.write(json.dumps(dict(SAMPLES['parse']['request'],
                                                 params=dict(url=samples.url('clip.mp4')))).encode() + b'\n')
        self.process.stdin.flush()
        buffer = bytearray()
        while buffer.count(b'\n') < 3:
            self.assertTrue(select.select([self.process.stdout], [], [], 10)[0])
            chunk = os.read(self.process.stdout.fileno(), 65536)
            self.assertTrue(chunk, 'EOF before parse_end')
            buffer.extend(chunk)
        ack, item, end = [json.loads(line) for line in buffer.splitlines()]
        self.assertEqual(ack, SAMPLES['parse']['reply'])
        self.assertEqual(end, SAMPLES['parse']['events'][-1])
        self.assertTrue(item['formats'][0]['formatId'])
        self.assertEqual(item['event'], 'item')
        release = dict(SAMPLES['release']['request'], params=dict(resultId=item['resultId']))
        self.process.stdin.write(json.dumps(release).encode() + b'\n')
        expired = dict(SAMPLES['expired']['request'], params=dict(resultId=item['resultId']))
        self.process.stdin.write(json.dumps(expired).encode() + b'\n')
        cases = ['cancelRejected', 'shutdown']
        out, err = self.process.communicate(
            b''.join(json.dumps(SAMPLES[key]['request']).encode() + b'\n' for key in cases), timeout=5)
        self.assertEqual((self.process.returncode, err), (0, b''))
        self.assertEqual([json.loads(line) for line in out.splitlines()],
                         [SAMPLES[key]['reply'] for key in ['release', 'expired', *cases]])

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

    def test_parse_terminal_before_next_acceptance(self):
        from macos.engine.media_engine import TaskEvents
        events = TaskEvents()
        self.addCleanup(events.close)
        self.assertTrue(events.begin_parse(1))
        events.update(dict(id=1, event='parse_end', count=0))
        self.assertFalse(events.begin_parse(2))
        self.assertEqual([event['id'] for event in events.take()], [1])
        self.assertTrue(events.begin_parse(2))
        events.update(dict(id=2, event='parse_end', count=0))
        self.assertEqual(list(events.finish()), [dict(id=2, event='parse_end', count=0)])


class ParseTimeoutTest(unittest.TestCase):
    def test_parse_timeout_discards_late_item(self):
        import threading
        from macos.engine.media_engine import PARSE_TIMEOUT, TaskEvents, parse_items

        started = threading.Event()
        release = threading.Event()
        retained = []
        timers = []

        class VirtualTimer:
            def __init__(self, interval, callback, args=()):
                self.interval = interval
                self.callback = callback
                self.args = args
                self.started = False
                self.cancelled = False
                timers.append(self)

            def start(self):
                self.started = True

            def cancel(self):
                self.cancelled = True

            def fire(self):
                if not self.cancelled:
                    self.callback(*self.args)

        class FakeCore:
            def parse(self, url):
                started.set()
                release.wait(5)
                yield dict(resultId='late', title='Late'), object(), {}

            def retain(self, result_id, video, formats):
                retained.append(result_id)

        events = TaskEvents()
        self.addCleanup(events.close)
        self.assertTrue(events.begin_parse(7))

        def take_end():
            # Both producers below run synchronously. Never block in take()
            # with the queue lock held if a terminal event went missing.
            self.assertTrue(select.select([events.reader], [], [], 0)[0], 'missing parse_end')
            return list(events.take())

        slots = threading.BoundedSemaphore(2)
        self.assertTrue(slots.acquire(blocking=False))

        worker = threading.Thread(
            target=parse_items,
            args=(FakeCore(), 'https://example.invalid/video', 7, events, slots),
            kwargs=dict(timer_factory=VirtualTimer),
            daemon=True,
        )
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(5))
        self.assertEqual(len(timers), 1)
        timer = timers[0]
        self.assertEqual(timer.interval, PARSE_TIMEOUT)
        self.assertEqual(timer.interval, 90)
        self.assertTrue(timer.started)
        self.assertFalse(timer.cancelled)

        timer.fire()
        self.assertEqual(take_end(), [dict(id=7, event='parse_end', count=0, code='timeout')])
        self.assertTrue(events.begin_parse(8))

        release.set()
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertTrue(timer.cancelled)
        self.assertEqual(retained, [])
        self.assertTrue(slots.acquire(blocking=False))
        self.assertTrue(slots.acquire(blocking=False))
        self.assertFalse(slots.acquire(blocking=False))
        events.update(dict(id=8, event='parse_end', count=0))
        self.assertEqual(take_end(), [dict(id=8, event='parse_end', count=0)])
