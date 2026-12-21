"""Synthetic Bilibili lists. Only the HTTP responses replace the site."""
import json
import os
import subprocess
from urllib.parse import parse_qs, urlsplit

from macos.tests import offline_http
from macos.tests.media_samples import FFMPEG


def install(work, *, personal=False):
    samples = work / 'samples'
    high = work / 'high.mp4'
    if not high.exists():
        subprocess.run([
            FFMPEG, '-nostdin', '-v', 'error', '-i', samples / 'clip.mp4',
            '-vf', 'scale=640:360', '-c:v', 'libx264', '-c:a', 'copy', high,
        ], check=True, timeout=15)

    def payload(data):
        return 200, {'Content-Type': 'application/json'}, json.dumps(dict(code=0, data=data)).encode()

    def trace(value):
        with (work / 'bili.trace').open('a') as output:
            print(value, file=output)

    def respond(request):
        url = urlsplit(request.url)
        query = parse_qs(url.query)
        site = url.hostname in ('api.bilibili.com', 'www.bilibili.com')
        expected = 'SESSDATA=synthetic-first' if personal and site else None
        if request.headers.get('Cookie') != expected:
            os._exit(78)
        if url.hostname == 'b23.tv':
            trace('short')
            # Block only the anonymous redirect until the test swaps identities.
            with (work / 'redirect').open('rb') as gate:
                gate.read(1)
            return 302, {'Location': 'https://www.bilibili.com/list/watchlater'}, b''
        if personal and site:
            trace('authorized')
            if url.path == '/x/v3/fav/folder/created/list-all' and query.get('up_mid') == ['42']:
                if (work / 'restrict-folders').exists():
                    return 200, {'Content-Type': 'application/json'}, b'{"code":-352,"message":"private detail"}'
                return payload(dict(list=[dict(id=123, title='私人示例', attr=1), dict(id=91, title='公开示例')]))
            if url.path == '/x/v3/fav/folder/collected/list':
                rows = [dict(type=21, mid=42, id=7, title='专题'), dict(type=11, id=300, title='他人收藏')]
                return payload(dict(list=rows, has_more=False))
            if url.path == '/x/v2/history/toview':
                return payload(dict(list=[], count=0))
        if url.hostname == 'api.bilibili.com' and url.path == '/x/v3/fav/resource/list':
            if query.get('media_id') == ['91']:
                if personal:
                    trace('favorites')
                    return 412, {}, b'<html>private detail</html>'
                rows = [dict(type=2, bvid='BV1' + n * 9, title='同名' if n != '7' else '多分集') for n in '567']
                return payload(dict(info=dict(title='批次', media_count=3), medias=rows, has_more=False))
            if query.get('media_id') == ['300']:
                # The second page repeats a work from page one.
                ids = list(range(1, 301))
                ids.insert(20, 1)
                start = (int(query['pn'][0]) - 1) * 20
                rows = [dict(type=2, bvid=f'BV1{i:09d}', duration=2,
                             title=('精选' if i % 30 == 0 and i <= 240 else '视频') + str(i))
                        for i in ids[start:start + 20]]
                info = dict(id=300, title='分页收藏夹', media_count=len(ids))
                trace('favorites')
                return payload(dict(info=info, medias=rows, has_more=start + 20 < len(ids)))
            if query.get('media_id') != ['123'] or query.get('pn') != ['1']:
                return 404, {}, b''
            trace('favorites')
            rows = [
                dict(type=2, bvid='BV1111111111', title='未选作品', duration=2),
                dict(type=12, bvid='BV1222222222', title='音频'),
                dict(type=2, bvid='BV1333333333', title='失效作品', attr=1),
                dict(type=2, bvid='BV1444444444', title='选中作品', duration=2),
            ]
            info = dict(id=123, title='示例收藏夹', media_count=len(rows))
            return payload(dict(info=info, medias=rows, has_more=False))

        webpage = url.hostname == 'www.bilibili.com' and url.path.startswith('/video/')
        bvid = url.path.strip('/').split('/')[-1] if webpage else query.get('bvid', [''])[0]
        pages = [dict(cid=101, page=1, part='示例')]
        if bvid == 'BV1777777777':
            pages.append(dict(cid=102, page=2, part='第二集'))
        if webpage:
            trace(bvid)
            if (work / ('reject-' + bvid)).exists():
                return 404, {}, b''
            title = '同名' if bvid in ('BV1555555555', 'BV1666666666') else '视频 ' + bvid
            state = dict(videoData=dict(bvid=bvid, title=title, pages=pages, cid=101))
            body = f'<html><script>window.__INITIAL_STATE__={json.dumps(state)}</script></html>'
            return 200, {'Content-Type': 'text/html'}, body.encode()
        if url.hostname == 'api.bilibili.com':
            if url.path == '/x/web-interface/nav':
                return payload(dict(isLogin=personal, mid=42, wbi_img=dict(img_url='a' * 32, sub_url='b' * 32)))
            if url.path == '/x/space/wbi/arc/search' and query.get('mid') == ['42']:
                trace('posts')
                posts = [dict(bvid='BV1111111111', title='投稿'), dict(bvid='BV1222222222', title='共有')]
                return payload(dict(list=dict(vlist=posts), page=dict(count=2)))
            if url.path == '/x/polymer/web-space/seasons_series_list':
                meta = dict(season_id=7, name='专题')
                return payload(dict(items_lists=dict(seasons_list=[dict(meta=meta)])))
            if url.path == '/x/v3/fav/folder/created/list-all':
                return payload(dict(list=[]))
            if url.path == '/x/polymer/web-space/seasons_archives_list' and query.get('season_id') == ['7']:
                trace('season')
                rows = [dict(bvid='BV1444444444', title='合集独有'), dict(bvid='BV1222222222', title='共有')]
                return payload(dict(archives=rows, page=dict(total=2)))
            if url.path == '/x/player/pagelist':
                return payload(pages)
            if url.path == '/x/player/wbi/playurl':
                trace('quality ' + query['bvid'][0])
                video = [dict(id=16, baseUrl='https://video.invalid/clip.mp4', mimeType='video/mp4',
                              width=320, height=180, codecs='avc1.64000c'),
                         dict(id=32, baseUrl='https://video.invalid/high.mp4', mimeType='video/mp4',
                              width=640, height=360, codecs='avc1.64001e')]
                if bvid == 'BV1666666666':
                    video.pop()
                return payload(dict(dash=dict(video=video), timelength=2000))
            if url.path == '/x/player/wbi/v2':
                tracks = [dict(lan='zh', subtitle_url='/cc')] if bvid == 'BV1555555555' else []
                return payload(dict(cid=101, subtitle=dict(subtitles=tracks)))
            if url.path == '/cc':
                body = json.dumps({'body': [{'from': .1, 'to': 1.5, 'content': '第一项'}]})
                return 200, {'Content-Type': 'application/json'}, body.encode()
        if url.hostname == 'video.invalid' and url.path in ('/clip.mp4', '/high.mp4'):
            path = high if url.path == '/high.mp4' else samples / 'clip.mp4'
            return 200, {'Content-Type': 'video/mp4'}, path.read_bytes()
        trace('unexpected ' + url.path)
        return 404, {}, b''

    offline_http.install(respond)
