"""A task uses only its own revision; imported cookies never enter yt-dlp's jar."""
import base64
import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4
import unittest

ROOT = Path(__file__).resolve().parents[2]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

import requests

from macos.engine.media_core import MediaError


def cookie(name='SESSDATA', value='fixture-session', **fields):
    return dict(dict(domain='bilibili.com', hostOnly=False, secure=True,
                     path='/member', expires=None, name=name, value=value), **fields)


class AccessTest(unittest.TestCase):
    def setUp(self):
        from macos.engine.media_access import AccessStore
        self.now = 100
        self.store = AccessStore(clock=lambda: self.now)
        self.identity = str(uuid4())

    def install(self, *cookies):
        revision = str(uuid4())
        self.store.install('bilibili', revision, list(cookies), self.identity)
        return self.store.lookup('https://b23.tv/link', revision)

    def test_only_bilibili_stream_expiry_and_signature_may_rotate(self):
        from macos.engine.media_selection import same_bilibili_stream
        base = 'https://upos-sz-mirrorali.bilivideo.com/upgcxcode/02/01/102/102-1-32.m4s'
        old = base + '?platform=pc&deadline=2000000001&upsig=' + 'a' * 32
        new = base + '?platform=pc&deadline=2000000002&upsig=' + 'b' * 32

        def track(url):
            return dict(url=url, url_candidates=[url, url.replace('mirrorali', 'mirrorhw')])

        self.assertTrue(same_bilibili_stream(track(old), track(new), '102', '32'))
        for cid, fid in [('101', '32'), ('102', '64'), (None, '32')]:
            self.assertFalse(same_bilibili_stream(track(old), track(new), cid, fid))
        for changed in (new.replace('platform=pc', 'platform=app'), new.replace('platform', 'file'),
                        new.replace('mirrorali', 'mirrorcos'), new.replace('102-1-', '102-2-'),
                        new.replace('upsig', 'token'), new + '&deadline=2000000003',
                        new + '#fragment', new + '&other=1', new + '&upsig=bad'):
            self.assertFalse(same_bilibili_stream(track(old), track(changed), '102', '32'))
        for fragment, altered in [('bilivideo.com', 'bilivideo.com.invalid'), ('https:', 'http:'),
                                  ('102-1-32', '999-1-32'), ('platform=pc', '%75psig=extra')]:
            self.assertFalse(same_bilibili_stream(track(old.replace(fragment, altered)),
                                                  track(new.replace(fragment, altered)), '102', '32'))
        for change in ([], [new], list(reversed(track(new)['url_candidates'])), [new, new + '&other=1']):
            self.assertFalse(same_bilibili_stream(track(old), dict(track(new), url_candidates=change), '102', '32'))

        def variant(url, tag):
            return track(url.replace('102-1-', f'102{tag}-1-'))

        # Some anthologies use an _nb variant for both audio and video.
        for suffix in ('_da3', '_nb1'):
            with self.subTest(suffix=suffix):
                self.assertTrue(same_bilibili_stream(variant(old, suffix), variant(new, suffix), '102', '32'))
                for other in ('_nb2', '_other1', ''):
                    self.assertFalse(same_bilibili_stream(variant(old, suffix), variant(new, other), '102', '32',
                                                         pin_common=True))
        self.assertFalse(same_bilibili_stream(variant(old, '_other1'), variant(new, '_other1'), '102', '32'))

        # Speed ranking can promote even an unchanged backup to primary.
        other = old.replace('102-1-32', '999-1-32')
        self.assertFalse(same_bilibili_stream(dict(url=old, url_candidates=[old, other]),
                                              dict(url=new, url_candidates=[new, other]), '102', '32'))

    def test_refresh_and_resume_keep_the_recorded_track(self):
        from types import SimpleNamespace
        from macos.engine.media_download import _same_selection
        from macos.engine.media_selection import selection

        page = 'https://www.bilibili.com/video/BV1234567890'
        option = SimpleNamespace(kind='video', format='v', variant='', streams=[('v', 0)])
        track = dict(format_id='v', url='https://sample.invalid/video', protocol='https', ext='mp4',
                     vcodec='h264', acodec='aac', width=1920, height=1080, fps=60, tbr=2100, abr=128,
                     language='en', audio_channels=2, dynamic_range='SDR', quality=80)
        old = dict(extractor_key='BiliBili', id='BV1234567890', webpage_url=page,
                   subtitles={'bili-cc': [dict(cid='102')]}, formats=[track])

        def saved(info):
            return selection(SimpleNamespace(url=page, info=info), option, False)['selection']

        # The existing job format must survive upgrades, including field order.
        original = 'a419ff1a6f89554770453bb5e2c76f229c0f867c1f15bc6d9a9de692498ca30c'
        self.assertEqual(saved(old), original)
        for field, value in [('fps', 30), ('dynamic_range', 'HDR'), ('quality', 64)]:
            changed = dict(old, formats=[dict(track, **{field: value})])
            self.assertFalse(_same_selection(old, changed, option))
            self.assertNotEqual(saved(changed), original)
        duplicate = dict(old, formats=[track, track])
        self.assertFalse(_same_selection(old, duplicate, option))
        with self.assertRaisesRegex(MediaError, 'invalid_selection'):
            saved(duplicate)
        # A new URL on a known public work may match a queued choice, never an in-flight retry.
        fresh = dict(old, formats=[dict(track, url=track['url'] + '?new')])
        self.assertEqual(saved(fresh), original)
        self.assertFalse(_same_selection(old, fresh, option))

    def test_bilibili_refresh_uses_only_verified_cdn_routes(self):
        from types import SimpleNamespace
        from macos.engine.media_download import _same_selection

        def track(fid, node, revision):
            path = f'/upgcxcode/02/01/102/102_da3-1-{fid}.m4s'
            query = (f'?platform=pc&deadline={2000000000 + revision}&upsig={revision:032x}'
                     f'&trid=t{revision}&qn_dyeid=q{revision}&oi={revision}&os=s{revision}&uparams=r{revision}'
                     f'&V={revision}&orderid={revision}')
            if revision == 2:
                query = '?' + '&'.join(reversed(query[1:].split('&')))
            def url(host):
                return 'https://' + host + '.bilivideo.com' + path + query
            urls = [url(node), url('upos-sz-mirrorali'), url('edge.mcdn')]
            return dict(format_id=fid, url=urls[0], url_candidates=urls, protocol='https',
                        quality=120 if fid == '30120' else None)

        def work(node, revision):
            return dict(extractor_key='BiliBili', webpage_url='https://www.bilibili.com/video/BV1111111111',
                        id='BV1111111111', subtitles={'bili-cc': [dict(cid='102')]},
                        formats=[track(fid, node, revision) for fid in ('30120', '30280')])

        option = SimpleNamespace(streams=[('30120', 'video'), ('30280', 'audio')])
        old, new = work('node1', 1), work('node2', 2)
        self.assertFalse(_same_selection(old, new, option))  # Never on a transfer retry.
        expected = [f['url_candidates'][1] for f in new['formats']]
        self.assertTrue(_same_selection(old, new, option, initial_bili=True))
        for fmt, url in zip(new['formats'], expected):
            self.assertEqual(fmt['url'], url)
            self.assertTrue(all(candidate == url for candidate in fmt.get('url_candidates', [])))
        self.assertEqual(old, work('node1', 1))
        mixed = work('node2', 2)
        mixed['formats'][1] = copy.deepcopy(old['formats'][1])
        wrong = mixed['formats'][1]['url'].replace('/102/102_', '/103/103_')
        for item in (old, mixed):
            item['formats'][1]['url_candidates'].append(wrong)
        self.assertTrue(_same_selection(old, mixed, option, initial_bili=True))
        self.assertEqual(mixed['formats'][1]['url_candidates'], old['formats'][1]['url_candidates'][:2])
        old = work('node1', 1)
        for field, value in [('quality', 80), ('fps', 30), ('vcodec', 'different')]:
            changed = work('node2', 2)
            changed['formats'][0][field] = value
            self.assertFalse(_same_selection(old, changed, option, initial_bili=True))
        for change in ('cid', 'audio', 'primary_path', 'unrelated', 'platform'):
            with self.subTest(change=change):
                changed = work('node2', 2)
                audio = changed['formats'][1]
                if change == 'cid':
                    changed['subtitles']['bili-cc'][0]['cid'] = '103'
                elif change == 'audio':
                    audio['format_id'] = '30281'
                elif change == 'primary_path':
                    audio['url'] = audio['url'].replace('_da3', '_da4')
                elif change == 'unrelated':
                    audio['url_candidates'][1] = audio['url_candidates'][1].replace('mirrorali', 'other')
                else:
                    audio['url_candidates'][1] = audio['url_candidates'][1].replace('platform=pc', 'platform=app')
                self.assertFalse(_same_selection(old, changed, option, initial_bili=True))

    def test_bilibili_unchanged_direct_file_does_not_promote_backups(self):
        from types import SimpleNamespace
        from macos.engine.media_download import _same_selection
        url = 'https://video.invalid/file.mp4'
        option = SimpleNamespace(streams=[('16', 'video')])
        old = dict(extractor_key='BiliBili', webpage_url='https://www.bilibili.com/video/BV1111111111',
                   id='BV1111111111', subtitles={'bili-cc': [dict(cid='102')]},
                   formats=[dict(format_id='16', url=url, url_candidates=[url, url + '?backup'])])
        fresh = copy.deepcopy(old)
        self.assertTrue(_same_selection(old, fresh, option, initial_bili=True))
        self.assertEqual(fresh['formats'][0]['url'], url)
        self.assertFalse(fresh['formats'][0].get('url_candidates'))
        changed = copy.deepcopy(old)
        changed['formats'][0]['url'] += '?changed'
        self.assertFalse(_same_selection(old, changed, option, initial_bili=True))

    def test_player_candidates_do_not_copy_member_urls_to_new_hosts(self):
        # Exercise the installed adapter without patching this test process.
        with tempfile.TemporaryDirectory() as tmp:
            probe = f"""
import sys
sys.path.insert(0, {str(ROOT)!r})
from macos.engine.media_core import MediaCore
engine = MediaCore()
try:
    from app import extractors
    base = 'https://upos-sz-mirrorali.bilivideo.com/upgcxcode/02/01/102/102-1-32.m4s?mid=873410265'
    backup = base.replace('mirrorali', 'mirrorcos')
    print(extractors.bili_url_candidates(base, [backup]) == [base, backup])
    print(extractors.bili_url_candidates(base, []) == [base])
finally:
    engine.close()
"""
            result = subprocess.run([sys.executable, '-I', '-B', '-c', probe], cwd=tmp,
                                    env=dict(HOME=tmp, APPDATA=tmp, TMPDIR=tmp, NO_PROXY='*'),
                                    capture_output=True, check=True, timeout=20)
            self.assertEqual(result.stdout.splitlines(), [b'True', b'True'])
            self.assertEqual(result.stderr, b'')

    def test_bilibili_expiry_during_transfer_requires_confirmation(self):
        # Explicit denial stops. Gone URLs can trigger a fresh extraction,
        # but a different resource or quality still needs confirmation.
        for status in (403, 410):
            for lower_on_retry in (False, True):
                with self.subTest(status=status, lower_on_retry=lower_on_retry):
                    self.check_transfer_retry(status, lower_on_retry)

    def check_transfer_retry(self, status, lower_on_retry):
        with tempfile.TemporaryDirectory() as tmp:
            probe = f"""
import sys
from pathlib import Path
from queue import Queue
from uuid import uuid4
sys.path.insert(0, {str(ROOT)!r})
from macos.engine.media_core import MediaCore
from macos.tests.bilibili_samples import install
extractions = install(Path.cwd(), second_status={status}, lower_on_retry={lower_on_retry!r})
engine = MediaCore()
try:
    grant = {cookie(path='/', value='synthetic-session')!r}
    engine.access.install('bilibili', {REVISION!r}, [grant], str(uuid4()))
    url = 'https://www.bilibili.com/video/BV1111111111?p=2'
    item, video, formats = next(engine.parse(url, access_revision={REVISION!r}))
    option = formats[item['formats'][0]['formatId']]
    def transfer():
        events = Queue()
        engine.downloads.start(video, option, str(Path.cwd()), 'probe', events.put)
        while (event := events.get(timeout=10))['status'] == 'progress':
            pass
        print(extractions(), event['status'], event.get('code'))

    transfer()
    # A higher quality originally shown on the card must never fall back
    # to a lower quality, even when the stream ID stays the same.
    selected = next(f for f in video.info['formats'] if f['format_id'] == option.format)
    selected['quality'] = 64
    transfer()
finally:
    engine.close()
"""
            result = subprocess.run([sys.executable, '-I', '-B', '-c', probe], cwd=tmp,
                                    env=dict(HOME=tmp, APPDATA=tmp, TMPDIR=tmp, NO_PROXY='*'),
                                    capture_output=True, check=True, timeout=20)
            expected = ([b'2 failed site_restricted', b'3 failed selection_changed'] if status == 403 else
                        [b'3 failed selection_changed', b'4 failed selection_changed'])
            self.assertEqual(result.stdout.splitlines(), expected)
            self.assertEqual(result.stderr, b'')

    def test_revocation_during_request_preparation(self):
        for mode in ("revoke", "expire"):
            access = self.install(cookie(expires=self.now + 1))
            request = requests.Request("GET", "https://www.bilibili.com/member").prepare()

            class Body:
                def __str__(body):
                    if mode == "revoke":
                        self.store.revoke("bilibili")
                    else:
                        self.now += 1
                    return "body"

            request.body = Body()
            with self.assertRaisesRegex(MediaError, "access_expired"):
                access.authorize(request)
            self.assertNotIn("Cookie", request.headers)

    def test_scope(self):
        access = self.install(cookie(), cookie('host', 'fixture-host', hostOnly=True, path='/'))

        def header(url):
            request = requests.Request('GET', url).prepare()
            access.authorize(request)
            return request.headers.get('Cookie')
        self.assertEqual(header('https://bilibili.com/member?x=1'),
                         'SESSDATA=fixture-session; host=fixture-host')
        self.assertEqual(header('https://api.bilibili.com/member/list'), 'SESSDATA=fixture-session')
        for url in ('https://api.bilibili.com/membership', 'https://b23.tv/member',
                    'https://abibilibili.com/member', 'https://bilibili.com.other.invalid/member',
                    'http://bilibili.com/member', 'https://api.bilibili.com/member/../private',
                    'https://api.bilibili.com/member/%2e%2e/private',
                    'https://api.bilibili.com/member/%2F..%2Fprivate'):
            with self.subTest(url=url):
                self.assertIsNone(header(url))
        with self.assertRaisesRegex(MediaError, 'access_denied'):
            self.store.lookup('https://www.douyin.com/', access.revision)

    def test_bad_input_does_not_replace_session(self):
        access = self.install(cookie())
        for fields in (dict(name='bad header'), dict(domain='com'), dict(domain='x.com'),
                       dict(value='fake;foo=bar'), dict(value='fake\r\nX: bad'),
                       dict(hostOnly=0), dict(secure='false'), dict(path='member'),
                       dict(expires=True), dict(expires=float('nan')), dict(expires=99)):
            with self.subTest(keys=list(fields)), self.assertRaises(MediaError):
                self.install(cookie(**fields))
        with self.assertRaises(MediaError):
            self.install(cookie(), cookie(domain='www.bilibili.com', value='other'))
        with self.assertRaises(MediaError):
            self.store.install('loopback', str(uuid4()), [cookie(domain='127.0.0.1')])
        self.assertIs(self.store.for_identity('bilibili', self.identity), access)

    def test_short_lived_cookie_is_not_a_login(self):
        revision = str(uuid4())
        self.store.install('xiaohongshu', revision, [
            cookie('web_session', domain='xiaohongshu.com', expires=130),
            cookie('aux', 'temporary', domain='xiaohongshu.com', expires=110),
            cookie('expired', '', domain='xiaohongshu.com', expires=0)])
        for alias in ('xhslink.com', 'xhslink.cn', 'rednote.com'):
            access = self.store.lookup('https://' + alias + '/link', revision)
            request = requests.Request('GET', 'https://' + alias + '/member').prepare()
            self.assertFalse(access.authorize(request))

        def header():
            request = requests.Request('GET', 'https://www.xiaohongshu.com/member').prepare()
            access.authorize(request)
            return request.headers['Cookie']
        self.assertEqual(header(), 'web_session=fixture-session; aux=temporary')
        self.now = 110
        self.assertEqual(header(), 'web_session=fixture-session')
        self.now = 130
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            header()

    def test_revocation_expiry_and_replay(self):
        first = copy.deepcopy(self.install(cookie()))
        second = self.install(cookie(expires=110))
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            first.check()
        with self.assertRaises(MediaError):
            self.store.install('bilibili', first.revision, [cookie()])
        second.check()
        self.now = 110
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            second.check()
        current = self.install(cookie())
        self.store.revoke('bilibili')
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            current.check()
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            self.store.for_identity('bilibili', self.identity)


