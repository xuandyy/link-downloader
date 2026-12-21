"""Run the two real upstream site extractors with synthetic, offline HTTP responses."""
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
NOTE = 'a' * 24
CLIP = '1' * 19
PUBLIC = 'https://www.xiaohongshu.com/explore/' + NOTE


def install_sites(data, high, observe, problem=lambda: None):
    from macos.tests import offline_http
    share = 'https://www.iesdouyin.com/share/video/' + CLIP + '/'
    movie = 'https://media.invalid/clip.mp4'
    premium = 'https://media.invalid/high.mp4'

    def respond(request):
        host = urlsplit(request.url).hostname
        expected = {'www.xiaohongshu.com': 'web_session', 'v.douyin.com': 'sessionid'}.get(host)
        header = request.headers.get('Cookie')
        observe(host, header, expected)
        if host in ('xhslink.cn', 'xhslink.com'):
            if problem() == 'foreign':
                return 302, {'Location': 'https://www.xiaohongshu.com.invalid/404'}, b''
            return 302, {'Location': PUBLIC + '?xsec_token=synthetic-query'}, b''
        if host == 'v.douyin.com':
            return 302, {'Location': share}, b''
        if host == 'media.invalid':
            return 200, {'Content-Type': 'video/mp4'}, high if request.url == premium else data
        if host == 'www.xiaohongshu.com':
            if problem() == 'require_query' and urlsplit(request.url).query != 'xsec_token=synthetic-query':
                return 403, {}, b''
            if problem() in ('404', 'login_page', 'denied'):
                if urlsplit(request.url).path.startswith('/explore/'):
                    page = '/login' if problem() == 'login_page' else '/404'
                    return 302, {'Location': page + '?reason=synthetic-query'}, b''
                return 403 if problem() == 'denied' else 200, {}, b'<html></html>'
            if problem() == 'http404':
                return 404, {}, b''
            if problem() == 'login':
                return 200, {}, b'<html><meta property="og:title" content="Login"></html>'
            if problem() == 'missing':
                return 200, {}, b'<html></html>'
            stream = dict(masterUrl=movie, width=320, height=180, videoCodec='h264', audioCodec='aac')
            streams = [stream]
            if header:
                streams.append(dict(masterUrl=premium, width=640, height=360, videoCodec='h264', audioCodec='aac'))
            note = dict(type='video', title='Sample', video=dict(media=dict(stream=dict(h264=streams))))
            state = dict(note=dict(noteDetailMap={NOTE: dict(note=note)}))
            assignment = 'window.__INITIAL_STATE__='
        elif host == 'www.iesdouyin.com':
            item = dict(aweme_id=CLIP, desc='Sample',
                        video=dict(width=320, height=180, play_addr=dict(url_list=[movie])))
            state = dict(loaderData=dict(video=dict(videoInfoRes=dict(item_list=[item]))))
            assignment = 'window._ROUTER_DATA='
        else:
            return 404, {}, b''
        body = f'<html><script>{assignment}{json.dumps(state)}</script></html>'
        return 200, {'Content-Type': 'text/html'}, body.encode()

    offline_http.install(respond)


def install_window(work):
    original = work / 'samples' / 'clip.mp4'
    high = work / 'high.mp4'
    if not high.exists():
        subprocess.run([
            ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error', '-i', original,
            '-vf', 'scale=640:360', '-c:v', 'libx264', '-c:a', 'copy', high,
        ], check=True, timeout=15)

    def observe(host, header, expected):
        # Record only route and fixture class, never the header or query.
        identity = 'anonymous' if header is None else 'unexpected'
        if expected:
            site = 'douyin' if expected == 'sessionid' else 'xiaohongshu'
            for method in ('import', 'browser'):
                if header == f'{expected}=synthetic-{method}-{site}':
                    identity = method
        with (work / 'share.trace').open('a') as trace:
            print(host, identity, file=trace)

    install_sites(original.read_bytes(), high.read_bytes(), observe)


