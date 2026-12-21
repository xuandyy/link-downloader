"""Controlled HTML5 tracks through the durable engine and actual filesystem."""
import base64
import hashlib
import json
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

    def test_inlined_and_decoded_login_echo_never_reaches_publication(self):
        from types import SimpleNamespace
        from macos.engine.media_subtitles import prepare
        from macos.engine.media_access import AccessStore
        store = AccessStore(loopback_only=True)
        revision = str(uuid4())
        marker = 'credential-fixture'
        store.install('loopback', revision, [dict(name='id', value=marker, domain='localhost',
                      secure=False, hostOnly=True, path='/')])
        network = SimpleNamespace(access=store.for_identity('loopback', revision))
        for body in [marker, 'credential&#45;fixture', 'unrelated']:
            if body == 'unrelated':
                store.revoke('loopback')
            track = dict(data='1\n00:00:00,001 --> 00:00:01,001\n' + body)
            video = SimpleNamespace(info=dict(subtitles={'zh': [track]}))
            (result, data), = prepare(SimpleNamespace(video=video, network=network, _stop=None))
            self.assertIsNone(data)
            self.assertEqual(result['status'], 'failed')
            if body == 'unrelated':
                # A revoked grant cannot validate a private language label.
                self.assertEqual(result, dict(status='failed', code='access_expired'))

    def test_failed_subtitle_does_not_echo_a_private_language_tag(self):
        from types import SimpleNamespace
        from macos.engine.media_access import AccessStore
        from macos.engine.media_subtitles import prepare
        store = AccessStore(loopback_only=True)
        revision = str(uuid4())
        label = 'abc-test123'
        store.install('loopback', revision, [dict(name='id', value=label, domain='localhost',
                      secure=False, hostOnly=True, path='/')])
        network = SimpleNamespace(access=store.for_identity('loopback', revision))
        video = SimpleNamespace(info=dict(subtitles={label: [dict(data='bad')]}))
        (result, data), = prepare(SimpleNamespace(video=video, network=network, _stop=None))
        self.assertIsNone(data)
        self.assertNotIn(label, str(result))
        self.assertEqual(result['status'], 'failed')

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
            (dict(language='en', subtitles={'en-US': track('us'), 'en': track('en'), 'zh-Hant': track('繁')},
                  automatic_captions={'zh-Hans': track('简')}), [('zh-Hant', 'manual'), ('en', 'manual')]),
            (dict(language='en', automatic_captions={'en-US': track('us'), 'en': track('tr', translated=True)}),
             [('en-US', 'automatic')]),
            (dict(automatic_captions={'fr': track('fr')}), [('fr', 'automatic')]),
            (dict(language='en', subtitles={'en': track('en')},
                  automatic_captions={'cmn-Hans-orig': track('简')}),
             [('cmn-Hans', 'automatic'), ('en', 'manual')]),
            (dict(automatic_captions={'zh-Hans-orig': track('简'), 'zh-Hant': track('繁')}),
             [('zh-Hans', 'automatic')]),
        ]:
            with self.subTest(expected=expected):
                task = SimpleNamespace(video=SimpleNamespace(info=info), network=SimpleNamespace(access=None), _stop=None)
                results = prepare(task)
                self.assertEqual([(r['language'], r['kind']) for r, data in results if data], expected)
                if not expected:
                    self.assertEqual(results, [({'status': 'missing'}, None)])

        # Both choices have the same published label; check which text was actually selected.
        from app.core.subtitles import pick_subtitles
        info = dict(language='en', automatic_captions={'en': track('other'), 'en-orig': track('original')})
        self.assertEqual(pick_subtitles(info), ([], ['en-orig']))
        task = SimpleNamespace(video=SimpleNamespace(info=info), network=SimpleNamespace(access=None), _stop=None)
        (label, data), = prepare(task)
        self.assertEqual(label, dict(language='en', kind='automatic'))
        self.assertIn(b'original', data)
        pair = [('zh-Hans-orig', track('original')), ('zh-Hans', track('other'))]
        for entries in (pair, reversed(pair)):
            task.video.info = dict(language='zh', automatic_captions=dict(entries))
            (_, data), = prepare(task)
            self.assertIn(b'original', data)

    def bilibili(self, second=None, injection=''):
        """Use the real extractor for episode two, with loopback video and CC."""
        root = self.sample.root
        (root / 'cc.json').write_text(json.dumps({'body': [
            dict(content='第二集', **{'from': 0.15, 'to': 1.25})]}))
        tracks = [dict(lan='ai-zh', subtitle_url=self.sample.url('cc.json'))]
        video = dict(url=self.sample.url('clip.mp4'), ext='mp4', format_id='1')
        if second:
            video['language'] = 'en'
            (root / second).write_text(json.dumps({'body': [
                {'content': 'Episode two', 'from': 0.2, 'to': 1.5}]}))
            tracks.append(dict(lan='en', subtitle_url=self.sample.url(second)))
        index = dict(code=0, data=dict(cid=202, subtitle=dict(subtitles=tracks)))
        (root / 'index.json').write_text(json.dumps(index))
        p = self.open(f"""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import requests
from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.utils.networking import std_headers
def page(self, url, *args, **kwargs):
    return ('window.__INITIAL_STATE__=' +
            '{{"videoData":{{"bvid":"BV1234567890","title":"课程","pages":[{{"cid":101}},{{"cid":202}}]}}}}',
            SimpleNamespace(url=url))
BiliBiliIE._download_webpage_handle = page
BiliBiliIE._download_json = lambda *a, **kw: dict(data=[dict(page=1), dict(page=2)])
BiliBiliIE._download_playinfo = lambda *a, **kw: dict(dash=True)
BiliBiliIE.extract_formats = lambda *a: [{video!r}]
original = requests.Session.send
def send(session, request, **opts):
    if request.url.startswith('https://api.bilibili.com/x/player/wbi/v2?'):
        assert parse_qs(urlsplit(request.url).query) == dict(bvid=['BV1234567890'], cid=['202'])
        # The public player endpoint rejects the generic Requests client (HTTP 412).
        assert request.headers['User-Agent'] == std_headers['User-Agent']
        assert request.headers['Accept-Encoding'] == 'identity'
        request.url = {self.sample.url('index.json')!r}
        open({str(root / 'requested')!r}, 'a').close()
    return original(session, request, **opts)
requests.Session.send = send
from macos.engine.media_requests import Network
proxies = Network.proxies
Network.proxies = lambda self, url: ({{}} if url.startswith('https://api.bilibili.com/x/player/wbi/v2?')
                                      else proxies(self, url))
""" + injection)
        item = self.client.parse(p, 'https://www.bilibili.com/video/BV1234567890?p=2')
        params = dict(self.client.directory(), resultId=item['resultId'], formatId=item['formats'][0]['formatId'])
        if second:
            params['basename'] = '课程'
        return p, params

    def test_bilibili_current_episode_cc_deferred_until_opt_in(self):
        root = self.sample.root
        p, params = self.bilibili()
        self.download(p, params, False)
        self.assertFalse((root / 'requested').exists())
        result, = self.download(p, params)['subtitleResults']
        self.assertTrue((root / 'requested').exists())
        self.assertEqual((result['kind'], result['language']), ('automatic', 'zh'))
        self.assertEqual(Path(result['path']).read_text(), '1\n00:00:00,150 --> 00:00:01,250\n第二集\n\n')
        valid = (root / 'cc.json').read_bytes()
        for content in (None, 42, '   '):
            with self.subTest(content=content):
                (root / 'cc.json').write_text(json.dumps({'body': [
                    {'content': '正常', 'from': 0.1, 'to': 0.5},
                    {'content': content, 'from': 0.6, 'to': 1.5}]}))
                invalid, = self.download(p, params)['subtitleResults']
                self.assertEqual(invalid['status'], 'failed')
                self.assertEqual(invalid['code'], 'invalid_subtitle')
                self.assertEqual(len(list(self.client.dest.glob('*.srt'))), 1)
        (root / 'cc.json').write_bytes(valid)
        index = json.loads((root / 'index.json').read_text())
        restricted = dict(index, data=dict(cid=202, need_login_subtitle=True, subtitle=dict(subtitles=[])))
        (root / 'index.json').write_text(json.dumps(restricted))
        limited, = self.download(p, params)['subtitleResults']
        self.assertEqual(limited, dict(status='failed', code='subtitle_login_required'))
        index['data']['cid'] = 101
        (root / 'index.json').write_text(json.dumps(index))
        bad, = self.download(p, params)['subtitleResults']
        self.assertEqual(bad['status'], 'failed')
        self.assertEqual(bad['code'], 'invalid_subtitle')
        self.assertEqual(len(list(self.client.dest.glob('*.srt'))), 1)
        self.client.stop(p)

    def test_bilibili_cc_timeout_keeps_ai_and_same_name_file(self):
        client = self.client
        # Deterministic failure at the HTTP boundary. The generic timeout test
        # exercises a real stalled socket.
        p, params = self.bilibili('en.json', f"""
def timeout(session, request, **opts):
    if request.url == {self.sample.url('en.json')!r}:
        open({str(self.sample.root / 'timed-out')!r}, 'x').close()
        raise requests.exceptions.ReadTimeout()
    return send(session, request, **opts)
requests.Session.send = timeout
""")
        occupied = client.dest / '课程.zh.srt'
        occupied.write_bytes(b'user edit')
        original = occupied.stat().st_ino
        event = self.download(p, params)
        self.assertTrue((self.sample.root / 'timed-out').exists())
        zh, en = event['subtitleResults']
        saved = client.dest / '课程.zh (2).srt'
        self.assertEqual((zh['status'], zh['kind'], zh['language'], zh['path']),
                         ('delivered', 'automatic', 'zh', str(saved)))
        self.assertEqual(saved.read_bytes(), '1\n00:00:00,150 --> 00:00:01,250\n第二集\n\n'.encode())
        self.assertEqual(en, dict(status='failed', code='fetch_failed', language='en', kind='manual'))
        client.stop(p)
        p = self.open()
        history, = client.call(p, 'history')['result']['items']
        self.assertEqual(history['subtitleResults'], event['subtitleResults'])
        client.stop(p)
        self.assertEqual((occupied.stat().st_ino, occupied.read_bytes()), (original, b'user edit'))
        self.assertEqual(set(client.dest.iterdir()), {occupied, saved, Path(event['path'])})

    def test_bilibili_cc_cancel_before_late_second_track(self):
        client = self.client
        observed = self.sample.root / 'late-response'
        p, params = self.bilibili('blocked', f"""
from pathlib import Path
from macos.engine import media_subtitles
read = media_subtitles._read
def observe(task, label, track):
    result, data = read(task, label, track)
    if label['language'] == 'en' and data:
        Path({str(observed)!r}).write_bytes(data)
    return result, data
media_subtitles._read = observe
""")
        ref = client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True)['result']
        self.assertTrue(self.sample.blocked.wait(5))
        occupied = client.dest / '课程.zh.srt'
        occupied.write_bytes(b'user edit')
        original = occupied.stat().st_ino
        self.assertEqual(client.call(p, 'pause', **ref)['error']['code'], 'invalid_task')
        self.assertTrue(client.call(p, 'cancel', **ref)['result']['accepted'])
        self.assertFalse(observed.exists())
        self.sample.release.set()  # A valid CC response arrives after cancellation.
        self.assertEqual(client.finish(p, ref['taskId'])[-1]['status'], 'cancelled')
        self.assertEqual(observed.read_bytes(), b'1\n00:00:00,200 --> 00:00:01,500\nEpisode two\n\n')
        client.stop(p)
        p = self.open()
        self.assertFalse(client.call(p, 'history')['result']['items'])
        self.assertFalse(client.call(p, 'jobs')['result']['items'])
        self.assertFalse(list((client.library / '.vd-media').iterdir()))
        client.stop(p)
        self.assertEqual(list(client.dest.iterdir()), [occupied])
        self.assertEqual((occupied.stat().st_ino, occupied.read_bytes()), (original, b'user edit'))

    def test_bilibili_and_inline_crash_after_first_srt(self):
        client = self.client
        crash = """
from macos.engine import media_storage
rename = media_storage._exclusive
def interrupt(src_fd, src, dst_fd, dst):
    rename(src_fd, src, dst_fd, dst)
    if dst.endswith('.zh.srt'):
        os._exit(78)
media_storage._exclusive = interrupt
"""
        for source in ('bilibili', 'inline'):
            with self.subTest(source=source):
                client.library = client.home / source
                client.dest = client.home / ('out-' + source)
                client.dest.mkdir()
                if source == 'bilibili':
                    p, params = self.bilibili('en.json', crash)
                    kind, content = 'automatic', '第二集'
                else:
                    p = self.open(self.two_tracks(inline='1\n00:00:00,150 --> 00:00:01,250\n内联') + crash)
                    params = self.selection(p)
                    kind, content = 'manual', '内联'
                self.assertIn('result', client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True))
                self.assertEqual(p.wait(timeout=10), 78)
                video, zh = client.dest / '课程.mp4', client.dest / '课程.zh.srt'
                self.assertEqual(set(client.dest.iterdir()), {video, zh})
                self.assertEqual(video.read_bytes(), (self.sample.root / 'clip.mp4').read_bytes())
                self.assertEqual(zh.read_bytes(), f'1\n00:00:00,150 --> 00:00:01,250\n{content}\n\n'.encode())
                # Even a byte-identical second file has no ownership proof.
                en = client.dest / '课程.en.srt'
                en.write_text('1\n00:00:00,200 --> 00:00:01,500\nEpisode two\n\n' if source == 'bilibili'
                              else '1\n00:00:00,001 --> 00:00:00,900\nEnglish\n\n')
                before = {f: (f.stat().st_ino, f.read_bytes()) for f in client.dest.iterdir()}
                p = self.open()
                job, = client.call(p, 'jobs')['result']['items']
                self.assertEqual(job['status'], 'unknown')
                ref = dict(jobId=job['jobId'], version=job['version'])
                self.assertIn('error', client.call(p, 'retry', **ref, fromStart=True))
                receipt = client.call(p, 'reconcile', **ref)['result']
                end = client.finish(p, receipt['taskId'])[-1]
                self.assertEqual((end['status'], end['path']), ('delivered', str(video)))
                first, second = end['subtitleResults']
                self.assertEqual((first['status'], first['kind'], first['language'], first['path']),
                                 ('delivered', kind, 'zh', str(zh)))
                self.assertEqual(first['identity']['inode'], before[zh][0])
                self.assertEqual(base64.b64decode(first['sha256']), hashlib.sha256(before[zh][1]).digest())
                self.assertEqual(second, dict(status='failed', code='interrupted', language='en', kind='manual'))
                history, = client.call(p, 'history')['result']['items']
                self.assertEqual(history['subtitleResults'], end['subtitleResults'])
                client.stop(p)
                self.assertEqual(before, {f: (f.stat().st_ino, f.read_bytes()) for f in client.dest.iterdir()})

    def two_tracks(self, *, inline=None):
        self.sample.root.joinpath('zh.vtt').write_text('WEBVTT\n\n00:00.001 --> 00:00.900\n中文')
        self.sample.root.joinpath('en.vtt').write_text('WEBVTT\n\n00:00.001 --> 00:00.900\nEnglish')
        return f"""
from macos.engine.media_core import MediaCore
retain = MediaCore.retain
def tracks(core, result_id, video, formats):
    video.info.update(language='en')
    if {inline is not None}:
        video.info['subtitles']['zh'] = [dict(data={inline!r}, ext='srt')]
    video.info['subtitles']['en'] = [dict(url={self.sample.url('en.vtt')!r}, ext='vtt')]
    retain(core, result_id, video, formats)
MediaCore.retain = tracks
"""

    def test_receipt_loss_inspects_each_file_without_republishing(self):
        client = self.client
        for stage in ('before', 'after', 'replaced', 'changed', 'video_moved', 'commit'):
            with self.subTest(stage=stage):
                client.library = client.home / stage
                client.dest = client.home / ('out-' + stage)
                client.dest.mkdir()
                p = self.open(self.two_tracks() + f"""
from macos.engine import media_storage, media_jobs
rename = media_storage._exclusive
finish = media_jobs.Jobs.finish
def crash(src_fd, src, dst_fd, dst):
    if dst.endswith('.en.srt') and '{stage}' == 'before':
        os._exit(78)
    rename(src_fd, src, dst_fd, dst)
    if dst.endswith('.en.srt') and '{stage}' not in ('before', 'commit'):
        os._exit(78)
def lost(*args):
    finish(*args)
    os._exit(78)
media_storage._exclusive = crash
media_jobs.Jobs.finish = lost
""")
                params = self.selection(p)
                self.assertIn('result', client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True))
                self.assertEqual(p.wait(timeout=10), 78)
                video = client.dest / '课程.mp4'
                zh, en = client.dest / '课程.zh.srt', client.dest / '课程.en.srt'
                self.assertEqual(video.read_bytes(), (self.sample.root / 'clip.mp4').read_bytes())
                self.assertIn('中文', zh.read_text())
                if stage == 'video_moved':
                    elsewhere = video.rename(client.dest / 'moved.mp4')
                if stage == 'replaced':
                    moved = en.rename(client.dest / 'moved.srt')
                    en.write_bytes(moved.read_bytes())
                if stage == 'changed':
                    en.chmod(0o600)
                    en.write_bytes(b'x' * en.stat().st_size)
                before = {f: (f.stat().st_ino, f.read_bytes()) for f in client.dest.iterdir()}
                p = self.open()
                jobs = client.call(p, 'jobs')['result']['items']
                if stage == 'commit':
                    self.assertFalse(jobs)
                else:
                    job, = jobs
                    self.assertEqual(job['status'], 'unknown')
                    ref = dict(jobId=job['jobId'], version=job['version'])
                    self.assertIn('error', client.call(p, 'retry', **ref, fromStart=True))
                    receipt = client.call(p, 'reconcile', **ref)['result']
                    end = client.finish(p, receipt['taskId'])[-1]
                    if stage == 'video_moved':
                        self.assertEqual(end['code'], 'unknown_outcome')
                        self.assertEqual([t['status'] for t in end['subtitleResults']], ['delivered'] * 2)
                        self.assertFalse(client.call(p, 'history')['result']['items'])
                        elsewhere.rename(video)
                        before[video] = before.pop(elsewhere)
                        ref['version'] = end['version']
                        receipt = client.call(p, 'reconcile', **ref)['result']
                        end = client.finish(p, receipt['taskId'])[-1]
                    self.assertEqual(end['status'], 'delivered')
                    self.assertIn('error', client.call(p, 'reconcile', **ref))
                history, = client.call(p, 'history')['result']['items']
                first, second = history['subtitleResults']
                self.assertEqual((first['status'], first['path']), ('delivered', str(zh)))
                if stage in ('after', 'video_moved', 'commit'):
                    self.assertEqual((second['status'], second['path']), ('delivered', str(en)))
                    self.assertEqual(base64.b64decode(second['sha256']), hashlib.sha256(en.read_bytes()).digest())
                else:
                    self.assertEqual(second['status'], 'unknown')
                    self.assertNotIn('path', second)
                if stage == 'commit':
                    client.call(p, 'clearHistory')
                else:
                    client.call(p, 'removeHistory', jobId=history['jobId'])
                self.assertFalse(client.call(p, 'history')['result']['items'])
                client.stop(p)
                self.assertEqual(before, {f: (f.stat().st_ino, f.read_bytes()) for f in client.dest.iterdir()})

    def test_cancel_waits_for_blocked_second_track(self):
        client = self.client
        p = self.open(self.two_tracks().replace('en.vtt', 'blocked'))
        params = self.selection(p)
        ref = client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True)['result']
        self.assertTrue(self.sample.blocked.wait(5))
        self.assertTrue(client.call(p, 'cancel', **ref)['result']['accepted'])
        self.assertFalse(list(client.dest.iterdir()))
        self.sample.release.set()
        end = client.finish(p, ref['taskId'])[-1]
        self.assertEqual(end['status'], 'cancelled')
        self.assertFalse(client.call(p, 'history')['result']['items'])
        self.assertFalse(client.call(p, 'jobs')['result']['items'])
        self.assertFalse(list((client.library / '.vd-media').iterdir()))
        client.stop(p)
        self.assertFalse(list(client.dest.iterdir()))

    def test_paused_choice_survives_restart(self):
        client = self.client
        p = self.open()
        item = client.parse(p, self.sample.url('slow.mp4'))
        params = dict(client.directory(), basename='暂停', resultId=item['resultId'],
                      formatId=item['formats'][0]['formatId'])
        ref = client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True)['result']
        self.assertTrue(self.sample.started.wait(5))
        self.assertTrue(client.call(p, 'pause', **ref)['result']['accepted'])
        self.sample.release.set()
        self.assertEqual(client.finish(p, ref['taskId'])[-1]['status'], 'paused')
        client.stop(p)
        p = self.open()
        job, = client.call(p, 'jobs')['result']['items']
        self.assertTrue(job['subtitles'])
        self.assertFalse(list(client.dest.iterdir()))
        resumed = client.call(p, 'continue', jobId=job['jobId'], version=job['version'],
                              fromStart=True, subtitles=False)['result']
        event = client.finish(p, resumed['taskId'])[-1]
        self.assertEqual(event['subtitleResults'], [dict(status='missing')])
        self.assertEqual(Path(event['path']).read_bytes(), (self.sample.root / 'slow.mp4').read_bytes())
        client.stop(p)

    def test_first_receipt_rechecked_before_reporting_second(self):
        client = self.client
        p = self.open(self.two_tracks() + f"""
from pathlib import Path
from macos.engine import media_storage
rename = media_storage._exclusive
def swap(src_fd, src, dst_fd, dst):
    if dst.endswith('.en.srt'):
        first = Path({str(client.dest / '课程.zh.srt')!r})
        first.rename(first.with_name('moved.srt'))
        first.write_bytes(b'user replacement')
    rename(src_fd, src, dst_fd, dst)
media_storage._exclusive = swap
""")
        first, second = self.download(p, self.selection(p))['subtitleResults']
        self.assertEqual(first['status'], 'unknown')
        self.assertNotIn('path', first)
        self.assertEqual(second['status'], 'delivered')
        self.assertEqual((client.dest / '课程.zh.srt').read_bytes(), b'user replacement')
        self.assertIn('中文', (client.dest / 'moved.srt').read_text())
        client.stop(p)

    def test_shutdown_during_second_save_drains_then_confirms_history(self):
        client = self.client
        p = self.open(self.two_tracks() + """
import threading
from macos.engine import media_storage
closed = threading.Event()
init = MediaCore.__init__
rename = media_storage._exclusive
def setup(self):
    init(self)
    pause = self.downloads.manager.pause_for_exit
    def signal():
        pause()
        closed.set()
    self.downloads.manager.pause_for_exit = signal
def wait(src_fd, src, dst_fd, dst):
    if dst.endswith('.en.srt') and not closed.wait(5):
        raise OSError('shutdown deadline')
    rename(src_fd, src, dst_fd, dst)
MediaCore.__init__ = setup
media_storage._exclusive = wait
""")
        params = self.selection(p)
        ref = client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True)['result']
        while client.read(p).get('stage') != 'saving':
            pass
        self.assertIn('error', client.call(p, 'cancel', **ref))
        client.stop(p)
        self.assertEqual(p.events[-1]['status'], 'delivered')
        self.assertEqual([r['status'] for r in p.events[-1]['subtitleResults']], ['delivered', 'delivered'])
        again = self.open()
        item, = client.call(again, 'history')['result']['items']
        self.assertEqual(item['subtitleResults'], p.events[-1]['subtitleResults'])
        self.assertEqual(len(list(client.dest.iterdir())), 3)
        client.stop(again)

    def test_last_track_verification_cannot_mask_a_changed_earlier_file(self):
        client = self.client
        for stage, name in [('reopen', '课程.mp4'), ('reopen', '课程.zh.srt'), ('shutdown', '课程.zh.srt')]:
            with self.subTest(stage=stage, name=name):
                client.library = client.home / (stage + name)
                client.dest = client.home / ('out-' + stage + name)
                client.dest.mkdir()
                target = client.dest / name
                swap = f"""
from pathlib import Path
original_open = os.open
def swap_at_last_track(path, *args, **kwargs):
    if path == '课程.en.srt':
        os.open = original_open
        target = Path({str(target)!r})
        old = target.rename(target.with_name('original'))
        target.write_bytes(old.read_bytes())
    return original_open(path, *args, **kwargs)
os.open = swap_at_last_track
"""
                p = self.open(self.two_tracks() + """
from macos.engine.media_jobs import Jobs
from macos.engine.media_core import MediaError
finish = Jobs.finish
def fail(*args, **kwargs):
    Jobs.finish = finish
    raise MediaError('library_write')
Jobs.finish = fail
""" + (swap if stage == 'shutdown' else ''))
                params = self.selection(p)
                ref = client.call(p, 'download', **params, operationId=uuid4().hex, subtitles=True)['result']
                event = client.finish(p, ref['taskId'])[-1]
                self.assertEqual(event['code'], 'unknown_outcome')
                if stage == 'shutdown':
                    self.assertEqual(client.call(p, 'shutdown')['error']['code'], 'library_write')
                    client.stop(p)
                    p = self.open()
                else:
                    p.kill()
                    p.wait(timeout=5)
                    p = self.open(swap)
                    job, = client.call(p, 'jobs')['result']['items']
                    retry = client.call(p, 'reconcile', jobId=job['jobId'], version=job['version'])['result']
                    event = client.finish(p, retry['taskId'])[-1]
                self.assertEqual(target.read_bytes(), (client.dest / 'original').read_bytes())
                history = client.call(p, 'history')['result']['items']
                if name.endswith('.mp4'):
                    self.assertEqual(event['status'], 'failed')
                    self.assertEqual(event['code'], 'unknown_outcome')
                    self.assertFalse(history)
                    self.assertEqual([t['status'] for t in event['subtitleResults']], ['delivered'] * 2)
                else:
                    item, = history
                    self.assertEqual(item['status'], 'delivered')
                    first, last = item['subtitleResults']
                    self.assertEqual(first['status'], 'unknown')
                    self.assertNotIn('path', first)
                    self.assertEqual(last['status'], 'delivered')
                client.stop(p)
