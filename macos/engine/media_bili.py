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
        if network.access and not network.access.has_cookie(request.url, 'SESSDATA'):
            raise MediaError('access_denied')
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
            if not delay or (message and not re.fullmatch(
                    r'(?:请求太频繁|请求过于频繁|访问频繁|限流|too many requests)[。.!！]?', message.strip(), re.I)):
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
    entries = [dict(url=row['url'], title=_text(row['title']) or row['id'], invalid=False)
               for row in rows if re.fullmatch(r'BV[a-zA-Z0-9]{10}', str(row['id']))]
    if rows and not entries:
        raise MediaError('list_failed')
    total = client.total
    if total is not None and total < len(seen) + len(entries):
        total = None
    return dict(entries=entries, total=total,
                more=bool(state['next']), note=state['note'], alt=state['alt'])


_KINDS = {'up': '投稿视频', 'season': '合集', 'series': '系列', 'fav': '收藏夹', 'watchlater': '稍后再看'}


def _items(data, key):
    if not isinstance(data, dict) or key not in data:
        raise MediaError('list_failed')
    value = data[key]
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise MediaError('list_failed')
    return value


def _archives(network, mid, stop):
    data = _get(network, '/x/polymer/web-space/seasons_series_list',
                dict(mid=mid, page_num=1, page_size=20), stop)
    items = data.get('items_lists')
    if not isinstance(items, dict):
        raise MediaError('list_failed')
    sources = {}
    for kind, field in [('season', 'seasons_list'), ('series', 'series_list')]:
        for entry in _items(items, field) if field in items else []:
            meta = entry.get('meta')
            if not isinstance(meta, dict):
                continue
            sid = str(meta.get(kind + '_id'))
            if re.fullmatch(_ID, sid):
                name = _text(meta.get('name'), 128) or sid
                sources[f'{kind}:{mid}:{sid}'] = f'{_KINDS[kind]} · {name}'
    return sources


def _folders(network, mid, stop, private=False):
    from app import bili_lists
    data = _get(network, '/x/v3/fav/folder/created/list-all', dict(up_mid=mid), stop)
    sources = {}
    for item in _items(data, 'list'):
        if not re.fullmatch(_ID, str(item.get('id'))) or type(item.get('attr', 0)) is not int:
            continue
        source = bili_lists._fav_source(item)
        if private or not source['private']:
            sources[source['key']] = _text(source['label'], 160)
    return sources


def _space(network, mid, stop):
    sources = {f'up:{mid}': '投稿视频'}
    failure = None
    for load in (_archives, _folders):
        try:
            sources.update(load(network, mid, stop))
        except MediaError as exc:
            if exc.code in ('access_expired', 'cancelled'):
                raise
            failure = exc
            if exc.code in ('site_restricted', 'access_denied'):
                break
    if failure and len(sources) == 1:
        raise failure
    return sources, '部分来源暂时无法读取' if failure else ''


def _mine(network, stop):
    # Same order and five-page limit as my_sources, without desktop login state.
    nav = _get(network, '/x/web-interface/nav', {}, stop)
    if nav.get('isLogin') is not True:
        raise MediaError('access_expired')
    mid = str(nav.get('mid'))
    if not re.fullmatch(_ID, mid):
        raise MediaError('list_failed')
    sources = _folders(network, mid, stop, private=True)
    note = ''
    try:
        for pn in range(1, 6):
            data = _get(network, '/x/v3/fav/folder/collected/list',
                        dict(up_mid=mid, pn=pn, ps=20, platform='web'), stop)
            for item in _items(data, 'list'):
                fid = str(item.get('id'))
                owner = str(item.get('mid') or 0)
                title = _text(item.get('title'), 128) or fid
                if not re.fullmatch(_ID, fid):
                    continue
                if item.get('type') == 21 and (owner == '0' or re.fullmatch(_ID, owner)):
                    sources.setdefault(f'season:{owner}:{fid}', '收藏的合集 · ' + title)
                elif item.get('type') == 11:
                    sources.setdefault('fav:' + fid, '收藏的收藏夹 · ' + title)
            if not data.get('has_more'):
                break
        else:
            note = '收藏的合集和收藏夹仅读取前 5 页'
    except MediaError as exc:
        if exc.code in ('access_expired', 'cancelled'):
            raise
        if exc.code in ('site_restricted', 'access_denied'):
            if not sources:
                raise
            return sources, '部分个人来源访问受限'
        note = '暂时无法完整读取收藏的合集和收藏夹'
    try:
        _get(network, '/x/v2/history/toview', dict(ps=1), stop)
        sources['watchlater'] = '稍后再看'
    except MediaError as exc:
        if not sources or exc.code in ('access_expired', 'cancelled'):
            raise
        note = '部分个人来源暂时无法读取'
    return sources, note


