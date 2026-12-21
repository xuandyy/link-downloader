"""Bilibili lists. Import upstream only after MediaCore has isolated the home."""
from contextlib import contextmanager
import json
import re
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from macos.engine.media_core import MediaError
from macos.engine.media_requests import Network, public_http, parse_content_length


_WEB = ('bilibili.com', 'www.bilibili.com', 'm.bilibili.com')
_ID = r'[1-9][0-9]{0,18}'


def _host(url):
    if public_http(url) and '\\' not in url:
        parts = urlsplit(url)
        if parts.port in (None, 443 if parts.scheme == 'https' else 80):
            return parts.hostname


def classify(url):
    """Pass only the supported route and its own keys to upstream's unanchored matcher."""
    host = _host(url)
    if host not in (*_WEB, 'space.bilibili.com'):
        return None
    parts = urlsplit(url)
    path = parts.path.lower().removesuffix('/')
    query = parse_qs(parts.query, keep_blank_values=True)
    params = {}
    if host in _WEB:
        if not re.fullmatch(rf'/(?:list/)?watchlater|/(?:list|medialist/(?:detail|play))/ml{_ID}', path):
            return None
    elif re.fullmatch(rf'/{_ID}/favlist', path):
        params = {k: query[k] for k in ('fid', 'ftype', 'ctype') if k in query}
        if not re.fullmatch(_ID, params.get('fid', [''])[0]):
            return None
    elif re.fullmatch(rf'/{_ID}/lists/{_ID}', path):
        if 'type' in query:
            params = {'type': query['type']}
            if params['type'][0] not in ('season', 'series'):
                return None
    elif re.fullmatch(rf'/{_ID}/channel/(?:collection|series)detail', path):
        params = {'sid': query.get('sid', [''])}
        if not re.fullmatch(_ID, params['sid'][0]):
            return None
    elif not re.fullmatch(rf'/{_ID}(?:/(?:upload/)?video)?', path):
        return None
    if any(len(values) != 1 for values in params.values()):
        return None
    from app import bili_lists
    return bili_lists.match(f'https://{host}{path}?' + urlencode(params, doseq=True))


def is_short(url):
    from app import bili_lists
    return bool(_host(url)) and bili_lists.is_short(url)


def _check(stop):
    if stop.is_set():
        raise MediaError('cancelled')


@contextmanager
def _request(network, url, stop):
    """One checked hop. Never preload a redirect body or carry its cookies."""
    import requests

    class Session(requests.Session):
        def resolve_redirects(self, *args, **kwargs):
            return iter(())

    _check(stop)
    with Session() as session:
        session.trust_env = False
        request = session.prepare_request(requests.Request('GET', url, headers={'Accept-Encoding': 'identity'}))
        if _host(request.url) != _host(url) or 'Authorization' in request.headers:
            raise MediaError('unsupported_url')
        try:
            proxies = network.proxies(request.url)
        except Exception:
            raise MediaError('proxy_unsupported') from None
        authorized = network.authorize(request)
        try:
            _check(stop)
            with session.send(request, proxies=proxies, timeout=5, stream=True, allow_redirects=False) as reply:
                _check(stop)
                if reply.status_code == 407:
                    raise MediaError('proxy_unsupported')
                if reply.status_code == 401:
                    raise MediaError('access_expired' if authorized else 'access_denied')
                if reply.status_code == 403:
                    raise MediaError('access_denied')
                if reply.status_code == 429:
                    raise MediaError('site_restricted')
                if reply.status_code == 404:
                    raise MediaError('list_missing')
                if reply.status_code >= 500:
                    raise MediaError('proxy_failed' if proxies else 'network_failed')
                yield reply
        except requests.RequestException:
            raise MediaError('proxy_failed' if proxies else 'network_failed') from None
        finally:
            request.headers.pop('Cookie', None)


def resolve_short(url, stop):
    if not is_short(url):
        return url
    network = Network()
    url = urlsplit(url)._replace(scheme='https', netloc=_host(url)).geturl()
    for _ in range(5):
        with _request(network, url, stop) as reply:
            if reply.status_code == 412:
                raise MediaError('site_restricted')
            if not reply.is_redirect:
                raise MediaError('unsupported_url')
            try:
                url = urljoin(reply.url, reply.headers['Location'])
            except ValueError:
                raise MediaError('unsupported_url') from None
        if not _host(url) or urlsplit(url).scheme != 'https' or len(url) > 16384:
            raise MediaError('unsupported_url')
        if is_short(url):
            continue
        if classify(url):
            return url
        if _host(url) in _WEB and re.fullmatch(
                r'/(?:video/(?:BV[0-9A-Za-z]{10}|av[0-9]+)|bangumi/play/(?:ep|ss)[0-9]+)/?', urlsplit(url).path):
            return url
        raise MediaError('unsupported_url')
    raise MediaError('unsupported_url')


