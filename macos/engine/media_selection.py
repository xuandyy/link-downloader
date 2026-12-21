"""A bounded visible name and an opaque reconstruction key for a media choice."""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from macos.engine.media_core import MediaError


def visible(text, fallback, limit=140):
    text = unquote(str(text or ''))
    # Keep questions and words like "Cookie" in ordinary titles. Reject
    # explicit fields, quoted or identifier-like values and nested escapes
    # before sanitizing separators.
    if re.search(r'(?i)https?://|=|%[0-9a-f]{2}|bearer|提取码|口令|[a-z0-9_-]{32,}|'
                 r'(?:access|refresh|auth|session|id)[_-]token|client[_-]secret|'
                 r'''(?:cookie|authorization|signature|token|password)(?:[\s"'\\]*[:：]|\s+["'“‘]|\s+[a-z._+-]*\d)''', text):
        return fallback
    text = ''.join(' ' if unicodedata.category(c).startswith('C') or c in '/:\\' else c for c in text)
    return ' '.join(text.split()).encode()[:limit].decode(errors='ignore').strip(' .') or fallback


def previews(video, option):
    title = visible(video.title, '媒体')
    tag = visible(option.tag, '音频' if option.kind == 'audio' else '原画质', 50)
    info = video.info
    track = next((f for f in info.get('formats') or [] if f.get('format_id') == option.format), info)
    ext = 'mp4' if '+' in option.format else track.get('ext', '')
    return dict(basenameTitle=title, basenameQuality=f'{title} [{tag}]',
                extension=ext if isinstance(ext, str) and re.fullmatch('[a-z0-9]{1,8}', ext) else '')


def basename(video, option, params, naming):
    if 'basename' not in params:
        return previews(video, option)['basenameTitle' if naming == 'title' else 'basenameQuality']
    name = params['basename']
    if (not isinstance(name, str) or not name.strip() or name.strip().startswith('.')
            or len(name.strip().encode()) > 200 or any(
                c in '/:\\' or unicodedata.category(c).startswith('C') for c in name)):
        raise MediaError('invalid_name')
    return name.strip()


def fingerprint(value):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def source(url, samples):
    # Reconstruct only known public IDs. A loopback fixture must be explicitly
    # enabled at launch and never retains query parameters or arbitrary paths.
    parts = urlsplit(url)
    if (samples and parts.hostname == '127.0.0.1' and parts.username is None
            and parts.port and not parts.query and not parts.fragment
            and re.fullmatch(r'/[a-zA-Z0-9_-]{1,32}\.(mp4|mpd|m3u8|html)', parts.path)):
        return url
    if parts.hostname in ('www.bilibili.com', 'bilibili.com'):
        match = re.fullmatch(r'/video/(BV[a-zA-Z0-9]{10})/?', parts.path)
        if match:
            from urllib.parse import parse_qs
            episode = parse_qs(parts.query).get('p', ['1'])
            if len(episode) == 1 and re.fullmatch('[1-9][0-9]{0,5}', episode[0]):
                return 'https://www.bilibili.com/video/' + match[1] + '?p=' + episode[0]
    if parts.hostname == 'www.douyin.com' and re.fullmatch('/video/[0-9]{10,25}', parts.path):
        return 'https://www.douyin.com' + parts.path
    return None


def source_key(url, access):
    # A v1 anonymous engine compares this field with a plain hex digest before
    # going online. A tagged key cannot match even when the user supplies a URL.
    if access is None:
        return fingerprint(url)
    return 'account:' + fingerprint([access.site, access.identity, url])


def bilibili_cid(info):
    # media_subtitles.install records the extractor's chosen cid without
    # requesting CC data, including when subtitle delivery is disabled.
    subtitles = info.get('subtitles')
    index = subtitles.get('bili-cc') if isinstance(subtitles, dict) else None
    if isinstance(index, list) and len(index) == 1 and isinstance(index[0], dict):
        cid = str(index[0].get('cid'))
        if re.fullmatch('[1-9][0-9]*', cid):
            return cid
    return None


