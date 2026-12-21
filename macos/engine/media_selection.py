"""A bounded visible name and an opaque reconstruction key for a media choice."""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from macos.engine.media_core import MediaError


def visible(text, fallback, limit=140):
    text = unquote(str(text or ''))
    if re.search(r'(?i)https?://|[?&=]|cookie|bearer|authorization|signature|token|password|'
                 r'提取码|口令|[a-zA-Z0-9_-]{32,}', text):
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


def same_bilibili_stream(before, after, cid, fid):
    """Match the original CDN resources, including every ordered backup."""
    if not cid or not re.fullmatch('[1-9][0-9]*', cid) or not re.fullmatch('[0-9]+', fid):
        return False
    resource = re.compile(r'https://[a-z0-9-]+\.bilivideo\.com/upgcxcode/[0-9]{2}/[0-9]{2}/'
                          rf'{cid}/{cid}-[0-9]+-{fid}\.m4s')

    def key(url):
        if not isinstance(url, str) or '#' in url:
            return None
        base, _, query = url.partition('?')
        if not resource.fullmatch(base):
            return None
        # Compare the raw, ordered query. Never decode/re-encode or change
        # the URL actually sent. Reject ambiguous names and duplicate keys.
        fields = {}
        for field in query.split('&'):
            name, sep, value = field.partition('=')
            if not sep or not re.fullmatch('[a-zA-Z0-9_-]+', name) or name in fields:
                return None
            fields[name] = value
        if (not re.fullmatch('[0-9]{10}', fields.get('deadline', ''))
                or not re.fullmatch('[0-9a-fA-F]{32}', fields.get('upsig', ''))):
            return None
        fields['deadline'] = fields['upsig'] = None
        return base, list(fields.items())

    def resources(track):
        candidates = track.get('url_candidates', [])
        if not isinstance(candidates, list):
            return None
        # Upstream benchmarks backups and may promote any one of them.
        keys = [key(url) for url in [track.get('url'), *candidates]]
        return keys if None not in keys else None

    original = resources(before)
    return original is not None and original == resources(after)


def selection(video, option, samples):
    info = video.info
    def fields(data, names):
        return [data.get(key) for key in names.split()]

    page = source(video.url, samples)
    work = fields(info, 'extractor_key id playlist_id playlist_index episode_number uploader_id duration')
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
    tracks = []
    for fid, _ in option.streams:
        selected = [f for f in info.get('formats') or [info] if f.get('format_id') == fid]
        if len(selected) != 1:
            raise MediaError('invalid_selection')
        tracks.append(fields(selected[0], 'format_id protocol ext vcodec acodec width height fps '
                             'tbr abr language audio_channels dynamic_range'))
        # The Bilibili extractor can derive format_id from a CDN filename
        # independently of the official quality tier in the play response.
        if info.get('extractor_key') == 'BiliBili':
            tracks[-1].append(selected[0].get('quality'))
        # HTML5 extractors can assign the same id to a different video at
        # the same ordinal. No stable public work ID can stand in for its URL.
        if not page or samples and urlsplit(page).hostname == '127.0.0.1':
            tracks[-1].extend(fields(selected[0], 'url manifest_url fragments'))
    return dict(page=page, sourceKey=source_key(page or video.url, getattr(video, 'access', None)),
                selection=fingerprint([work, option.kind, option.variant, option.format, tracks]))
