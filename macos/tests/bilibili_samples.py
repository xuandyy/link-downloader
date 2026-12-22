"""Offline Bilibili anthology served below Requests' normal redirect handling."""
import json
import os
import subprocess
from urllib.parse import parse_qs, urlsplit

from macos.tests import offline_http
from macos.tests.media_samples import FFMPEG


def install(work, *, second_status=None, lower_on_retry=False):
    # A distinct A/V reference for the authorized selection. Checking the
    # published bytes also catches an accidental swap with the adjacent parts.
    high = work / 'high.mp4'
    subprocess.run([
        FFMPEG, '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=10:duration=2',
        '-f', 'lavfi', '-i', 'sine=frequency=660:duration=2',
        '-c:v', 'libx264', '-profile:v', 'high', '-level:v', '3.0', '-c:a', 'aac', '-movflags', '+faststart', high,
    ], check=True, timeout=15)
    pages = [dict(cid=100 + n, page=n, part=f'Episode {n}') for n in range(1, 6)]
    bvid = 'BV' + '1' * 10

    def payload(data):
        return 200, {'Content-Type': 'application/json'}, json.dumps(dict(code=0, data=data)).encode()

    # The authorized stream receives a fresh, synthetic expiry/signature
    # pair on each extraction. Only the newest pair works at the CDN.
    refresh = 0
    high_path = '/upgcxcode/02/01/102/102-1-32.m4s'

    def signature_version():
        # Only the official tier changes on the rejected request's retry.
        return 2 if lower_on_retry and refresh == 3 else refresh

    def respond(request):
        nonlocal refresh
        url = urlsplit(request.url)
        query = parse_qs(url.query)
        header = request.headers.get('Cookie')
        member = header == 'SESSDATA=synthetic-session'
        if header and (not member or url.hostname not in ('www.bilibili.com', 'api.bilibili.com')):
            os._exit(78)  # Never send an identity to either external CDN.
        if url.hostname == 'www.bilibili.com' and url.path == '/video/' + bvid:
            episode = int(query['p'][0])
            if episode == 4:
                return 403, {}, b''
            if episode == 5:
                return 401, {}, b''
            state = dict(videoData=dict(bvid=bvid, title='Sample', pages=pages, cid=101))
            body = f'<html><script>window.__INITIAL_STATE__={json.dumps(state)}</script></html>'
            return 200, {'Content-Type': 'text/html'}, body.encode()
        if url.hostname == 'api.bilibili.com':
            if url.path == '/x/web-interface/nav':
                return payload(dict(wbi_img=dict(img_url='a' * 32, sub_url='b' * 32)))
            if url.path == '/x/player/pagelist':
                return payload(pages)
            if url.path == '/x/player/wbi/playurl':
                cid = int(query['cid'][0])
                if not member and query.get('try_look') != ['1']:
                    return 403, {}, b''
                low = 'clip' if cid != 103 else 'other'
                video = [dict(id=16, baseUrl=f'https://video.invalid/{low}.mp4', mimeType='video/mp4',
                              width=320, height=180, codecs='avc1.64000c')]
                if cid == 102 and member and 'try_look' not in query:
                    refresh += 1
                    version = signature_version()
                    url = ('https://upos-sz-mirrorali.bilivideo.com' + high_path +
                           f'?deadline={2000000000 + version}&platform=pc&mid=873410265&upsig={version:032x}')
                    tier = 64 if lower_on_retry and refresh < 3 else 32
                    video.append(dict(id=tier, baseUrl=url,
                                      mimeType='video/mp4', width=640, height=360, codecs='avc1.64001e'))
                return payload(dict(dash=dict(video=video), timelength=3000 if cid == 103 else 2000))
            if url.path == '/x/player/wbi/v2' and member and query.get('bvid') == [bvid]:
                cid = int(query['cid'][0])
                tracks = [] if cid == 101 else [dict(lan='zh', subtitle_url=f'/cc/{cid}')]
                return payload(dict(cid=cid, login_mid=873410265, subtitle=dict(subtitles=tracks)))
            if url.path.startswith('/cc/') and member:
                return 302, dict(Location='https://captions.invalid' + url.path), b''
        if url.hostname == 'captions.invalid':
            if url.path == '/cc/102':
                body = json.dumps({'body': [{'from': .25, 'to': 1.75, 'content': '第二集'}]})
                return 200, {'Content-Type': 'application/json'}, body.encode()
            return 503, {}, b''
        if url.hostname.endswith('.bilivideo.com') and url.path == high_path:
            if second_status and refresh == 2:
                return second_status, {}, b''
            version = signature_version()
            if refresh < 2 or query != dict(deadline=[str(2000000000 + version)], platform=['pc'], mid=['873410265'],
                                           upsig=[f'{version:032x}']):
                return 403, {}, b''
            return 200, {'Content-Type': 'video/mp4'}, high.read_bytes()
        if url.hostname == 'video.invalid' and url.path in ('/clip.mp4', '/other.mp4'):
            path = work / 'samples' / url.path[1:]
            return 200, {'Content-Type': 'video/mp4'}, path.read_bytes()
        return 404, {}, b''

    offline_http.install(respond)
    return lambda: refresh
