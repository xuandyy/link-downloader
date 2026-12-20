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
        self.assertEqual(end['status'], 'delivered', end)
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

    def test_multitrack_inline_and_partial_failure(self):
        zh = '1\n00:00:00,150 --> 00:00:01,001\n中文\n\n'
        en = '1\n00:00:00,150 --> 00:00:01,001\nEnglish\n\n'
        p = self.open(f"""
from macos.engine.media_core import MediaCore
retain = MediaCore.retain
def tracks(core, result_id, video, formats):
    video.info.update(language='en-US',
        subtitles={{'danmaku': [{{'ext': 'srt', 'data': 'bad'}}], 'live_chat': [{{'ext': 'srt', 'data': 'bad'}}],
                    'en': [{{'ext': 'srt', 'data': {en!r}}}], 'ai-zh': [{{'ext': 'srt', 'data': 'bad'}}],
                    'zh_CN': [{{'ext': 'srt', 'data': {zh!r}}}]}},
        automatic_captions={{'zh-Hans': [{{'ext': 'srt', 'data': 'bad'}}]}})
    if not hasattr(core, 'first'):
        core.first = True
    else:
        video.info['subtitles']['zh_CN'] = [{{'ext': 'srt', 'data': 'bad'}}]
    retain(core, result_id, video, formats)
MediaCore.retain = tracks
""")
        chinese, english = self.download(p, self.selection(p))['subtitleResults']
        for result, lang, body in [(chinese, 'zh-CN', zh), (english, 'en', en)]:
            self.assertEqual((result['status'], result['language'], result['kind']), ('delivered', lang, 'manual'))
            self.assertEqual(Path(result['path']).read_bytes(), body.encode())
        failed, good = self.download(p, self.selection(p))['subtitleResults']
        self.assertEqual((failed['language'], failed['code']), ('zh-CN', 'invalid_subtitle'))
        self.assertEqual(Path(good['path']).read_text(), en)
        self.client.stop(p)

    def test_automatic_translation_aliases_and_original_unknown(self):
        from types import SimpleNamespace
        from macos.engine.media_subtitles import prepare
        srt = '1\n00:00:00,001 --> 00:00:01,001\n'
        def track(value, **extra):
            return [dict(data=srt + value, **extra)]

        for info, expected in [
            (dict(language='fr', automatic_captions={
                'fr-orig': track('fr'), 'zh-Hans': track('中', url='https://example.invalid/?tlang=zh-Hans')}),
             [('zh-Hans', 'translated'), ('fr', 'automatic')]),
            (dict(language='zh-Hant', subtitles={'zh_TW': track('繁'), 'zh-Hans': track('简')}),
             [('zh-Hans', 'manual')]),
            (dict(language='en', subtitles={'ai-zh': track('简'), 'en': track('简')}), [('zh', 'automatic')]),
            (dict(subtitles={'ja': track('ja'), 'ko': track('ko')},
                  formats=[{'language': 'ja'}, {'language': 'ko'}]), [('ja', 'manual')]),
            (dict(subtitles={'daNmaku': track('bad'), 'live_chat': track('bad')}), []),
            (dict(subtitles={'zh-CN': track('中'), 'ko': track('ko')}), [('zh-CN', 'manual')]),
            (dict(language='en', subtitles={'en-US': track('en')},
                  automatic_captions={'zh': track('中'), 'en-orig': track('auto')}),
             [('zh', 'automatic'), ('en-US', 'manual')]),
        ]:
            with self.subTest(expected=expected):
                task = SimpleNamespace(video=SimpleNamespace(info=info), _stop=None)
                results = prepare(task)
                self.assertEqual([(r['language'], r['kind']) for r, data in results if data], expected)
                if not expected:
                    self.assertEqual(results, [({'status': 'missing'}, None)])

    def test_bilibili_current_episode_cc_deferred_until_opt_in(self):
        import json
        root = self.sample.root
        (root / 'cc.json').write_text(json.dumps({'body': [
            dict(content='第二集', **{'from': 0.15, 'to': 1.25})]}))
        index = dict(code=0, data=dict(cid=202, subtitle=dict(subtitles=[
            dict(lan='ai-zh', subtitle_url=self.sample.url('cc.json'))])))
        (root / 'index.json').write_text(json.dumps(index))
        p = self.open(f"""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import requests
from yt_dlp.extractor.bilibili import BiliBiliIE
def page(self, url, *args, **kwargs):
    return ('window.__INITIAL_STATE__=' +
            '{{"videoData":{{"bvid":"BV1234567890","title":"课程","pages":[{{"cid":101}},{{"cid":202}}]}}}}',
            SimpleNamespace(url=url))
BiliBiliIE._download_webpage_handle = page
BiliBiliIE._download_json = lambda *a, **kw: dict(data=[dict(page=1), dict(page=2)])
BiliBiliIE._download_playinfo = lambda *a, **kw: dict(dash=True)
BiliBiliIE.extract_formats = lambda *a: [dict(url={self.sample.url('clip.mp4')!r}, ext='mp4', format_id='1')]
original = requests.Session.send
def send(session, request, **opts):
    if request.url.startswith('https://api.bilibili.com/x/player/wbi/v2?'):
        assert parse_qs(urlsplit(request.url).query) == dict(bvid=['BV1234567890'], cid=['202'])
        request.url = {self.sample.url('index.json')!r}
        open({str(root / 'requested')!r}, 'a').close()
    return original(session, request, **opts)
requests.Session.send = send
from macos.engine.media_requests import Network
proxies = Network.proxies
Network.proxies = lambda self, url: ({{}} if url.startswith('https://api.bilibili.com/x/player/wbi/v2?')
                                      else proxies(self, url))
""")
        item = self.client.parse(p, 'https://www.bilibili.com/video/BV1234567890?p=2')
        params = dict(self.client.directory(), resultId=item['resultId'], formatId=item['formats'][0]['formatId'])
        self.download(p, params, False)
        self.assertFalse((root / 'requested').exists())
        result, = self.download(p, params)['subtitleResults']
        self.assertTrue((root / 'requested').exists())
        self.assertEqual((result['kind'], result['language']), ('automatic', 'zh'))
        self.assertEqual(Path(result['path']).read_text(), '1\n00:00:00,150 --> 00:00:01,250\n第二集\n\n')
        index['data']['cid'] = 101
        (root / 'index.json').write_text(json.dumps(index))
        bad, = self.download(p, params)['subtitleResults']
        self.assertEqual(bad['status'], 'failed')
        self.assertEqual(len(list(self.client.dest.glob('*.srt'))), 1)
        self.client.stop(p)