def install_player_routes(extractors):
    # Keep the upstream preference order, but never copy a signed playback
    # URL (which may include the viewer ID) to a generated mirror.
    candidates = extractors.bili_url_candidates

    def supplied_routes(base, backups):
        supplied = {base, *backups}
        return [url for url in candidates(base, backups) if url in supplied]

    extractors.bili_url_candidates = supplied_routes


def same_bilibili_stream(before, after, cid, fid, *, pin_common=False):
    """Verify all routes, or pin the fresh first transfer to verified routes only."""
    if not cid or not re.fullmatch('[1-9][0-9]*', cid) or not re.fullmatch('[0-9]+', fid):
        return False
    resource = re.compile(r'https://([a-z0-9-]+\.bilivideo\.com)(/upgcxcode/[0-9]{2}/[0-9]{2}/'
                          rf'{cid}/{cid}(?:_(?:da|nb)[0-9]+)?-[0-9]+-{fid}\.m4s)')

    def key(url):
        if not isinstance(url, str) or '#' in url:
            return None
        base, _, query = url.partition('?')
        match = resource.fullmatch(base)
        if not match:
            return None
        # Bilibili reorders fields. Compare unambiguous raw name/value pairs
        # without decoding, re-encoding or changing the URL actually sent.
        fields = {}
        for field in query.split('&'):
            name, sep, value = field.partition('=')
            if not sep or not re.fullmatch('[a-zA-Z0-9_-]+', name) or name in fields:
                return None
            fields[name] = value
        if (not re.fullmatch('[0-9]{10}', fields.get('deadline', ''))
                or not re.fullmatch('[0-9a-fA-F]{32}', fields.get('upsig', ''))):
            return None
        # CDN request metadata can rotate even when the file and tier do
        # not change. Keep all other fields, including platform and account.
        rotating = {'deadline', 'upsig', 'trid', 'qn_dyeid', 'oi', 'os', 'uparams', 'V', 'orderid'}
        return match[2], match[1], tuple(sorted((k, None if k in rotating else v) for k, v in fields.items()))

    def resources(track):
        candidates = track.get('url_candidates', [])
        if not isinstance(candidates, list):
            return None
        return [(key(url), url) for url in [track.get('url'), *candidates]]

    original, fresh = resources(before), resources(after)
    if not original or not fresh:
        return False
    first, current = original[0][0], fresh[0][0]
    if not first or not current or first[0] != current[0]:
        return False
    path = first[0]
    if (all(k and k[0] == path for k, _ in original)
            and [k for k, _ in original] == [k for k, _ in fresh]):
        return True
    if not pin_common:
        return False
    # Upstream benchmarks every backup and may promote any of them. Remove
    # all unverified routes before that step, without rewriting signed URLs.
    known = {k for k, _ in original if k and k[0] == path}
    usable = list(dict.fromkeys(url for k, url in fresh if k in known))
    if not usable:
        return False
    after['url'] = usable[0]
    if 'url_candidates' in after:
        after['url_candidates'] = usable
    return True


_XHS_CDN_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:xhscdn\.(?:com|net)|xiaohongshu\.com)')
_XHS_SIGNED_PREFIX = re.compile(r'^/(?:[0-9]{10}/[0-9a-f]{32}|[0-9a-f]{32}/[0-9a-f]{8})(/stream/.+)$')
_DOUYIN_CDN_HOST = re.compile(
    r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:douyinvod|douyin|iesdouyin|snssdk|bytevcloudapi|zjcdn)\.com')
_DOUYIN_PLAY_HOST = re.compile(
    r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:douyin|iesdouyin|snssdk)\.com')
