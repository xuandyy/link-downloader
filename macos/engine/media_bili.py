"""Bilibili lists. Import upstream only after MediaCore has isolated the home."""
from contextlib import contextmanager
import json
import re
import time
from functools import partial
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from macos.engine.media_core import MediaError
from macos.engine.media_requests import Network, public_http, read_bounded, single_hop_session


_KINDS = {'up': '投稿视频', 'season': '合集', 'series': '系列', 'fav': '收藏夹', 'watchlater': '稍后再看'}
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
    from app import APP_VERSION

    network.list_status = network.list_code = None
    _check(stop)
    with single_hop_session() as session:
        session.headers['User-Agent'] = f'LinkDownloader/{APP_VERSION} (macOS)'
        request = session.prepare_request(requests.Request('GET', url))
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
                network.list_status = reply.status_code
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
    try:
        return _follow_short(network, url, stop)
    except MediaError as exc:
        exc.details.update(stage='short', httpStatus=network.list_status)
        raise


def _follow_short(network, url, stop):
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
    try:
        body = read_bounded(reply, network, 2 * 1024 * 1024, time.monotonic() + 10, stop)
        result = json.loads(body) if body or reply.status_code != 412 else {}
        if not isinstance(result, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise MediaError('site_restricted' if reply.status_code == 412 else 'list_failed') from None
    except (OSError, HTTPError):
        raise MediaError('network_failed') from None
    return result


_STAGES = {
    'nav': 'account', 'list-all': 'folders', 'toview': 'later',
    'search': 'posts', 'recArchivesByKeywords': 'posts',
    'seasons_series_list': 'archives', 'seasons_archives_list': 'archives', 'archives': 'archives',
}
_SITE_CODES = {-101, -105, -111, -351, -352, -353, -400, -403, -404, -412, -509, 401, 403, 412, 429, 11010, 53013}


def _get(network, path, params, *, stop, posts=False, sign=False, tries=1):
    from app import bili_lists
    if sign:
        try:
            params = bili_lists._wbi(None, params, get=partial(_get, network, stop=stop))
        except bili_lists.ListError:
            # A malformed nav response isn't a compatibility error from page 1.
            raise MediaError('list_failed', stage='account') from None
    try:
        return _read(network, path, params, stop, posts=posts)
    except MediaError as exc:
        stage = _STAGES.get(path.rsplit('/', 1)[-1], 'collected' if '/collected/' in path else 'favorites')
        exc.details['stage'] = stage
        if network.list_status:
            exc.details['httpStatus'] = network.list_status
        if type(network.list_code) is int and network.list_code in _SITE_CODES:
            exc.details['siteCode'] = network.list_code
        raise


def _read(network, path, params, stop, *, posts=False):
    from app import bili_lists
    url = bili_lists.API + path + ('?' + urlencode(params) if params else '')
    for delay in (2, 5, 0):
        with _request(network, url, stop) as reply:
            if posts and reply.status_code == 412:
                raise MediaError('site_restricted')
            if reply.status_code not in (200, 412):
                raise MediaError('list_failed')
            payload = _body(reply, network, stop)
        code = network.list_code = payload.get('code')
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
            bili_lists.check_response(payload)
        except bili_lists.Restricted:
            raise MediaError('site_restricted') from None
        if posts and code == -400:
            raise bili_lists.ListError('unsupported query')
        if code or not isinstance(payload.get('data'), dict):
            raise MediaError('list_failed')
        data = payload['data']
        if path.endswith('/list-all') or path.endswith('/collected/list'):
            data['list'] = [f for f in _items(data, 'list') if type(f.get('attr', 0)) is int]
        elif path.endswith('/seasons_series_list'):
            groups = data.get('items_lists')
            if not isinstance(groups, dict):
                raise MediaError('list_failed')
            for key in ('seasons_list', 'series_list'):
                if key in groups:
                    _items(groups, key)
        elif posts and path.endswith('/nav'):
            images = data.get('wbi_img')
            if not isinstance(images, dict) or not all(isinstance(images.get(k), str) and images[k]
                                                       for k in ('img_url', 'sub_url')):
                raise MediaError('list_failed')
        elif posts:
            alt = path.endswith('/recArchivesByKeywords')
            rows = _items(data if alt else data.get('list'), 'archives' if alt else 'vlist')
            if len(rows) > (100 if alt else 50):
                raise MediaError('list_failed')
        return data


def _text(value, limit=512):
    if not isinstance(value, str):
        return ''
    value = re.sub(r'(?i)https?://\S+', '…', value)
    return ' '.join(value.split())[:limit].encode('utf-8', 'replace').decode()


def _posts(get, mid, page, seen, alt):
    from app import bili_lists
    try:
        rows, state = bili_lists.post_page(dict(mid=mid), dict(next=page, alt=alt), seen, get=get, client_info={})
    except bili_lists.ListError:
        raise MediaError('list_failed') from None
    entries = _entries(rows, seen)
    if rows and not entries:
        raise MediaError('list_failed')
    total = state['total']
    if not len(seen) + len(entries) <= total < 2**63:
        total = None
    return dict(entries=entries, total=total, more=bool(state['next']), note=state['note'], alt=state['alt'])


def _entries(rows, seen):
    added = {}
    for row in rows:
        bvid = row['id']
        if isinstance(bvid, str) and re.fullmatch(r'BV[a-zA-Z0-9]{10}', bvid) and row['url'] not in seen:
            added.setdefault(row['url'], dict(url=row['url'], title=_text(row['title']) or bvid,
                                              invalid=bool(row.get('invalid'))))
    return list(added.values())


def _items(data, key):
    if not isinstance(data, dict) or key not in data:
        raise MediaError('list_failed')
    value = data[key]
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise MediaError('list_failed')
    return value


def _labels(rows, *, public=False):
    sources = {}
    for row in rows:
        key = row['key']
        if public and row.get('private'):
            continue
        if re.fullmatch(rf'fav:{_ID}|(?:season|series):(?:0|{_ID}):{_ID}|watchlater', key):
            sources.setdefault(key, _text(row['label'], 160))
    return sources


def _space(get, mid):
    from app import bili_lists
    sources = {f'up:{mid}': '投稿视频'}
    failure = None
    for load in (bili_lists.archive_sources, bili_lists.created_sources):
        try:
            sources.update(_labels(load(mid, get), public=True))
        except MediaError as exc:
            if exc.code in ('access_expired', 'cancelled'):
                raise
            failure = exc
            if exc.code in ('site_restricted', 'access_denied'):
                break
    if failure and len(sources) == 1:
        raise failure
    return sources, '部分来源暂时无法读取' if failure else ''


def _mine(get):
    from app import bili_lists
    nav = get('/x/web-interface/nav', {})
    if nav.get('isLogin') is not True:
        raise MediaError('access_expired', stage='account')
    mid = str(nav.get('mid'))
    if not re.fullmatch(_ID, mid):
        raise MediaError('list_failed', stage='account')
    sources = _labels(bili_lists.created_sources(mid, get))
    note = ''
    try:
        for pn in range(1, 6):
            rows, more = bili_lists.collected_page(mid, pn, get)
            for key, label in _labels(rows).items():
                sources.setdefault(key, label)
            if not more:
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
        sources.update(_labels([bili_lists.later_source(get)]))
    except MediaError as exc:
        if not sources or exc.code in ('access_expired', 'cancelled'):
            raise
        note = '部分个人来源暂时无法读取'
    return sources, note


def _collection(get, key, page, seen, authorized):
    from app import bili_lists
    kind, *ids = key.split(':')
    favorite, later = kind == 'fav', kind == 'watchlater'
    source = dict(kind=_KINDS[kind])
    if favorite:
        source['fid'] = ids[0]
    elif not later:
        source.update(mid=ids[0], sid=ids[1])
    rows, data, size = bili_lists.video_page(source, page, get, invalid_field='state' if later else 'attr')
    meta = data.get('info' if favorite else 'meta') or {}
    counts = meta if favorite else data.get('page') or {}
    if not isinstance(meta, dict) or not isinstance(counts, dict):
        raise MediaError('list_failed')
    name = _text(meta.get('title' if favorite else 'name'), 128)
    if favorite and type(meta.get('attr')) is int and meta['attr'] & 1:
        if not authorized:
            raise MediaError('access_denied')
        name = (name or ids[0]) + '（私密）'
    total = data.get('count') if later else counts.get('media_count' if favorite else 'total')
    if type(total) is not int or not 0 <= total < 2**63:
        total = None
    media = _items(data, 'list' if later else 'medias' if favorite else 'archives')
    if len(media) > size or favorite and page == 1 and total and data['medias'] is None:
        raise MediaError('list_failed')
    added = _entries(rows, seen)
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
    elif more and not added and (not media or rows or not favorite or any(m.get('type') == 2 for m in media)):
        more, note = False, '本页没有新视频，已停止读取'
    return name, dict(entries=added, total=total, more=more, note=note, alt=False)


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
        try:
            return self._read_page(key, page, seen, alt, stop)
        except (AttributeError, TypeError, ValueError, KeyError):
            raise MediaError('list_failed') from None

    def _read_page(self, key, page, seen, alt, stop):
        _check(stop)
        get = partial(_get, Network(access=self.access), stop=stop)
        sources = self.sources.copy()
        if not key:
            key = '@sources' if self.mine else next(iter(sources))
        if key == '@sources' and (self.mid or self.mine):
            catalog, note = _mine(get) if self.mine else _space(get, self.mid)
            sources = {**sources, **catalog}
            result = dict(entries=[], note=note)
        elif key not in sources:
            raise MediaError('invalid_request')
        elif key.startswith('up:'):
            result = _posts(get, self.mid, page, seen, alt)
        else:
            name, result = _collection(get, key, page, seen, self.access is not None)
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
