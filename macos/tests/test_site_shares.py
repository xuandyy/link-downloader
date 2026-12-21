"""Run the two real upstream site extractors with synthetic, offline HTTP responses."""
import base64
from contextlib import closing
import copy
import hashlib
import json
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
from types import SimpleNamespace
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
        if host == 'media.invalid' or (host and host.endswith('.xhscdn.com')):
            return 200, {'Content-Type': 'video/mp4'}, high if (
                request.url == premium or '/stream/1/110/258/01e.mp4' in request.url) else data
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
            mode = problem()
            if isinstance(mode, dict) and mode.get('kind') == 'xhs_rotate':
                if not mode['reparsing']:
                    master = 'https://sns-video-bd.xhscdn.com/stream/1/110/258/01e.mp4?sign=s1&t=100'
                    backups = ['https://sns-video-al.xhscdn.com/stream/1/110/258/01e.mp4?sign=b1&t=100']
                else:
                    mode['reparse_calls'] += 1
                    if mode['variant'] == 'rotate':
                        master = 'https://sns-video-qc.xhscdn.com/stream/1/110/258/01e.mp4?sign=s2&t=200'
                        backups = ['https://sns-video-hw.xhscdn.com/stream/1/110/258/01e.mp4?sign=b2&t=200']
                    elif mode['variant'] == 'path':
                        master = 'https://sns-video-qc.xhscdn.com/stream/1/110/115/01e.mp4?sign=s2&t=200'
                        backups = []
                    else:
                        master = 'https://sns-video-qc.xhscdn.com.invalid/stream/1/110/258/01e.mp4?sign=s2&t=200'
                        backups = []
                streams = [dict(masterUrl=master, backupUrls=backups, width=640, height=360,
                                fps=60, avgBitrate=903000, size=len(high), qualityType='HD',
                                videoCodec='h265', audioCodec='aac')]
            else:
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
        xhs_rev = str(uuid4())
        core.access.install('xiaohongshu', xhs_rev, [dict(
            domain='xiaohongshu.com', path='/', hostOnly=False,
            secure=True, name='web_session', value='synthetic-identity')])
        for variant in ('rotate', 'path', 'host'):
            observed.clear()
            problem = dict(kind='xhs_rotate', variant=variant, reparsing=False, reparse_calls=0)
            (display, video, formats), = core.parse('https://xhslink.cn/a/fixture', access_revision=xhs_rev)
            problem['reparsing'] = True
            core.retain(display['resultId'], video, formats)
            output = home / f'xhs-{variant}'
            output.mkdir()
            events = queue.Queue()
            core.download(display['resultId'], next(iter(formats)), str(output), uuid4().hex, events.put)
            while (event := events.get(timeout=12))['status'] == 'progress':
                pass
            digest = hashlib.sha256(high).digest()
            results['xhs-' + variant] = dict(
                reparse_calls=problem['reparse_calls'],
                status=event['status'],
                code=event.get('code'),
                delivered=event['status'] == 'delivered'
                and event.get('sha256') == base64.b64encode(digest).decode()
                and Path(event['path']).read_bytes() == high,
                empty=not list(output.iterdir()),
                cdn_hosts=[host for host, _, _ in observed if host and host.endswith('.xhscdn.com')],
                cdn_cookies=[host for host, sent, _ in observed if sent and host and host.endswith('.xhscdn.com')],
            )
        problem = None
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

    def test_xiaohongshu_initial_refresh_allows_cdn_rotation_and_rejects_tampering(self):
        from macos.engine.media_download import _same_selection
        from macos.engine.media_selection import same_xiaohongshu_stream

        # End-to-end real XiaoHongShuNoteIE initial refresh with rotated CDN mirror/signature.
        rotated = self.results['xhs-rotate']
        self.assertEqual(rotated['reparse_calls'], 1)
        self.assertEqual(rotated['status'], 'delivered')
        self.assertTrue(rotated['delivered'])
        self.assertTrue(rotated['cdn_hosts'])
        self.assertTrue(set(rotated['cdn_hosts']) <= {'sns-video-qc.xhscdn.com', 'sns-video-hw.xhscdn.com'})
        self.assertEqual(rotated['cdn_cookies'], [])
        for bad in ('path', 'host'):
            with self.subTest(e2e=bad):
                failed = self.results['xhs-' + bad]
                self.assertEqual(failed['reparse_calls'], 1)
                self.assertEqual(failed['status'], 'failed')
                self.assertEqual(failed['code'], 'selection_changed')
                self.assertTrue(failed['empty'])

        # Unit invariants for same_xiaohongshu_stream and _same_selection.
        path = '/stream/1/110/258/01e7f8a9b0c1d2e3.mp4'
        old_url = f'https://sns-video-bd.xhscdn.com{path}?sign=first&t=100'
        new_url = f'https://sns-video-qc.xhscdn.com{path}?sign=second&t=200'
        backup_hw = f'https://sns-video-hw.xhscdn.com{path}?sign=hw&t=200'
        backup_bak = f'https://sns-bak-v1.xhscdn.com{path}?sign=bak&t=200'
        signed_prefix = f'https://sns-video-al.xhscdn.com/1700000000/{"a" * 32}{path}'

        def make_work(webpage, url, candidates=None, **overrides):
            fmt = dict(format_id='h265-HD', url=url, protocol='https', ext='mp4',
                       vcodec='h265', acodec='aac', width=1920, height=1080, fps=60, tbr=903, filesize=13300000)
            if candidates is not None:
                fmt['url_candidates'] = list(candidates)
            fmt.update(overrides)
            return dict(extractor_key='XiaoHongShuNote', webpage_url=webpage, id=NOTE,
                        title='Sample', uploader_id='u1', duration=42, formats=[fmt])

        option = SimpleNamespace(streams=[('h265-HD', 'video')])
        old = make_work(PUBLIC + '?xsec_token=tok1', old_url, [old_url, backup_bak])
        new = make_work(f'https://www.xiaohongshu.com/discovery/item/{NOTE}?xsec_token=tok2&xhsshare=CopyLink',
                        new_url, [new_url, backup_hw, 'https://evil.example' + path,
                                  f'http://sns-video-al.xhscdn.com{path}'])
        # Never allowed on non-initial retries or checkpoint resumes.
        self.assertFalse(_same_selection(old, copy.deepcopy(new), option))
        self.assertFalse(same_xiaohongshu_stream(old['formats'][0], new['formats'][0], pin_common=False))
        # Allowed on initial authorized refresh, and strips untrusted / HTTP-downgraded backups.
        self.assertTrue(_same_selection(old, new, option, initial_site='xiaohongshu'))
        self.assertEqual(new['formats'][0]['url'], new_url)
        self.assertEqual(new['formats'][0]['url_candidates'], [new_url, backup_hw])
        # Path-prefix signed mirror and xhscdn.net / http->http mirror on same /stream/... path are allowed.
        prefixed = make_work(PUBLIC + '?xsec_token=tok3', signed_prefix)
        self.assertTrue(_same_selection(old, prefixed, option, initial_site='xiaohongshu'))
        net_mirror = make_work(PUBLIC + '?xsec_token=tok3', f'https://sns-video-qc.xhscdn.net{path}?sign=s3&t=300')
        self.assertTrue(_same_selection(old, net_mirror, option, initial_site='xiaohongshu'))
        http_old = make_work(PUBLIC + '?xsec_token=tok1', f'http://sns-video-hw.xhscdn.com{path}', protocol='http')
        http_new = make_work(PUBLIC + '?xsec_token=tok2', f'http://sns-video-bd.xhscdn.com{path}', protocol='http')
        self.assertTrue(_same_selection(http_old, http_new, option, initial_site='xiaohongshu'))
        # Reject tampered path, host, scheme downgrade, fragment, credentials, port, note ID, metadata.
        for label, mutated in (
            ('diff_path', make_work(PUBLIC + '?xsec_token=tok2', f'https://sns-video-qc.xhscdn.com/stream/1/110/115/01e7f8a9b0c1d2e3.mp4')),
            ('bad_host', make_work(PUBLIC + '?xsec_token=tok2', f'https://sns-video-qc.xhscdn.com.invalid{path}')),
            ('bad_net_host', make_work(PUBLIC + '?xsec_token=tok2', f'https://sns-video-qc.xhscdn.net.invalid{path}')),
            ('http_downgrade', make_work(PUBLIC + '?xsec_token=tok2', f'http://sns-video-qc.xhscdn.com{path}', protocol='http')),
            ('fragment', make_work(PUBLIC + '?xsec_token=tok2', new_url + '#frag')),
            ('creds', make_work(PUBLIC + '?xsec_token=tok2', f'https://user:pass@sns-video-qc.xhscdn.com{path}')),
            ('port', make_work(PUBLIC + '?xsec_token=tok2', f'https://sns-video-qc.xhscdn.com:8443{path}')),
            ('traversal', make_work(PUBLIC + '?xsec_token=tok2', f'https://sns-video-qc.xhscdn.com/stream/../other.mp4')),
            ('diff_note_page', make_work('https://www.xiaohongshu.com/explore/' + 'b' * 24, new_url)),
            ('bad_page_host', make_work('https://www.xiaohongshu.com.invalid/explore/' + NOTE, new_url)),
            ('meta_downgrade', make_work(PUBLIC + '?xsec_token=tok2', new_url, height=720)),
        ):
            with self.subTest(reject=label):
                self.assertFalse(_same_selection(old, mutated, option, initial_site='xiaohongshu'))

    def test_douyin_and_x_initial_refresh_rotation_and_tampering(self):
        from macos.engine.media_download import _same_selection

        # Douyin: /aweme/v1/play/ rotation and douyinvod.com /video/tos/... rotation.
        dy_option = SimpleNamespace(streams=[('1080p', 'video')])
        dy_page = 'https://www.douyin.com/video/' + CLIP
        dy_play_old = 'https://aweme.snssdk.com/aweme/v1/play/?video_id=v0300fg10000abc&ratio=1080p&line=0&sign=111'
        dy_play_new = 'https://www.douyin.com/aweme/v1/play/?video_id=v0300fg10000abc&ratio=1080p&line=1&sign=222'

        def make_dy(webpage, url, **overrides):
            fmt = dict(format_id='1080p', url=url, protocol='https', ext='mp4',
                       vcodec='h264', acodec='aac', width=1080, height=1920, filesize=9000000)
            fmt.update(overrides)
            return dict(extractor_key='DouyinShare', webpage_url=webpage, id=CLIP,
                        title='Clip', uploader_id='author1', duration=15, formats=[fmt])

        dy_old = make_dy(dy_page + '?from=share1', dy_play_old)
        dy_new = make_dy(dy_page + '?from=share2', dy_play_new)
        self.assertFalse(_same_selection(dy_old, copy.deepcopy(dy_new), dy_option))
        self.assertTrue(_same_selection(dy_old, dy_new, dy_option, initial_site='douyin'))
        for label, bad_url in (
            ('diff_video_id', dy_play_new.replace('v0300fg10000abc', 'v0300fg10000xyz')),
            ('diff_ratio', dy_play_new.replace('ratio=1080p', 'ratio=720p')),
            ('diff_file_id', dy_play_new + '&file_id=other'),
            ('bad_host', dy_play_new.replace('www.douyin.com', 'www.douyin.com.invalid')),
            ('http_downgrade', dy_play_new.replace('https://', 'http://')),
        ):
            with self.subTest(douyin_play=label):
                proto = 'http' if label == 'http_downgrade' else 'https'
                self.assertFalse(_same_selection(dy_old, make_dy(dy_page, bad_url, protocol=proto),
                                                 dy_option, initial_site='douyin'))

        tos_old = f'https://v26-web.douyinvod.com/{"a" * 32}/6789abcd/video/tos/cn/bucket/obj123/?x-expires=100&x-signature=aaa'
        tos_new = f'https://v3-web.douyinvod.com/{"b" * 32}/6789abce/video/tos/cn/bucket/obj123/?x-expires=200&x-signature=bbb'
        self.assertTrue(_same_selection(make_dy(dy_page, tos_old), make_dy(dy_page, tos_new),
                                        dy_option, initial_site='douyin'))
        self.assertFalse(_same_selection(make_dy(dy_page, tos_old),
                                         make_dy(dy_page, tos_new.replace('obj123', 'obj999')),
                                         dy_option, initial_site='douyin'))
        self.assertFalse(_same_selection(make_dy(dy_page, tos_old),
                                         make_dy(dy_page, tos_new.replace('douyinvod.com', 'douyinvod.com.invalid')),
                                         dy_option, initial_site='douyin'))

        # X / Twitter: video.twimg.com query rotation on exact path.
        x_option = SimpleNamespace(streams=[('http-2176', 'video')])
        x_page = 'https://x.com/user/status/1800000000000000000'
        x_path = '/ext_tw_video/1800000000000000000/pu/vid/avc1/1280x720/clipToken.mp4'

        def make_x(url, **overrides):
            fmt = dict(format_id='http-2176', url=url, protocol='https', ext='mp4',
                       vcodec='avc1', acodec='mp4a', width=1280, height=720, tbr=2176)
            fmt.update(overrides)
            return dict(extractor_key='Twitter', webpage_url=x_page, id='1800000000000000000',
                        title='Tweet', uploader_id='user', duration=10, formats=[fmt])

        x_old = make_x(f'https://video.twimg.com{x_path}?tag=12')
        x_new = make_x(f'https://video.twimg.com{x_path}?tag=14&container=cmaf')
        self.assertFalse(_same_selection(x_old, copy.deepcopy(x_new), x_option))
        self.assertTrue(_same_selection(x_old, x_new, x_option, initial_site='x'))
        for label, bad_url in (
            ('diff_path', f'https://video.twimg.com{x_path.replace("1280x720", "640x360")}?tag=14'),
            ('bad_host', f'https://video.twimg.com.invalid{x_path}?tag=14'),
            ('http', f'http://video.twimg.com{x_path}?tag=14'),
        ):
            with self.subTest(x_reject=label):
                proto = 'http' if label == 'http' else 'https'
                self.assertFalse(_same_selection(x_old, make_x(bad_url, protocol=proto),
                                                 x_option, initial_site='x'))


if __name__ == '__main__':
    print(json.dumps(controlled(Path.cwd(), Path('clip.mp4').read_bytes(), Path('high.mp4').read_bytes())))