REVISION = 'f0027647-816a-490b-a63e-61df5d91e55d'


class TrafficTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.root / 'out'
        self.out.mkdir()
        self.history = self.root / 'library'
        self.buffer = bytearray()
        self.calls = []
        self.pending = []
        self.engine = self.enterContext(subprocess.Popen(
            [sys.executable, '-I', '-B', __file__, '--library', str(self.history)],
            cwd=self.root, env=dict(HOME=str(self.root), APPDATA=str(self.root), TMPDIR=str(self.root),
                                     NO_PROXY='*', VD_MEDIA_LOOPBACK_ONLY='1'),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        self.addCleanup(self.engine.kill)
        self.send('hello', major=1)
        self.send('openLibrary')

        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                member = self.headers.get('Cookie') == 'SESSDATA=fixture-session'
                case.calls.append((self.path, member, 'Cookie' in self.headers))
                status, body, headers = case.route(self.path, member)
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except ConnectionError:
                    pass

        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def url(self, path, host='127.0.0.1'):
        return f'http://{host}:{self.port}{path}'

    def receive(self):
        while b'\n' not in self.buffer:
            self.assertTrue(select.select([self.engine.stdout], [], [], 12)[0])
            data = os.read(self.engine.stdout.fileno(), 65536)
            self.assertTrue(data, 'Engine exited before replying')
            self.buffer.extend(data)
        line, _, self.buffer = self.buffer.partition(b'\n')
        self.assertNotIn(b'fixture-session', line)
        return json.loads(line)

    request_id = 0

    def send(self, method, **params):
        self.request_id += 1
        frame = json.dumps(dict(method=method, id=self.request_id, params=params)).encode()
        self.engine.stdin.write(frame + b'\n')
        self.engine.stdin.flush()
        result = self.receive()
        while result.get('event') == 'task':
            self.pending.append(result)
            result = self.receive()
        self.assertEqual(result['id'], self.request_id)
        return result['result']

    def parse(self, path, *, member=True):
        self.send('parse', url=self.url(path), **(dict(accessRevision=REVISION) if member else {}))
        item = self.receive()
        if item['event'] == 'parse_end':
            return item['code']
        self.assertEqual(self.receive()['count'], 1)
        return item

    def download(self, item):
        info = self.out.stat()
        return self.send('download', resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                         operationId=str(uuid4()), directory=str(self.out), directoryDevice=str(info.st_dev),
                         directoryInode=str(info.st_ino))['taskId']

    def finished(self):
        while True:
            event = self.pending.pop(0) if self.pending else self.receive()
            self.assertEqual(event['event'], 'task')
            if event['status'] != 'progress':
                return event

    def shutdown(self):
        self.send('shutdown')
        self.assertEqual(self.engine.communicate(timeout=8), (b'', b''))
        self.assertEqual(self.engine.returncode, 0)
        for path in self.history.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'fixture-session', path.read_bytes())

    def test_denied(self):
        for status, reason in ((401, 'access_expired'), (403, 'access_denied')):
            self.route = lambda *_: (status, b'', {})
            self.assertEqual(self.parse('/member/page.html'), reason)
        self.shutdown()

    def test_recheck_before_download(self):
        def route(path, member):
            if path == '/member/page.html':
                html = f'<video src="/member/{stream}.mp4"></video>'
                return 200, html.encode(), {'Content-Type': 'text/html'}
            return 403, b'', {}

        self.route = route
        stream = 'hd'
        item = self.parse('/member/page.html')
        stream = 'sd'
        self.download(item)
        event = self.finished()
        self.assertEqual(event['status'], 'failed')
        self.assertEqual(event['code'], 'selection_changed')
        self.assertEqual(set(self.calls), {('/member/page.html', True, True)})
        self.assertFalse(list(self.out.iterdir()))
        self.shutdown()

    def test_member_and_anonymous_downloads(self):
        tools = ROOT / 'ffmpeg'
        member_started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        for name, size in (('hd', '320x180'), ('sd', '160x90')):
            subprocess.run([
                tools / 'ffmpeg', '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate=10:duration=3',
                '-f', 'lavfi', '-i', 'sine=duration=3', '-c:v', 'libx264', '-g', '10',
                '-c:a', 'aac', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod',
                name + '.m3u8'], cwd=self.root, check=True, timeout=15)

        def route(path, member):
            if path == '/member/master.m3u8':
                name, size = ('hd', '320x180') if member else ('sd', '160x90')
                manifest = ('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000,'
                            f'RESOLUTION={size},CODECS="avc1.64000c,mp4a.40.2"\n{name}.m3u8\n')
                return 200, manifest.encode(), {'Content-Type': 'application/vnd.apple.mpegurl'}
            if path == '/member/hd0.ts':
                member_started.set()
                if not release.wait(10):
                    return 503, b'', {}
            if path == '/member/hd1.ts' and sum(p == path for p, *_ in self.calls) == 1:
                return 404, b'', {}
            if path == '/member/sd0.ts':
                release.set()
            if path == '/member/hd2.ts':
                return 302, b'', dict(Location=self.url('/member/shared.ts', 'localhost'))
            name = 'hd2.ts' if path.endswith('/shared.ts') else Path(path).name
            mime = 'video/mp2t' if name.endswith('.ts') else 'application/vnd.apple.mpegurl'
            return 200, (self.root / name).read_bytes(), {'Content-Type': mime}

        self.route = route
        hd = self.parse('/member/master.m3u8')
        sd = self.parse('/member/master.m3u8', member=False)
        for item, label in ((hd, '180p'), (sd, '90p')):
            self.assertIn(label, item['formats'][0]['label'])
            self.assertEqual(item['formats'][0]['codec'], 'avc1.64000c')
        expected = {self.download(hd): 180}
        self.assertTrue(member_started.wait(5))
        expected[self.download(sd)] = 90
        for _ in range(2):
            event = self.finished()
            self.assertEqual(event['status'], 'delivered', event)
            path = Path(event['path'])
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), base64.b64decode(event['sha256']))
            probe = subprocess.check_output([tools / 'ffprobe', '-v', 'error', '-select_streams', 'v:0',
                                             '-show_entries', 'stream=height,codec_name', '-of', 'json', path],
                                            timeout=8)
            self.assertEqual(json.loads(probe)['streams'][0],
                             dict(height=expected.pop(event['taskId']), codec_name='h264'))
        self.assertFalse(expected)
        self.assertIn(('/member/shared.ts', False, False), self.calls)
        self.assertGreaterEqual(self.calls.count(('/member/hd1.ts', True, True)), 2)
        for path, valid, sent in self.calls:
            if path != '/member/master.m3u8':
                self.assertEqual((valid, sent), (path.startswith('/member/hd'),) * 2, path)
        self.shutdown()

    def test_echoed_grant_cannot_leave_its_origin_or_reach_the_window(self):
        def route(path, member):
            if path == '/member/page.html':
                content = b'<title>fixture-session</title><video src="/member/clip.mp4"></video>'
                return 200, content, {'Content-Type': 'text/html'}
            if path == '/member/redirect':
                return 302, b'', dict(Location=self.url('/other?x=fixture-session', 'localhost'))
            return 403, b'', {}
        self.route = route
        self.assertEqual(self.parse('/member/redirect'), 'access_denied')
        self.assertEqual(self.parse('/member/page.html'), 'access_denied')
        self.assertEqual(set(self.calls), {('/member/redirect', True, True), ('/member/page.html', True, True)})
        self.shutdown()

    def test_revoked_attachment_does_not_follow_or_return_late_bytes(self):
        from unittest.mock import patch
        from macos.engine.media_access import AccessStore
        from macos.engine.media_requests import Network, fetch_bytes

        store = AccessStore(loopback_only=True)

        def route(path, member):
            if path != '/member/more':
                store.revoke('loopback')
            if path == '/member/redirect':
                return 302, b'', dict(Location=self.url('/member/more'))
            return 200, b'caption', {}

        self.route = route
        with patch.object(Network, 'loopback_only', True):
            for path in ('/member/redirect', '/member/late'):
                url = self.url(path)
                revision = str(uuid4())
                store.install('loopback', revision, [cookie(domain='127.0.0.1', hostOnly=True, secure=False)])
                network = Network(access=store.lookup(url, revision))
                self.assertIsNone(fetch_bytes(url, network, 64))
            self.assertEqual(self.calls, [('/member/redirect', True, True), ('/member/late', True, True)])
            self.assertIsNone(fetch_bytes(self.url('/member/more'), Network(), 6))
            self.assertEqual(fetch_bytes(self.url('/member/more'), Network(), 7), b'caption')
        self.shutdown()

    def test_subtitle_failures_follow_the_current_hop_and_preserve_other_tracks(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from macos.engine.media_access import AccessStore
        from macos.engine.media_requests import Network, fetch_cover
        from macos.engine.media_subtitles import prepare

        store = AccessStore(loopback_only=True)
        store.install('loopback', REVISION, [cookie(domain='127.0.0.1', hostOnly=True, secure=False)])
        access = store.lookup(self.url('/member/track'), REVISION)
        self.enterContext(patch.object(Network, 'loopback_only', True))
        network = Network(access=access)
        srt = '1\n00:00:00,100 --> 00:00:00,900\nOK\n\n'

        def route(path, member):
            if path == '/member/redirect':
                return 302, b'', dict(Location=self.url('/public/401'))
            if path == '/member/late':
                store.revoke('loopback')
                return 200, srt.encode(), {}
            return int(path.split('/')[-1]), b'', {}

        self.route = route
        self.assertIsNone(fetch_cover(self.url('/member/401'), access))
        for path, expected in [('/member/401', 'access_expired'), ('/member/403', 'access_denied'),
                               ('/member/redirect', 'fetch_failed'), ('/member/late', 'access_expired')]:
            with self.subTest(path=path):
                info = dict(language='en', subtitles={'zh': [dict(data=srt)], 'en': [dict(url=self.url(path))]})
                task = SimpleNamespace(video=SimpleNamespace(info=info), network=network, _stop=None)
                first, second = prepare(task)
                self.assertEqual(first, (dict(language='zh', kind='manual'), srt.encode()))
                self.assertEqual(second, (dict(language='en', kind='manual', status='failed', code=expected), None))
        self.assertIn(('/public/401', False, False), self.calls)
        index = {'bili-cc': [dict(url=self.url('/member/401'), cid='1')]}
        task.video.info = dict(subtitles=index)
        self.assertEqual(prepare(task), [(dict(status='failed', code='access_expired'), None)])
        self.assertEqual(self.calls[-1], ('/member/late', True, True))
        self.shutdown()

    def test_cover_and_redirects(self):
        def route(path, member):
            if path == '/member/page.html':
                return 200, b'<video poster="/member/image" src="/member/movie.mp4"></video>', {'Content-Type': 'text/html'}
            if path == '/member/image':
                return 302, b'', dict(Location=self.url('/member/other', 'localhost'))
            if path == '/member/other':
                return 302, b'', dict(Location=self.url('/membership'))
            if path == '/membership':
                return 200, b'image', {'Content-Type': 'image/png'}
            return 302, b'', dict(Location=self.url('/member/page.html'))

        self.route = route
        item = self.parse('/short')
        self.send('cover', resultId=item['resultId'])
        self.assertEqual(base64.b64decode(self.receive()['data']), b'image')
        self.assertEqual(set(self.calls), {('/short', False, False), ('/member/page.html', True, True),
                                          ('/member/image', True, True), ('/member/other', False, False),
                                          ('/membership', False, False)})
        self.shutdown()


if __name__ == '__main__':
    # Isolated test launcher. No command-line, environment, or protocol switch
    # in production can install a fixture session.
    from macos.engine import media_core, media_engine
    core = media_core.MediaCore

    def fixture():
        instance = core()
        instance.access.install('loopback', REVISION, [cookie(domain='127.0.0.1', hostOnly=True, secure=False)])
        return instance

    media_core.MediaCore = fixture
    media_engine.main()
