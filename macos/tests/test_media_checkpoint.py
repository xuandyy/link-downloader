"""Deterministic response faults for the direct transfer adapter."""
import re
import unittest


class CheckpointTest(unittest.TestCase):
    """Control response boundaries while using real temporary file descriptors."""

    def transfer(self, *, resume=None, pause=None, fault=None):
        from email.message import Message
        from io import BytesIO
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from yt_dlp.downloader.http import HttpFD
        from yt_dlp.utils import DownloadCancelled
        from macos.engine import media_transfer
        from macos.engine.media_core import MediaError

        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = work / 'stream.mp4.part'
        data = b'abcdef' * 65536
        url = 'http://127.0.0.1/file?private'
        tag = '"private-entity"'
        calls = []

        def open_resume(tmp):
            from macos.engine.media_workspace import copy_verified
            source = work / 'prior'
            source.write_bytes(self.partial)
            with source.open('rb') as old, path.open('x+b') as new:
                copy_verified(old.fileno(), new.fileno(), resume['regions'])
            return path.open('r+b')

        files = SimpleNamespace(extended=True, resume=resume, checkpoint=None, failure=None,
                                open_part=lambda path, mode: open(path, 'x+b'), open_resume=open_resume,
                                verify_part=lambda *_: None, record=lambda *_: None, move_part=lambda *_: None)
        task = SimpleNamespace(files=files, option=SimpleNamespace(streams=['a']), _stop=None,
                               network=SimpleNamespace(failure=None))

        def urlopen(request):
            headers = dict(ETag=tag, **{'Content-Length': str(len(data))})
            calls.append((request.method, request.headers.get('Range')))
            status, body = 200, data
            if request.method == 'HEAD':
                body = b''
                if fault == 'weak':
                    headers['ETag'] = 'W/' + tag
            elif resume:
                self.assertEqual(request.headers.get('If-Range'), tag)
                self.assertEqual(request.headers.get('Accept-Encoding'), 'identity')
                bounds = re.fullmatch(r'bytes=(\d+)-(\d+)', request.headers['Range'])
                start, end = int(bounds[1]), int(bounds[2]) + 1
                status, body = 206, data[start:end]
                headers['Content-Range'] = f'bytes {start}-{end-1}/{len(data)}'
                headers['Content-Length'] = str(len(body))
                if fault == 'range':
                    headers['Content-Range'] = 'bytes 0-1/2'
                if fault == 'length':
                    headers['Content-Length'] = str(len(body) + 1)
                if fault == 'missing_length':
                    del headers['Content-Length']
                if fault == 'full':
                    status, body = 200, data
                if fault == 'encoding':
                    headers['Content-Encoding'] = 'gzip'
                if fault == 'entity':
                    headers['ETag'] = '"other"'
            if fault in ('ambiguous_range', 'ambiguous_head') and (
                    (fault == 'ambiguous_head') == (request.method == 'HEAD')):
                message = Message()
                for key, value in headers.items():
                    message[key] = value
                message['ETag'] = '"conflicting"'
                headers = message
            if fault == 'chunked' and status == 206:
                headers['Transfer-Encoding'] = 'chunked'
            response = BytesIO(body)
            response.status, response.headers = status, headers
            response.url = url + ('other' if fault == 'redirect' and status == 206 else '')
            return response

        def progress(event, info):
            if pause and event['downloaded_bytes'] >= pause:
                task._stop = 'pause'
                raise DownloadCancelled()

        fd = SimpleNamespace(params={}, ydl=SimpleNamespace(urlopen=urlopen),
                             temp_name=lambda _: str(path), _hook_progress=progress)
        from app import fastdl
        from itertools import count
        clock = count(1., .31)
        with patch.object(HttpFD, 'real_download'), patch.object(
                fastdl, 'time', SimpleNamespace(monotonic=clock.__next__)):
            media_transfer.install(SimpleNamespace(task=task))
            def run():
                HttpFD.real_download(fd, 'stream.mp4', dict(url=url, protocol='http', format_id='a'))

            if pause:
                with self.assertRaises(DownloadCancelled):
                    run()
                self.partial = path.read_bytes()
                self.assertIsNotNone(files.checkpoint)
                self.assertNotIn('private', str(files.checkpoint))
            elif fault:
                with self.assertRaisesRegex(MediaError, 'restart_required'):
                    run()
                self.assertEqual(files.failure, 'restart_required')
                self.assertIsNone(files.checkpoint)
                if (work / 'prior').exists():
                    self.assertEqual((work / 'prior').read_bytes(), self.partial)
                if path.exists() and fault not in ('changed', 'unrecorded_size'):
                    self.assertEqual(path.read_bytes(), self.partial)
            else:
                run()
                self.assertEqual(path.read_bytes(), data)
        return files.checkpoint, calls

    def test_second_pause_uses_a_new_verified_checkpoint(self):
        saved, _ = self.transfer(pause=65536)
        current, calls = self.transfer(resume=saved, pause=131072)
        self.assertEqual(calls, [('HEAD', None), ('GET', 'bytes=65536-393215')])
        resumed = len(self.partial)
        self.assertGreaterEqual(resumed, 131072)
        self.assertLess(resumed, 393216)
        _, calls = self.transfer(resume=current)
        self.assertEqual(calls, [('HEAD', None), ('GET', f'bytes={resumed}-393215')])

    def test_resume_refuses_changed_server_or_local_evidence(self):
        saved, _ = self.transfer(pause=65536)
        for fault in ('weak', 'range', 'length', 'missing_length', 'full', 'encoding', 'entity', 'redirect',
                      'ambiguous_head', 'ambiguous_range', 'chunked'):
            with self.subTest(fault=fault):
                self.transfer(resume=saved, fault=fault)
        self.partial = bytes(len(self.partial))
        _, calls = self.transfer(resume=saved, fault='changed')
        self.assertNotIn('GET', [method for method, _ in calls])

    def test_sparse_file_requires_actual_disjoint_receipts(self):
        import hashlib
        saved, _ = self.transfer(pause=65536)
        data = b'abcdef' * 65536
        prefix = bytes(self.partial)
        suffix = data[131072:]
        self.partial = prefix + bytes(65536) + suffix
        _, calls = self.transfer(resume=saved, fault='unrecorded_size')
        self.assertEqual(calls, [('HEAD', None)])
        saved['regions'].append([131072, len(data), hashlib.sha256(suffix).hexdigest()])
        _, calls = self.transfer(resume=saved)
        self.assertEqual(calls, [('HEAD', None), ('GET', 'bytes=65536-131071')])
        saved['regions'].append(saved['regions'][-1])
        _, calls = self.transfer(resume=saved, fault='overlap')
        self.assertEqual(calls, [('HEAD', None)])