def _collection(network, key, page, seen, stop):
    from app import bili_lists
    kind, *ids = key.split(':')
    favorite = kind == 'fav'
    size = 20 if favorite else 100
    later = kind == 'watchlater'
    if later:
        size = bili_lists.MAX_ENTRIES
        path = '/x/v2/history/toview'
        params = dict(ps=size)
    elif favorite:
        path = '/x/v3/fav/resource/list'
        params = dict(media_id=ids[0], pn=page, ps=size, platform='web')
    elif kind == 'season':
        path = '/x/polymer/web-space/seasons_archives_list'
        params = dict(mid=ids[0], season_id=ids[1], page_num=page, page_size=size, sort_reverse='false')
    else:
        path = '/x/series/archives'
        params = dict(mid=ids[0], series_id=ids[1], pn=page, ps=size, sort='desc')
    data = _get(network, path, params, stop)
    meta = data.get('info' if favorite else 'meta') or {}
    counts = meta if favorite else data.get('page') or {}
    if not isinstance(meta, dict) or not isinstance(counts, dict):
        raise MediaError('list_failed')
    name = _text(meta.get('title' if favorite else 'name'), 128)
    if favorite and type(meta.get('attr')) is int and meta['attr'] & 1:
        if not network.access:
            raise MediaError('access_denied')
        name = (name or ids[0]) + '（私密）'
    total = data.get('count') if later else counts.get('media_count' if favorite else 'total')
    if type(total) is not int or not 0 <= total < 2**63:
        total = None
    media = _items(data, 'list' if later else 'medias' if favorite else 'archives')
    if len(media) > size or favorite and page == 1 and total and data['medias'] is None:
        raise MediaError('list_failed')
    added = {}
    videos = [v for v in media if v.get('type') == 2] if favorite else media
    for item in videos:
        bvid = item.get('bvid')
        if not isinstance(bvid, str) or not re.fullmatch(r'BV[a-zA-Z0-9]{10}', bvid):
            continue
        invalid = item.get('state' if later else 'attr', 0) != 0
        row = bili_lists._video_entry(bvid, _text(item.get('title')), invalid=invalid)
        if row['url'] not in seen:
            added.setdefault(row['url'], dict(url=row['url'], title=row['title'], invalid=bool(row.get('invalid'))))
    more = len(seen) + len(added) < total if total is not None else len(media) == size
    if favorite:
        more = data.get('has_more', more)
        if not isinstance(more, bool):
            raise MediaError('list_failed')
    note = ''
    if later and more:
        more, note = False, f'稍后再看仅读取站点返回的前 {len(media)} 项'
    elif more and page * size >= bili_lists.MAX_ENTRIES:
        more, note = False, f'仅显示前 {bili_lists.MAX_ENTRIES} 项中的视频'
    elif more and not added and (not media or videos):
        more, note = False, '本页没有新视频，已停止读取'
    return name, dict(entries=list(added.values()), total=total, more=more, note=note, alt=False)


class Reader:
    def __init__(self, core, url, revision):
        self.mine = url == 'mine'
        match = dict(type='mine') if self.mine else classify(url)
        if not match:
            raise MediaError('unsupported_url')
        if (self.mine or match['type'] == 'watchlater') and revision is None:
            raise MediaError('access_denied')
        kind = 'up' if match['type'] == 'space' else match['type']
        self.mid = match.get('mid') if kind == 'up' else None
        if kind in ('mine', 'watchlater'):
            key = kind
        elif kind == 'up':
            key = f'up:{self.mid}'
        elif kind == 'fav':
            key = 'fav:' + match['fid']
        else:
            key = f'{kind}:{match["mid"]}:{match["sid"]}'
        self.sources = {} if self.mine else {key: _KINDS[kind]}
        site = 'https://api.bilibili.com/' if self.mine else url
        self.access = core.access.lookup(site, revision) if revision is not None else None

    def read(self, key, page, seen, alt=False, *, stop):
        _check(stop)
        network = Network(access=self.access)
        sources = self.sources.copy()
        if not key:
            key = '@sources' if self.mine else next(iter(sources))
        if key == '@sources' and (self.mid or self.mine):
            catalog, note = _mine(network, stop) if self.mine else _space(network, self.mid, stop)
            sources = {**sources, **catalog}
            result = dict(entries=[], note=note)
        elif key not in sources:
            raise MediaError('invalid_request')
        elif key.startswith('up:'):
            result = _posts(network, self.mid, page, seen, alt, stop)
        else:
            name, result = _collection(network, key, page, seen, stop)
            if name and not (self.mid or self.mine):
                sources[key] = f'{_KINDS[key.split(":")[0]]} · {name}'
        if key != '@sources':
            result['source'] = dict(key=key, label=sources[key])
        result['sources'] = [dict(key=k, label=v) for k, v in sources.items()]
        _check(stop)
        if self.access:
            self.access.guard(*sources.keys(), *sources.values(), *(v for row in result['entries'] for v in row.values()))
        self.sources = sources
        return result
