"""Bilibili list adapter with synthetic responses and a disposable upstream home."""
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import requests

from macos.engine import media_bili as bili
from macos.engine.media_access import AccessStore
from macos.engine.media_core import MediaError


SPACE = 'https://space.bilibili.com/123'
FAV = 'https://www.bilibili.com/list/ml42'
VIDEO = 'https://www.bilibili.com/video/BV1111111111/'


class ListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home = cls.enterClassContext(tempfile.TemporaryDirectory())
        data = Path(home, 'VideoDownloader')
        data.mkdir()
        (data / 'config.json').write_text('{}')
        cls.enterClassContext(patch.dict(os.environ, HOME=home, APPDATA=home, NO_PROXY='*'))

    def test_supported_routes_only(self):
        for url, expected in [
            (SPACE, dict(type='space', mid='123')),
            (SPACE + '/upload/video/', dict(type='space', mid='123')),
            (FAV + '?next=bilibili.com/watchlater', dict(type='fav', fid='42')),
            ('https://bilibili.com/medialist/detail/ml42/', dict(type='fav', fid='42')),
            (SPACE + '/favlist?fid=42', dict(type='fav', mid='123', fid='42')),
            (SPACE + '/favlist?fid=42&ftype=collect', dict(type='season', mid='123', sid='42')),
            (SPACE + '/lists/42?type=series', dict(type='series', mid='123', sid='42')),
            (SPACE + '/channel/collectiondetail?sid=42', dict(type='season', mid='123', sid='42')),
            ('https://www.bilibili.com/list/watchlater/', dict(type='watchlater')),
        ]:
            with self.subTest(url=url):
                self.assertEqual(bili.classify(url), expected)
        for url in [VIDEO + '?p=2&next=' + FAV, 'https://example.invalid/' + FAV, FAV + 'extra',
                    SPACE + '/unsupported', SPACE + '/favlist?fid=42&fid=43', SPACE + '/lists/42/other',
                    'https://notbilibili.com/list/ml42', 'https://space.bilibili.com:123/123',
                    'https://user@space.bilibili.com/123', SPACE + '/channel/seriesdetail?sid=4x']:
            with self.subTest(url=url):
                self.assertIsNone(bili.classify(url))

    def setUp(self):
        self.stop = threading.Event()
        self.calls = []
        self.answers = []
        self.enterContext(patch('macos.engine.media_requests.system_settings', return_value={}))
        self.enterContext(patch('requests.adapters.HTTPAdapter.send', side_effect=self.respond))

    def respond(self, request, **options):
        self.calls.append((request.url, dict(request.headers), options['proxies']))
        status, headers, payload = self.answers.pop(0)
        reply = requests.Response()
        reply.request, reply.url, reply.status_code = request, request.url, status
        reply.headers.update(headers)
        reply.raw = BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        return reply

    def test_short_aliases_only_follow_anonymous_allowed_redirects(self):
        start = 'https://b23.tv/first'
        middle = 'https://bili2233.cn/next'
        for target in (FAV, VIDEO + '?p=2'):
            self.calls.clear()
            self.answers = [(302, {'Location': middle, 'Set-Cookie': 'a=1'}, b''),
                            (301, {'Location': target}, b'')]
            self.assertEqual(bili.resolve_short(start, self.stop), target)
            self.assertEqual([u for u, _, _ in self.calls], [start, middle])
            for _, headers, _ in self.calls:
                self.assertFalse({'Cookie', 'Authorization'} & headers.keys())
        for location in ['http://b23.tv/plain', '//b23.tv.invalid/path', 'https://www.bilibili.com:9443/list/ml42',
                         'https://foo@space.bilibili.com/1', 'https://www.bilibili.com/login']:
            with self.subTest(location=location):
                self.answers = [(302, {'Location': location}, b'')]
                with self.assertRaisesRegex(MediaError, 'unsupported_url'):
                    bili.resolve_short(start, self.stop)
        self.assertEqual(bili.resolve_short(VIDEO, self.stop), VIDEO)
        self.stop.set()
        with self.assertRaisesRegex(MediaError, 'cancelled'):
            bili.resolve_short(start, self.stop)

    def test_favorites_read_one_page_and_only_publish_video_fields(self):
        media = [
            dict(type=2, bvid='BV1111111111', title='  标题\n演示  ', attr=0, upper={'mid': 42}),
            dict(type=2, bvid='BV1111111111', title='duplicate'),
            dict(type=2, bvid='BV2222222222', title='失效', attr=1),
            dict(type=8, bvid='BV3333333333', title='音频'),
            dict(type=2, bvid='../../../../../bad'),
        ]
        first = dict(info=dict(media_count=25, title='演示'), medias=media, has_more=True)
        last = dict(medias=[media[0], dict(type=2, bvid='BV4444444444')], has_more=False)
        self.answers = [(200, {}, dict(code=0, data=d)) for d in (first, last)]
        reader = bili.Reader(None, FAV, None)
        seen = set()
        page = reader.read('', 1, seen, stop=self.stop)
        self.assertFalse(seen)
        self.assertEqual(page['entries'], [
            dict(url=VIDEO, title='标题 演示', invalid=False),
            dict(url=VIDEO.replace('1111111111', '2222222222'), title='失效', invalid=True)])
        self.assertTrue(page['more'])
        self.assertEqual(page['total'], 25)
        self.assertEqual(page['source'], dict(key='fav:42', label='收藏夹 · 演示'))
        self.assertEqual(page['sources'], [page['source']])
        self.assertEqual(len(self.calls), 1)
        self.assertIn('/x/v3/fav/resource/list?media_id=42&pn=1&ps=20', self.calls[0][0])
        seen.update(entry['url'] for entry in page['entries'])
        last = reader.read('fav:42', 2, seen, stop=self.stop)
        self.assertFalse(last['more'])
        self.assertEqual([e['title'] for e in last['entries']], ['BV4444444444'])
        self.assertIn('pn=2', self.calls[-1][0])

    def test_favorites_distinguish_empty_malformed_and_unavailable(self):
        reader = bili.Reader(None, FAV, None)
        self.answers = [(200, {}, dict(code=0, data=dict(medias=None, info=dict(media_count=0))))]
        page = reader.read('', 1, set(), stop=self.stop)
        self.assertEqual((page['entries'], page['total'], page['more']), ([], 0, False))
        for status, body, expected in [
            (200, dict(code=11010), 'list_missing'), (200, dict(code=53013), 'access_denied'),
            (403, {}, 'access_denied'), (200, dict(code=-352), 'site_restricted'),
            (200, dict(code=-412, message='安全验证'), 'site_restricted'),
            (412, dict(code=-352), 'site_restricted'), (200, dict(code=0, data={}), 'list_failed'),
            (200, b'not json', 'list_failed'), (502, {}, 'network_failed'),
        ]:
            with self.subTest(status=status, body=body):
                self.answers = [(status, {}, body)]
                with self.assertRaisesRegex(MediaError, expected):
                    reader.read('', 1, set(), stop=self.stop)

    def test_rate_backoff_is_bounded_and_stop_is_per_call(self):
        reader = bili.Reader(None, FAV, None)
        self.answers = [(412, {}, b''), (200, {}, dict(code=-412)), (200, {}, dict(code=-412))]
        with patch.object(self.stop, 'wait') as wait, self.assertRaisesRegex(MediaError, 'site_restricted'):
            reader.read('', 1, set(), stop=self.stop)
        self.assertEqual([c.args for c in wait.call_args_list], [(2,), (5,)])
        self.answers = [(200, {}, dict(code=-412)), (200, {}, dict(code=0, data=dict(medias=[])))]
        with patch.object(self.stop, 'wait', side_effect=lambda _: self.stop.set()):
            with self.assertRaisesRegex(MediaError, 'cancelled'):
                reader.read('', 1, set(), stop=self.stop)
        self.assertEqual(reader.read('', 1, set(), stop=threading.Event())['entries'], [])

    def test_grant_never_follows_api_redirect_or_escapes_in_a_title(self):
        core = SimpleNamespace(access=AccessStore())
        revision = str(uuid4())
        core.access.install('bilibili', revision, [
            dict(name='SESSDATA', value='test-secret', domain='bilibili.com', secure=True, path='/', hostOnly=False)])
        reader = bili.Reader(core, FAV, revision)
        self.answers = [(302, {'Location': 'https://other.invalid/'}, b''),
                        (200, {}, dict(code=0, data=dict(medias=[], info=dict(title='test%2Dsecret'))))]
        with self.assertRaisesRegex(MediaError, 'list_failed'):
            reader.read('', 1, set(), stop=self.stop)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1].get('Cookie'), 'SESSDATA=test-secret')
        with self.assertRaisesRegex(MediaError, 'access_denied'):
            reader.read('', 1, set(), stop=self.stop)
        core.access.revoke_all()
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            reader.read('', 1, set(), stop=self.stop)
        self.assertEqual(len(self.calls), 2)

    def test_malformed_fields_do_not_invent_progress(self):
        reader = bili.Reader(None, FAV, None)
        for data in [dict(medias=[], has_more='false'), dict(medias=[None]),
                     dict(medias=None, info=dict(media_count=42), has_more=False)]:
            self.answers = [(200, {}, dict(code=0, data=data))]
            with self.subTest(data=data), self.assertRaisesRegex(MediaError, 'list_failed'):
                reader.read('', 1, set(), stop=self.stop)