def _body(reply, network, stop):
    from urllib3.exceptions import HTTPError
    limit = 2 * 1024 * 1024
    deadline = time.monotonic() + 10
    body = bytearray()
    try:
        if (reply.headers.get('Content-Encoding', 'identity') != 'identity'
                or parse_content_length(reply.headers.get('Content-Length', '0')) > limit):
            raise ValueError
        while len(body) <= limit:
            _check(stop)
            if time.monotonic() >= deadline:
                raise MediaError('network_failed')
            data = reply.raw.read1(min(65536, limit + 1 - len(body)))
            if not data:
                break
            body.extend(data)
        if len(body) > limit:
            raise ValueError
        result = json.loads(body) if body or reply.status_code != 412 else {}
        if not isinstance(result, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise MediaError('site_restricted' if reply.status_code == 412 else 'list_failed') from None
    except (OSError, HTTPError):
        raise MediaError('network_failed') from None
    if network.access:
        network.access.guard(bytes(body))
    return result


def _get(network, path, params, stop, *, posts=False):
    from app import bili_lists
    url = bili_lists.API + path + ('?' + urlencode(params) if params else '')
    for delay in (2, 5, 0):
        with _request(network, url, stop) as reply:
            if posts and reply.status_code == 412:
                raise MediaError('site_restricted')
            if reply.status_code not in (200, 412):
                raise MediaError('list_failed')
            payload = _body(reply, network, stop)
        code = payload.get('code')
        if code in (-404, 11010):
            raise MediaError('list_missing')
        if code in (-101, 401):
            raise MediaError('access_expired' if network.access else 'access_denied')
        if code in (-403, 403, 53013):
            raise MediaError('access_denied')
        if posts and code == -412:
            raise MediaError('site_restricted')
        if code == -412 or reply.status_code == 412 and code in (None, 0):
            # Retry only temporary throttling, never an explicit challenge.
            message = str(payload.get('message') or payload.get('msg') or '')
            if not delay or re.search(r'验证|风控|权限|登录|拦截|captcha|forbidden|blocked|denied', message, re.I):
                raise MediaError('site_restricted')
            stop.wait(delay)
            _check(stop)
            continue
        if reply.status_code == 412:
            raise MediaError('site_restricted')
        if type(code) is not int:
            raise MediaError('list_failed')
        try:
            bili_lists._response(SimpleNamespace(json=lambda: payload))
        except bili_lists.Restricted:
            raise MediaError('site_restricted') from None
        if posts and code == -400:
            raise bili_lists.ListError('unsupported query')
        if code or not isinstance(payload.get('data'), dict):
            raise MediaError('list_failed')
        return payload['data']


def _text(value, limit=512):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'(?i)https?://\S+', '…', value)
    return ' '.join(value.split())[:limit].encode('utf-8', 'replace').decode()


class _Posts:
    """Adapter for upstream post_page, including its nav lookup and first-page fallback."""

    def __init__(self, network, stop):
        self.network, self.stop = network, stop
        self.total = None

    def get(self, url, params=None, timeout=None):
        from app import bili_lists
        path = url.removeprefix(bili_lists.API)
        try:
            if path == '/x/space/wbi/arc/search':
                # Upstream signs a hard-coded browser fingerprint. Only send
                # the actual query, signed again with the same WBI helper.
                query = {k: params[k] for k in ('mid', 'ps', 'pn', 'order', 'platform')}
                params = bili_lists._wbi(self, query)
            elif path not in ('/x/web-interface/nav', '/x/series/recArchivesByKeywords'):
                raise MediaError('unsupported_url')
            data = _get(self.network, path, params, self.stop, posts=True)
            if path == '/x/web-interface/nav':
                images = data.get('wbi_img')
                if not isinstance(images, dict) or any(not isinstance(images.get(k), str)
                                                       for k in ('img_url', 'sub_url')):
                    raise MediaError('list_failed')
            else:
                alt = path == '/x/series/recArchivesByKeywords'
                rows = data.get('archives') if alt else (data.get('list') or {}).get('vlist')
                if (not isinstance(rows, list) or len(rows) > (100 if alt else 50)
                        or any(not isinstance(v, dict) for v in rows)):
                    raise MediaError('list_failed')
                count = (data.get('page') or {}).get('total' if alt else 'count')
                if type(count) is int and 0 <= count < 2**63:
                    self.total = count
        except (MediaError, AttributeError) as exc:
            # The upstream transport retries generic errors and may switch
            # sources. Only an ordinary API compatibility error may do that.
            raise bili_lists.Restricted('stop') from exc
        return SimpleNamespace(status_code=200, json=lambda: dict(code=0, data=data))


