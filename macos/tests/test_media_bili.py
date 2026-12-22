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
from urllib.parse import parse_qs, urlsplit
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

    def test_read_uses_shared_page_and_does_not_keep_prior_throttle_details(self):
        from app import bili_lists
        reader = bili.Reader(None, FAV, None)
        self.answers = [(200, {}, dict(code=-412)), (503, {}, b'')]
        with patch.object(self.stop, 'wait'), patch.object(
                bili_lists, 'video_page', wraps=bili_lists.video_page) as page:
            with self.assertRaisesRegex(MediaError, 'network_failed') as caught:
                reader.read('', 1, set(), stop=self.stop)
            page.assert_called_once()
            self.assertEqual(caught.exception.details, dict(stage='favorites', httpStatus=503))

    def test_product_identity_and_non_sensitive_diagnostics(self):
        from app import APP_VERSION
        core, revision = self.account()
        self.answers = [(200, {}, dict(code=0, data=dict(isLogin=True, mid=321))),
                        (200, {}, dict(code=-352, message='private link and title'))]
        with self.assertRaisesRegex(MediaError, 'site_restricted') as caught:
            bili.Reader(core, 'mine', revision).read('', 1, set(), stop=self.stop)
        self.assertEqual(caught.exception.details, dict(stage='folders', httpStatus=200, siteCode=-352))
        for _, headers, _ in self.calls:
            self.assertEqual(headers['User-Agent'], f'LinkDownloader/{APP_VERSION} (macOS)')
        self.answers = [(412, {}, b'<html>private</html>')]
        with self.assertRaisesRegex(MediaError, 'site_restricted') as caught:
            bili.Reader(None, FAV, None).read('', 1, set(), stop=self.stop)
        self.assertEqual(caught.exception.details, dict(stage='favorites', httpStatus=412))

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
        self.answers = [(429, {}, b'')]
        with self.assertRaisesRegex(MediaError, 'site_restricted') as caught:
            bili.resolve_short(start, self.stop)
        self.assertEqual(caught.exception.details, dict(stage='short', httpStatus=429))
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
        for hint in ('请先登陆', '访问受限', 'sign in'):
            self.answers = [(200, {}, dict(code=-412, message=hint))]
            with patch.object(self.stop, 'wait') as wait, self.assertRaisesRegex(MediaError, 'site_restricted'):
                reader.read('', 1, set(), stop=self.stop)
            wait.assert_not_called()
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

    def posts(self):
        from app import bili_lists
        self.enterContext(patch.object(bili_lists, '_mixin', dict(at=0, key='')))
        self.answers = [(200, {}, dict(code=0, data=dict(wbi_img=dict(img_url='a'*32, sub_url='b'*32))))]
        return bili.Reader(None, SPACE, None)

    def test_posts_continue_across_limit_and_retry_the_requested_page(self):
        reader = self.posts()
        seen = set()
        for page in range(1, 22):
            if page == 21:
                self.answers.append((200, {}, dict(code=-400)))
                with self.assertRaisesRegex(MediaError, 'list_failed'):
                    reader.read('up:123', page, seen, stop=self.stop)
            rows = [dict(bvid=f'BV1{n:09}') for n in range((page-1)*50, min(1001, page*50))]
            total = None if page < 10 else 1001 if page >= 20 else 1000
            data = dict(page=dict(count=total), list=dict(vlist=rows))
            self.answers.append((200, {}, dict(code=0, data=data)))
            result = reader.read('up:123' if seen else '', page, seen, stop=self.stop)
            self.assertEqual(result['source']['key'], 'up:123')
            self.assertEqual((result['total'], result['more'], result['alt']), (total, page < 21, False))
            seen.update(e['url'] for e in result['entries'])
        self.assertEqual(len(seen), 1001)
        from app import bili_lists
        numbers = []
        for url, _, _ in self.calls[1:]:
            self.assertEqual(urlsplit(url).path, '/x/space/wbi/arc/search')
            query = parse_qs(urlsplit(url).query)
            self.assertEqual(set(query), {'mid', 'ps', 'pn', 'order', 'platform', 'wts', 'w_rid', *bili_lists._DM})
            for key, value in bili_lists._DM.items():
                self.assertEqual(query[key], [value])
            numbers.append(int(query['pn'][0]))
        self.assertEqual(numbers, [*range(1, 22), 21])

    def test_posts_only_first_compatibility_failure_uses_alternate_source(self):
        reader = self.posts()
        self.answers.append((200, {}, dict(code=-400)))
        for page in (1, 2):
            data = dict(archives=[dict(bvid='BV1111111111')], page=dict(total=15))
            self.answers.append((200, {}, dict(code=0, data=data)))
            result = reader.read('', page, {VIDEO} if page == 2 else set(), page == 2, stop=self.stop)
            self.assertTrue(result['alt'])
            self.assertEqual(result['more'], page == 1)
            self.assertEqual(bool(result['note']), page == 2)
            self.assertEqual(urlsplit(self.calls[-1][0]).path, '/x/series/recArchivesByKeywords')

    def test_malformed_nav_is_not_a_compatible_first_page(self):
        for data in ({}, dict(wbi_img=dict(img_url='a'*64)), dict(wbi_img=dict(img_url='x', sub_url='y'))):
            reader = self.posts()
            self.calls.clear()
            self.answers = [(200, {}, dict(code=0, data=data)),
                            (200, {}, dict(code=0, data=dict(archives=[])))]
            with self.subTest(data=data), self.assertRaisesRegex(MediaError, 'list_failed'):
                reader.read('', 1, set(), stop=self.stop)
            self.assertEqual(len(self.calls), 1)

    def test_posts_stop_on_nav_denial_limits_or_network_failure(self):
        for status, body, expected in [
            (200, dict(code=-101), 'access_denied'), (200, dict(code=-412), 'site_restricted'),
            (200, dict(code=-352), 'site_restricted'), (200, dict(code=-400, message='验证'), 'site_restricted'),
            (412, b'', 'site_restricted'), (403, b'', 'access_denied'), (503, b'', 'network_failed'),
        ]:
            with self.subTest(status=status, body=body):
                reader = self.posts()
                self.calls.clear()
                if status == 200 and body['code'] == -101:
                    self.answers.clear()
                self.answers.append((status, {}, body))
                limit = len(self.answers)
                with self.assertRaisesRegex(MediaError, expected):
                    reader.read('', 1, set(), stop=self.stop)
                self.assertEqual(len(self.calls), limit)

    def test_empty_post_page_and_inconsistent_totals(self):
        reader = self.posts()
        for rows, reported, total in [([], 2, 2), ([dict(bvid='BV1222222222')], 0, None)]:
            data = dict(list=dict(vlist=rows), page=dict(count=reported))
            self.answers.append((200, {}, dict(code=0, data=data)))
            page = reader.read('up:123', 2, {VIDEO}, stop=self.stop)
            self.assertFalse(page['more'])
            self.assertEqual(page['total'], total)
            if not rows:
                self.assertTrue(page['note'])

    def test_explicit_sources_then_select_same_number_different_kinds(self):
        reader = bili.Reader(None, SPACE, None)
        lists = dict(items_lists=dict(seasons_list=[dict(meta='bad'), dict(meta=dict(season_id=42, name='甲'))],
                                      series_list=[dict(meta=dict(series_id=42, name='乙'))]))
        favs = dict(list=[dict(id=42, title='丙'), dict(id=43, title='隐藏', attr=1)])
        self.answers = [(200, {}, dict(code=0, data=d)) for d in (lists, favs)]
        result = reader.read('@sources', 1, set(), stop=self.stop)
        sources = result['sources']
        self.assertEqual([s['key'] for s in sources], ['up:123', 'season:123:42', 'series:123:42', 'fav:42'])
        self.assertEqual(result['entries'], [])
        self.assertEqual(result['note'], '')
        with self.assertRaisesRegex(MediaError, 'invalid_request'):
            reader.read('fav:43', 1, set(), stop=self.stop)
        media = [dict(bvid='BV1111111111', title='示例', type=2)]
        for index, (path, data) in enumerate([
            ('seasons_archives_list', dict(archives=media, page=dict(total=1))),
            ('series/archives', dict(archives=media, page=dict(total=1))),
            ('fav/resource/list', dict(medias=media, has_more=False)),
        ], 1):
            self.answers.append((200, {}, dict(code=0, data=data)))
            page = reader.read(sources[index]['key'], 1, set(), stop=self.stop)
            self.assertTrue(urlsplit(self.calls[-1][0]).path.endswith(path))
            self.assertEqual(page['source'], sources[index])
            self.assertEqual(page['entries'], [dict(url=VIDEO, title='示例', invalid=False)])
            self.assertFalse(page['more'])

    def test_malformed_sources_never_expose_uncertain_privacy_or_hide_valid_folders(self):
        for attr in (None, '1', False):
            reader = bili.Reader(None, SPACE, None)
            folder = dict(list=[dict(id=1, attr=attr), dict(id=2, attr=0)])
            self.answers = [(200, {}, dict(code=0, data=dict(items_lists=dict(seasons_list=[None])))),
                            (200, {}, dict(code=0, data=folder))]
            result = reader.read('@sources', 1, set(), stop=self.stop)
            self.assertEqual([s['key'] for s in result['sources']], ['up:123', 'fav:2'])
            self.assertTrue(result['note'])

    def test_partial_directory_and_restricted_directory(self):
        reader = bili.Reader(None, SPACE, None)
        self.answers = [(503, {}, b''), (200, {}, dict(code=0, data=dict(list=[dict(id=42)])))]
        result = reader.read('@sources', 1, set(), stop=self.stop)
        self.assertEqual([s['key'] for s in result['sources']], ['up:123', 'fav:42'])
        self.assertTrue(result['note'])
        self.answers = [(200, {}, dict(code=-352))]
        with self.assertRaisesRegex(MediaError, 'site_restricted'):
            reader.read('@sources', 1, set(), stop=self.stop)

    def test_direct_archive_page_limit_and_order(self):
        for kind, page_arg in [('season', 'page_num'), ('series', 'pn')]:
            reader = bili.Reader(None, SPACE + '/lists/42?type=' + kind, None)
            rows = [dict(bvid='BV1222222222'), dict(bvid='BV1111111111', attr=1)]
            data = dict(archives=rows, page=dict(total=1001))
            self.answers = [(200, {}, dict(code=0, data=data))]
            page = reader.read('', 10, set(), stop=self.stop)
            query = parse_qs(urlsplit(self.calls[-1][0]).query)
            self.assertEqual(query[page_arg], ['10'])
            self.assertEqual(query['sort_reverse' if kind == 'season' else 'sort'],
                             ['false' if kind == 'season' else 'desc'])
            self.assertEqual([e['title'] for e in page['entries']], ['BV1222222222', 'BV1111111111'])
            self.assertTrue(page['entries'][1]['invalid'])
            self.assertFalse(page['more'])
            self.assertTrue(page['note'])

    def account(self):
        core = SimpleNamespace(access=AccessStore())
        revision = str(uuid4())
        core.access.install('bilibili', revision, [
            dict(name='SESSDATA', value='fictional-session', domain='bilibili.com', secure=True, path='/', hostOnly=False)])
        return core, revision

    def test_personal_directory_only_then_authorized_selection(self):
        core, revision = self.account()
        reader = bili.Reader(core, 'mine', revision)
        self.assertFalse(self.calls)
        directory = [
            dict(isLogin=True, mid=123, uname='测试名'),
            dict(list=[dict(id=1, title='公开'), dict(id=2, title='仅自己', attr=1)]),
            dict(list=[dict(type=21, id=3, mid=789, title='教学')], has_more=True),
            dict(list=[dict(type=11, id=4, title='精选')], has_more=False),
            dict(count=1),
        ]
        self.answers = [(200, {}, dict(code=0, data=d)) for d in directory]
        menu = reader.read('', 1, set(), stop=self.stop)
        self.assertEqual([s['key'] for s in menu['sources']],
                         ['fav:1', 'fav:2', 'season:789:3', 'fav:4', 'watchlater'])
        self.assertIn('私密', menu['sources'][1]['label'])
        self.assertNotIn('测试名', str(menu))
        self.assertEqual(menu['entries'], [])
        self.assertNotIn('source', menu)
        self.assertIn('ps=1', self.calls[-1][0])
        item = dict(bvid='BV1111111111', type=2)
        for url, key, data in [
            ('mine', 'watchlater', dict(list=[item], count=1)),
            ('https://www.bilibili.com/watchlater/', '', dict(list=[item], count=1)),
            ('mine', 'fav:2', dict(medias=[item], info=dict(attr=1))),
            (FAV, '', dict(medias=[item], info=dict(attr=1))),
        ]:
            self.answers.append((200, {}, dict(code=0, data=data)))
            current = reader if key else bili.Reader(core, url, revision)
            self.assertEqual(current.read(key, 1, set(), stop=self.stop)['entries'][0]['url'], VIDEO)
        self.assertTrue(all(h.get('Cookie') == 'SESSDATA=fictional-session' for _, h, _ in self.calls))
        core.access.revoke_all()
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            reader.read('watchlater', 1, set(), stop=self.stop)

    def test_personal_access_and_site_denials_stop_subsequent_calls(self):
        for url in ('mine', 'https://www.bilibili.com/list/watchlater'):
            with self.assertRaisesRegex(MediaError, 'access_denied'):
                bili.Reader(None, url, None).read('', 1, set(), stop=self.stop)
        self.assertFalse(self.calls)
        core, revision = self.account()
        reader = bili.Reader(core, 'mine', revision)
        self.answers = [(200, {}, dict(code=0, data=dict(isLogin=False)))]
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            reader.read('', 1, set(), stop=self.stop)
        self.answers = [(200, {}, dict(code=0, data=dict(isLogin=True, mid=123))),
                        (200, {}, dict(code=0, data=dict(list=[dict(id=1)]))),
                        (200, {}, dict(code=-403))]
        menu = reader.read('', 1, set(), stop=self.stop)
        self.assertEqual([s['key'] for s in menu['sources']], ['fav:1'])
        self.assertTrue(menu['note'])
        self.assertEqual(len(self.calls), 4)

    def test_collected_network_error_leaves_watch_later_available(self):
        core, revision = self.account()
        reader = bili.Reader(core, 'mine', revision)
        self.answers = [(200, {}, dict(code=0, data=dict(isLogin=True, mid=123))),
                        (200, {}, dict(code=0, data=dict(list=[]))),
                        (503, {}, b''),
                        (200, {}, dict(code=0, data=dict(count=1)))]
        result = reader.read('', 1, set(), stop=self.stop)
        self.assertEqual(result['sources'], [dict(key='watchlater', label='稍后再看')])
        self.assertTrue(result['note'])
