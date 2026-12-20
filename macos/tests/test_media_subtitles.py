"""Controlled HTML5 tracks through the durable engine and actual filesystem."""
import base64
import hashlib
from pathlib import Path
import unittest
from uuid import uuid4

from macos.tests.media_samples import MediaSamples


class SubtitleTest(unittest.TestCase):
    def setUp(self):
        from macos.tests.test_media_library import LibraryTest
        client = self.client = LibraryTest()
        self.addCleanup(client.doCleanups)
        client.setUp()
        self.sample = self.enterContext(MediaSamples())

    def open(self, injection=None):
        p = self.client.engine(injection=injection)
        self.assertIn('result', self.client.call(p, 'openLibrary'))
        return p

    def selection(self, p, track='zh.vtt'):
        self.sample.root.joinpath('captions.html').write_text(
            '<title>Clips</title><video controls><source src="/clip.mp4" type="video/mp4">'
            f'<track kind="subtitles" srclang="zh" src="/{track}"></video>')
        item = self.client.parse(p, self.sample.url('captions.html' if track else 'clip.mp4'))
        return dict(self.client.directory(), basename='课程', resultId=item['resultId'],
                    formatId=item['formats'][0]['formatId'])

    def download(self, p, params, enabled=True):
        receipt = self.client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=enabled)['result']
        end = self.client.finish(p, receipt['taskId'])[-1]
        self.assertEqual(end['status'], 'delivered')
        self.assertEqual(Path(end['path']).read_bytes(), (self.sample.root / 'clip.mp4').read_bytes())
        return end

    def test_opt_in_real_files_and_name_conflicts(self):
        self.sample.root.joinpath('zh.vtt').write_bytes(
            '\ufeffWEBVTT\r\n\r\nfirst\r\n00:00.150 --> 00:00.900 align:start\r\n你好 &amp; Hi\r\n'
            '\r\n00:00:01.001 --> 00:00:01.850\n第二行\n字幕\n'.encode())
        p = self.open()
        params = self.selection(p)
        original = Path(self.download(p, params, False)['path'])
        self.assertEqual(list(self.client.dest.iterdir()), [original])
        occupied = self.client.dest / '课程 (2).zh.srt'
        occupied.write_bytes(b'user edit')
        event = self.download(p, params)
        self.assertTrue(event['subtitles'])
        track, = event['subtitleResults']
        self.assertEqual(track['status'], 'delivered')
        self.assertEqual((track['language'], track['kind']), ('zh', 'manual'))
        self.assertEqual(Path(event['path']).name, '课程 (2).mp4')
        self.assertEqual(Path(track['path']), self.client.dest / '课程 (2).zh (2).srt')
        self.assertEqual(occupied.read_bytes(), b'user edit')
        actual = Path(track['path']).read_bytes()
        self.assertEqual(actual.decode(), '1\n00:00:00,150 --> 00:00:00,900\n你好 & Hi\n\n'
                         '2\n00:00:01,001 --> 00:00:01,850\n第二行\n字幕\n\n')
        self.assertEqual(base64.b64decode(track['sha256']), hashlib.sha256(actual).digest())
        self.assertEqual(track['identity']['inode'], Path(track['path']).stat().st_ino)
        self.client.stop(p)
        p = self.open()
        latest = self.client.call(p, 'history')['result']['items'][0]
        self.assertEqual(latest['subtitleResults'], [track])
        self.client.stop(p)

    def test_off_missing_invalid_timeout_keep_verified_video(self):
        self.sample.root.joinpath('zh.vtt').write_bytes(
            b'WEBVTT\n\n00:00.000 --> 00:00.500\nvalid\n\n00:00.800 --> 00:00.700\ninvalid')
        p = self.open("""
import requests
original = requests.Session.send
def send(session, request, **options):
    if request.url.endswith('/blocked'):
        options['timeout'] = (3, 0.15)
    return original(session, request, **options)
requests.Session.send = send
""")
        self.assertIn('subtitlesV1', self.client.call(p, 'hello', major=1)['result']['capabilities'])
        params = self.selection(p, 'blocked')
        bad = self.client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=1)
        self.assertEqual(bad['error']['code'], 'invalid_request')
        self.download(p, params, False)
        self.assertFalse(self.sample.blocked.is_set())
        timed_out, = self.download(p, params)['subtitleResults']
        self.assertTrue(self.sample.blocked.is_set())
        self.sample.release.set()
        self.assertEqual(timed_out, dict(status='failed', code='fetch_failed', language='zh', kind='manual'))
        missing, = self.download(p, self.selection(p, None))['subtitleResults']
        self.assertEqual(missing, dict(status='missing'))
        invalid, = self.download(p, self.selection(p))['subtitleResults']
        self.assertEqual(invalid, dict(status='failed', code='invalid_subtitle', language='zh', kind='manual'))
        self.assertEqual([p.suffix for p in self.client.dest.iterdir()], ['.mp4'] * 4)
        self.client.stop(p)