def _posts(network, mid, page, seen, alt, stop):
    from app import bili_lists
    client = _Posts(network, stop)
    try:
        rows, state = bili_lists.post_page(dict(mid=mid), dict(next=page, alt=alt), seen, s=client)
    except bili_lists.ListError as exc:
        if isinstance(exc.__cause__, MediaError):
            raise exc.__cause__ from None
        raise MediaError('list_failed') from None
    source = dict(key=f'up:{mid}', label='投稿视频')
    entries = [dict(url=row['url'], title=_text(row['title']) or row['id'], invalid=False)
               for row in rows if re.fullmatch(r'BV[a-zA-Z0-9]{10}', str(row['id']))]
    if rows and not entries:
        raise MediaError('list_failed')
    total = client.total
    if total is not None and total < len(seen) + len(entries):
        total = None
    return dict(source=source, sources=[source], entries=entries, total=total,
                more=bool(state['next']), note=state['note'], alt=state['alt'])


class Reader:
    def __init__(self, core, url, revision):
        self.match = classify(url)
        if not self.match or self.match['type'] not in ('fav', 'space'):
            raise MediaError('unsupported_url')
        self.access = core.access.lookup(url, revision) if revision is not None else None

    def read(self, key, page, seen, alt=False, *, stop):
        _check(stop)
        network = Network(access=self.access)
        if self.match['type'] == 'space':
            mid = self.match['mid']
            if key and key != f'up:{mid}':
                raise MediaError('invalid_request')
            result = _posts(network, mid, page, seen, alt, stop)
        else:
            result = self._favorites(network, key, page, seen, stop)
        _check(stop)
        if self.access:
            self.access.guard(*result['source'].values(), *(v for row in result['entries'] for v in row.values()))
        return result

    def _favorites(self, network, key, page, seen, stop):
        from app import bili_lists
        fid = self.match['fid']
        if key and key != f'fav:{fid}':
            raise MediaError('invalid_request')
        data = _get(network, '/x/v3/fav/resource/list',
                    dict(media_id=fid, pn=page, ps=20, platform='web'), stop)
        info = data.get('info') or {}
        media = data.get('medias')
        if not isinstance(info, dict) or 'medias' not in data:
            raise MediaError('list_failed')
        if media is None and not (page == 1 and info.get('media_count')):
            media = []
        more = data.get('has_more', False)
        if (not isinstance(media, list) or len(media) > 20 or any(not isinstance(m, dict) for m in media)
                or not isinstance(more, bool)):
            raise MediaError('list_failed')
        label = _text(info.get('title'), 128)
        source = dict(key=f'fav:{fid}', label='收藏夹' + (' · ' + label if label else ''))
        total = info.get('media_count')
        if type(total) is not int or not 0 <= total < 2**63:
            total = None
        added = {}
        for item in media:
            if item.get('type') != 2:
                continue
            bvid = item.get('bvid')
            if not isinstance(bvid, str) or not re.fullmatch(r'BV[a-zA-Z0-9]{10}', bvid):
                continue
            row = bili_lists._video_entry(bvid, _text(item.get('title')), invalid=item.get('attr', 0) != 0)
            if row['url'] not in seen:
                added.setdefault(row['url'], dict(url=row['url'], title=row['title'], invalid=bool(row.get('invalid'))))
        note = ''
        if more and page * 20 >= bili_lists.MAX_ENTRIES:
            more, note = False, f'仅显示前 {bili_lists.MAX_ENTRIES} 项中的视频'
        elif more and not added and (not media or any(m.get('type') == 2 for m in media)):
            more, note = False, '本页没有新视频，已停止读取'
        return dict(source=source, sources=[source], entries=list(added.values()),
                    total=total, more=more, note=note, alt=False)