def controlled(home, data, high):
    sys.path.insert(0, str(ROOT))
    from macos.engine.media_core import MediaCore, MediaError
    from macos.engine.media_engine import resolve
    from macos.engine.media_process import ToolGroup
    observed = []
    problem = None

    def observe(host, header, expected):
        observed.append((host, bool(header), bool(expected and header == expected + '=synthetic-identity')))

    install_sites(data, high, observe, lambda: problem)
    with closing(ToolGroup()), closing(MediaCore()) as core:
        results = {}
        for site, direct, short, name, domain in (
            ('douyin', 'https://www.douyin.com/video/' + CLIP, 'https://v.douyin.com/fixture/',
             'sessionid', 'douyin.com'),
            ('xiaohongshu', PUBLIC, 'https://xhslink.cn/a/fixture', 'web_session', 'xiaohongshu.com')
        ):
            revision = str(uuid4())
            core.access.install(site, revision, [dict(domain=domain, path='/', hostOnly=False,
                                                       secure=True, name=name, value='synthetic-identity')])
            for source, member in ((direct, False), (short, False), (short, True)):
                observed.clear()
                url = resolve(f'分享短片，打开 {source} 查看作品。')
                key = site + ('-direct' if source == direct else '-short') + ('-member' if member else '')
                item, = core.parse(url, access_revision=revision if member else None)
                display, video, formats = item
                core.retain(display['resultId'], video, formats)
                payload = json.dumps(display)
                output = home / key
                output.mkdir()
                events = queue.Queue()
                core.download(display['resultId'], next(iter(formats)), str(output), uuid4().hex, events.put)
                while (event := events.get(timeout=12))['status'] == 'progress':
                    pass
                expected = high if site == 'xiaohongshu' and member else data
                digest = hashlib.sha256(expected).digest()
                results[key] = dict(
                    extracted=url == source, title=display['title'], platform=display['platform'],
                    label=display['formats'][0]['label'], status=event['status'],
                    delivered=event.get('sha256') == base64.b64encode(digest).decode() and
                    Path(event['path']).read_bytes() == expected,
                    private=all(s not in payload for s in ('synthetic-query', 'synthetic-identity')),
                    requests=observed.copy())
        for suffix in ('com', 'cn'):
            source = resolve(f'分享视频 https://xhslink.{suffix}/o/fixture 查看')
            for problem in ('404', 'login_page', 'http404', 'denied', 'foreign', 'require_query', None):
                try:
                    (display, _, _), = core.parse(source)
                    results[suffix + (problem or '')] = display['title']
                except MediaError as exc:
                    results[suffix + (problem or '')] = exc.code
        for problem in ('login', 'missing'):
            try:
                list(core.parse(PUBLIC))
                results[problem] = 'unexpected_success'
            except MediaError as exc:
                results[problem] = exc.code
        try:
            list(core.parse(PUBLIC + '?xsec_token=synthetic-query'))
        except MediaError as exc:
            results['missing_with_query'] = exc.code
        return results


class SiteShareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            for name, size in (('clip', '320x180'), ('high', '640x360')):
                subprocess.run([
                    ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error',
                    '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate=10:duration=2',
                    '-f', 'lavfi', '-i', 'sine=duration=2', '-c:v', 'libx264', '-c:a', 'aac', name + '.mp4',
                ], cwd=home, check=True, timeout=15)
            run = subprocess.run(
                [sys.executable, '-I', '-B', __file__], capture_output=True, cwd=home,
                env=dict(HOME=temp, APPDATA=temp, TMPDIR=temp, NO_PROXY='*'), timeout=35)
            if run.returncode or run.stderr or b'synthetic-identity' in run.stdout:
                raise AssertionError(f'Isolated share probe failed ({run.returncode})')
            cls.results = json.loads(run.stdout)

    def test_anonymous_and_scoped_share_links(self):
        for site, platform, short, landing in (
                ('douyin', '抖音', 'v.douyin.com', 'www.iesdouyin.com'),
                ('xiaohongshu', '小红书', 'xhslink.cn', 'www.xiaohongshu.com')):
            for suffix in ('-direct', '-short', '-short-member'):
                with self.subTest(site=site, route=suffix):
                    result = self.results[site + suffix]
                    self.assertTrue(result['extracted'] and result['private'])
                    self.assertEqual(result['title'], 'Sample')
                    self.assertEqual(result['platform'], platform)
                    higher = site == 'xiaohongshu' and suffix.endswith('-member')
                    self.assertIn('360p' if higher else '180p', result['label'])
                    self.assertEqual(result['status'], 'delivered')
                    self.assertTrue(result['delivered'])
                    hosts = {landing, 'media.invalid'}
                    if suffix.startswith('-short'):
                        hosts.add(short)
                    self.assertEqual({h for h, *_ in result['requests']}, hosts)
                    for host, sent, matched in result['requests']:
                        wanted = suffix.endswith('-member') and host in ('v.douyin.com', 'www.xiaohongshu.com')
                        self.assertEqual((sent, matched), (wanted, wanted))

    def test_missing_note_does_not_imply_expired_login(self):
        self.assertEqual(self.results['missing'], 'share_required')
        self.assertEqual(self.results['missing_with_query'], 'parse_failed')
        self.assertEqual(self.results['login'], 'site_restricted')

    def test_short_link_landing_page_advice(self):
        for suffix in ('com', 'cn'):
            for case, expected in (('404', 'share_required'), ('http404', 'share_required'),
                                   ('login_page', 'site_restricted'), ('denied', 'site_restricted'),
                                   ('foreign', 'parse_failed'), ('require_query', 'Sample'), ('', 'Sample')):
                with self.subTest(domain=suffix, case=case):
                    self.assertEqual(self.results[suffix + case], expected)


if __name__ == '__main__':
    print(json.dumps(controlled(Path.cwd(), Path('clip.mp4').read_bytes(), Path('high.mp4').read_bytes())))
