"""Loopback HTTP entity changes, range completeness and parallelism."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
import unittest

from macos.tests import test_media_cli


class LengthTest(unittest.TestCase):
    def test_malformed_length(self):
        import tempfile
        from unittest.mock import MagicMock, patch
        from yt_dlp.downloader.http import HttpFD
        from macos.engine import media_transfer
        from macos.engine.media_core import MediaError

        for initial, code in ((True, 'invalid_response'), (False, 'entity_changed')):
            with self.subTest(code=code), patch.object(HttpFD, 'real_download'):
                current, fd = MagicMock(), MagicMock()
                media_transfer.install(current)
                fd.params = {}
                current.task.files.failure = current.task.network.failure = None
                current.task._stop = None
                out = self.enterContext(tempfile.NamedTemporaryFile())
                fd.temp_name.return_value = out.name
                current.task.files.open_part.return_value = out
                first, second = MagicMock(), MagicMock()
                fd.ydl.urlopen.side_effect = [first, second]
                first = first.__enter__.return_value
                first.status, second.status = 200, 206
                first.url = second.url = 'http://127.0.0.1/clip'
                first.headers = {'ETag': '"a"', 'Content-Length': 'bad' if initial else '2'}
                first.read.side_effect = [b'a', b'']
                second.headers = {'ETag': '"a"', 'Content-Range': 'bytes 1-1/2', 'Content-Length': 'bad'}
                with self.assertRaisesRegex(MediaError, code):
                    HttpFD.real_download(fd, 'clip', {'url': first.url})
                self.assertEqual(current.task.files.detail, 'transfer')
                self.assertEqual(current.task.files.failure, 'incomplete_media')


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
                malformed = (mode in ('bad_range', 'bad_resume') and requested or
                             mode == 'bad_initial' and len(calls) == 2)
                self.send_header('Content-Length', 'bad' if malformed else str(end - start))
                self.end_headers()
                if len(calls) == 2 and mode not in ('parallel', 'bad_range'):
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
        if mode in ('bad_initial', 'bad_range', 'bad_resume'):
            self.assertEqual(last['taskId'], task)
            self.assertEqual(last['status'], 'failed')
            self.assertFalse(list(folder.iterdir()))
            self.assertEqual(last['code'], 'network_failed' if mode == 'bad_resume' else 'incomplete_media')
            healthy, = client.parse(sample.url('clip.mp4'))
            target = client.completed(client.download(healthy, folder))
            self.assertEqual(target.read_bytes(), (sample.root / 'clip.mp4').read_bytes())
            if mode == 'bad_initial':
                self.assertFalse(any(field for field, _ in calls))
                return
        elif mode in ('short', 'changed'):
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

    def test_malformed_content_length(self):
        for mode in ('bad_initial', 'bad_range', 'bad_resume'):
            with self.subTest(mode=mode):
                self.run_transfer(mode)

    def test_parallel_ranges(self):
        self.run_transfer('parallel')

    def test_resume(self):
        self.run_transfer('resume')