_DOUYIN_TOS_PATH = re.compile(r'^/(?:[0-9a-f]{32}/[0-9a-f]{8}/)?(video/tos/[A-Za-z0-9_./-]+?)/?$')
_X_CDN_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*video\.twimg\.com')
_XHS_PAGE_HOST = re.compile(r'(?:www\.)?(?:xiaohongshu|rednote)\.com')
_DOUYIN_PAGE_HOST = re.compile(r'(?:(?:www|m)\.)?(?:ies)?douyin\.com')


def _parse_cdn_url(url, host_pattern):
    if not isinstance(url, str) or not url or '#' in url or any(c.isspace() or ord(c) < 32 for c in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https') or parts.username is not None or parts.password is not None:
        return None
    if parts.port is not None and not ((parts.scheme == 'https' and parts.port == 443)
                                       or (parts.scheme == 'http' and parts.port == 80)):
        return None
    host = (parts.hostname or '').lower()
    raw_host = parts.netloc.lower().split(':')[0]
    if not host or raw_host != host or not host_pattern.fullmatch(host):
        return None
    path = parts.path
    if (not path or not path.startswith('/') or path == '/'
            or re.search(r'(?i)%(?:2f|5c|25)', path)
            or any(segment in ('.', '..') for segment in path.split('/'))):
        return None
    return parts.scheme, host, path, parts.query


def _same_cdn_stream(before, after, key_fn, *, pin_common=False):
    def resources(track):
        candidates = track.get('url_candidates', [])
        if not isinstance(candidates, list):
            return None
        return [(key_fn(url), url) for url in [track.get('url'), *candidates]]

    original, fresh = resources(before), resources(after)
    if not original or not fresh:
        return False
    first, current = original[0][0], fresh[0][0]
    if not first or not current:
        return False
    orig_scheme, orig_key = first
    curr_scheme, curr_key = current
    if curr_key != orig_key or (orig_scheme == 'https' and curr_scheme != 'https'):
        return False

    def allowed(parsed):
        return (parsed is not None and parsed[1] == orig_key
                and (orig_scheme != 'https' or parsed[0] == 'https'))

    if not pin_common:
        return all(allowed(k) for k, _ in original) and all(allowed(k) for k, _ in fresh)
    usable = list(dict.fromkeys(url for k, url in fresh if allowed(k)))
    if not usable:
        return False
    after['url'] = usable[0]
    if 'url_candidates' in after:
        after['url_candidates'] = usable
    return True


def same_xiaohongshu_stream(before, after, *, pin_common=False):
    """Verify Xiaohongshu CDN stream rotation on the exact same video path."""
    def key(url):
        parsed = _parse_cdn_url(url, _XHS_CDN_HOST)
        if not parsed:
            return None
        scheme, _, path, _ = parsed
        signed = _XHS_SIGNED_PREFIX.fullmatch(path)
        return scheme, signed[1] if signed else path

    return _same_cdn_stream(before, after, key, pin_common=pin_common)


def same_douyin_stream(before, after, *, pin_common=False):
    """Verify Douyin CDN stream rotation on the same video_id or media object path."""
    from urllib.parse import parse_qs

    def key(url):
        parsed = _parse_cdn_url(url, _DOUYIN_CDN_HOST)
        if not parsed:
            return None
        scheme, host, path, query = parsed
        if path in ('/aweme/v1/play', '/aweme/v1/play/'):
            if not _DOUYIN_PLAY_HOST.fullmatch(host):
                return None
            fields = parse_qs(query, keep_blank_values=True)
            video_id = fields.get('video_id')
            if not video_id or len(video_id) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{8,128}', video_id[0]):
                return None
            ratio = tuple(fields.get('ratio', ()))
            file_id = tuple(fields.get('file_id', ()))
            return scheme, ('play', video_id[0], ratio, file_id)
        tos = _DOUYIN_TOS_PATH.fullmatch(path)
        if tos:
            return scheme, ('tos', tos[1])
        return scheme, ('path', path)

    return _same_cdn_stream(before, after, key, pin_common=pin_common)


def same_x_stream(before, after, *, pin_common=False):
    """Verify X/Twitter direct video stream rotation on the exact same video.twimg.com path."""
    def key(url):
        parsed = _parse_cdn_url(url, _X_CDN_HOST)
        if not parsed or parsed[0] != 'https':
            return None
        return parsed[0], parsed[2]

    return _same_cdn_stream(before, after, key, pin_common=pin_common)


def same_work_webpage(old, new, site=None):
    """Verify two extractions refer to the same canonical work webpage."""
    before, after = old.get('webpage_url'), new.get('webpage_url')
    if before == after:
        return bool(before)
    if not site or not isinstance(before, str) or not isinstance(after, str):
        return False
    extractor = old.get('extractor_key')
    work_id = str(old.get('id') or '')
    if site == 'xiaohongshu' and extractor in ('XiaoHongShuNote', 'XiaoHongShu'):
        if not re.fullmatch(r'[\da-f]{24}', work_id):
            return False
        page_re = re.compile(rf'^/(?:explore|discovery/item|user/profile/[\da-f]+)/{work_id}/?$')
        left = _parse_cdn_url(before, _XHS_PAGE_HOST)
        right = _parse_cdn_url(after, _XHS_PAGE_HOST)
    elif site == 'douyin' and extractor in ('DouyinShare', 'Douyin'):
        if not re.fullmatch(r'[0-9]{10,25}', work_id):
            return False
        page_re = re.compile(rf'^/(?:share/)?(?:video|note|slides)/{work_id}/?$')
        left = _parse_cdn_url(before, _DOUYIN_PAGE_HOST)
        right = _parse_cdn_url(after, _DOUYIN_PAGE_HOST)
    else:
        return False
    if not left or not right:
        return False
    if left[0] == 'https' and right[0] != 'https':
        return False
    return bool(page_re.fullmatch(left[2]) and page_re.fullmatch(right[2]))


def unique_track(info, fid):
    matches = [track for track in info.get('formats') or [info] if track.get('format_id') == fid]
    return matches[0] if len(matches) == 1 else None


def track_fields(extractor, *, refresh):
    # Field order is part of the on-disk selection. Bilibili's format ID can
    # come from a CDN filename independently of the official quality tier.
    keys = ('format_id', 'protocol', 'ext', 'vcodec', 'acodec', 'width', 'height',
            'fps', 'tbr', 'abr', 'language', 'audio_channels')
    if extractor == 'BiliBili':
        return keys + ('dynamic_range', 'quality')
    return keys if refresh else keys + ('dynamic_range',)


def selection(video, option, samples):
    info = video.info
    page = source(video.url, samples)
    work = [info.get(key) for key in ('extractor_key', 'id', 'playlist_id', 'playlist_index',
                                      'episode_number', 'uploader_id', 'duration')]
    cid = bilibili_cid(info)
    if info.get('extractor_key') == 'BiliBili':
        part = re.fullmatch(r'(BV[a-zA-Z0-9]{10})(?:_p([1-9][0-9]*))?', str(info.get('id')))
        if part:
            if not cid:
                raise MediaError('selection_changed')
            # source() adds ?p=1. Normalize the extractor's bare BV ID
            # to the corresponding first part and keep every other index.
            work[1] = part[1] + '_p' + (part[2] or '1')
    if cid:
        work.append(cid)
    keys = track_fields(info.get('extractor_key'), refresh=False)
    # HTML5 extractors can reuse an ID at the same ordinal for a different video.
    if not page or samples and urlsplit(page).hostname == '127.0.0.1':
        keys += ('url', 'manifest_url', 'fragments')
    tracks = []
    for fid, _ in option.streams:
        selected = unique_track(info, fid)
        if selected is None:
            raise MediaError('invalid_selection')
        tracks.append([selected.get(key) for key in keys])
    return dict(page=page, sourceKey=source_key(page or video.url, getattr(video, 'access', None)),
                selection=fingerprint([work, option.kind, option.variant, option.format, tracks]))
