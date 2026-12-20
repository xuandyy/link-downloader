"""Loopback HTTP entity changes, range completeness and parallelism."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
import unittest

from macos.tests import test_media_cli


class TransferTest(unittest.TestCase):
    def run_transfer(self, mode):
        client = test_media_cli.CLITest()
        self.addCleanup(client.doCleanups)
        client.setUp()
        sample = client.samples()
        sample.url('slow.mp4')
        payload = (sample.root / 'slow.mp4').read_bytes()
        calls = []
        parallel = threading.Event()
        waiting = threading.Event()

        class Response(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requested = self.headers.get('Range')
                calls.append((requested, self.headers.get('If-Range')))
                start, end = 0, len(payload)
                data = payload
                if requested:
                    match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
                    start = int(match[1])
                    if match[2]:
                        end = int(match[2]) + 1
                    if mode == 'changed':
                        data = bytes(len(payload))
                    if mode == 'short':
                        end = min(start + 1234, end)
                    if mode == 'parallel':
                        if waiting.is_set():
                            parallel.set()
                        waiting.set()
                        parallel.wait(2)
                self.send_response(206 if requested else 200)
                self.send_header('ETag', '"A"' if data is payload else '"B"')
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Accept-Ranges', 'bytes')
                if requested:
                    self.send_header('Content-Range', f'bytes {start}-{end-1}/{len(data)}')
                self.send_header('Content-Length', str(end - start))
                self.end_headers()
                if len(calls) == 2 and mode != 'parallel':
                    end = 135000
                try:
                    self.wfile.write(data[start:end])
                except (BrokenPipeError, ConnectionResetError):
                    pass

        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Response))
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        item, = client.parse(f'http://127.0.0.1:{server.server_port}/test.mp4')
        folder = client.home / 'out'
        folder.mkdir()
        task = client.download(item, folder)
        while (last := client.receive())['status'] == 'progress':
            self.assertEqual(last['taskId'], task)
        if mode in ('short', 'changed'):
            self.assertEqual(last['status'], 'failed')
            self.assertFalse(list(folder.glob('*.mp4')))
            self.assertTrue(any(p.stat().st_size for p in client.staging.rglob('*.part')))
            self.assertFalse(list(folder.iterdir()))
        else:
            self.assertEqual(last['status'], 'delivered', last)
            path, = folder.iterdir()
            self.assertEqual(path.read_bytes(), payload)
        ranges = [tag for field, tag in calls if field]
        self.assertTrue(ranges)
        self.assertEqual(set(ranges), {'"A"'})
        if mode == 'parallel':
            self.assertTrue(parallel.is_set())

    def test_entity_change(self):
        self.run_transfer('changed')

    def test_short_range(self):
        self.run_transfer('short')

    def test_parallel_ranges(self):
        self.run_transfer('parallel')

    def test_resume(self):
        self.run_transfer('resume')
