"""Convert selected in-memory or HTTP captions, then publish beside verified video."""
import html
import json
import os
import re
from urllib.parse import parse_qs, urlencode, urljoin

from macos.engine import media_requests
from macos.engine.media_core import MediaError
from macos.engine.media_library import identity
from macos.engine.media_storage import Storage, publication

_LIMIT = 4 * 1024 * 1024
_TIME = r'(?:[0-9]{1,3}:)?[0-5][0-9]:[0-5][0-9][.,][0-9]{3}'
_TIMING = re.compile(rf'({_TIME})[ \t]+-->[ \t]+({_TIME})(?:[ \t]+.*)?')


def _milliseconds(value):
    fields = value.replace(',', '.').replace('.', ':').split(':')
    hours, minutes, seconds, millis = map(int, fields if len(fields) == 4 else ['0', *fields])
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _stamp(ms):
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def _srt(raw):
    if not raw or len(raw) > _LIMIT:
        raise ValueError
    text = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n').strip()
    blocks = re.split(r'\n[ \t]*\n', text)
    webvtt = re.fullmatch(r'WEBVTT(?:[ \t].*)?', blocks[0].split('\n')[0])
    if webvtt:
        blocks.pop(0)
    cues = []
    last = 0
    for block in blocks:
        lines = block.split('\n')
        if webvtt and (lines[0] in ('STYLE', 'REGION', 'NOTE') or lines[0].startswith('NOTE ')):
            continue
        if '-->' not in lines[0] and (webvtt or lines[0].isdecimal()):
            lines.pop(0)
        timing = lines and _TIMING.fullmatch(lines[0].strip())
        if not timing:
            raise ValueError
        start, end = map(_milliseconds, timing.groups())
        body = '\n'.join(lines[1:])
        body = html.unescape(re.sub(r'<[^<>\n]*>', '', body)).strip()
        if (not body or '-->' in body or start < last or end <= start
                or not all(line.strip() for line in body.splitlines())
                or re.search(r'[\x00-\x08\x0b-\x1f\x7f]', body)):
            raise ValueError
        cues.append(f'{len(cues) + 1}\n{_stamp(start)} --> {_stamp(end)}\n{body}\n\n')
        last = start
    if not cues:
        raise ValueError
    return ''.join(cues).encode()


def install():
    """Keep the extractor's exact episode selection but defer CC I/O until opt-in."""
    from yt_dlp.extractor.bilibili import BilibiliBaseIE

    original_login = BilibiliBaseIE.is_logged_in

    def logged_in(self):
        # The upstream extractor otherwise asks for a preview even when the
        # play endpoint receives SESSDATA. Keep actual credentials out of its jar.
        network = self.get_param('mac_network')
        if network and network.access:
            return network.access.has_cookie('https://api.bilibili.com/x/player/wbi/playurl', 'SESSDATA')
        return original_login.fget(self)

    def deferred(self, video_id, cid, aid=None):
        if not cid:
            return {}
        params = {'aid': aid} if aid else {'bvid': video_id}
        url = 'https://api.bilibili.com/x/player/wbi/v2?' + urlencode(dict(params, cid=cid))
        return {'bili-cc': [dict(url=url, ext='json', cid=str(cid))]}

    BilibiliBaseIE.is_logged_in = property(logged_in)
    BilibiliBaseIE.extract_subtitles = deferred


def _bilibili(index, task):
    # Use the same client as the player metadata request, without copying
    # extractor cookies or headers into the bounded subtitle transport.
    from yt_dlp.utils.networking import std_headers
    raw = media_requests.fetch_bytes(index['url'], task.network, _LIMIT, report_access=True,
                                     user_agent=std_headers['User-Agent'])
    if raw is None:
        raise MediaError('fetch_failed')
    payload = json.loads(raw)
    if payload.get('code') != 0:
        raise MediaError('fetch_failed')
    data = payload['data']
    if str(data.get('cid', index['cid'])) != index['cid']:
        raise ValueError
    tracks = {}
    for item in (data.get('subtitle') or {}).get('subtitles') or []:
        if isinstance(item, dict) and item.get('lan') and item.get('subtitle_url'):
            url = urljoin('https://api.bilibili.com/', item['subtitle_url'])
            tracks.setdefault(item['lan'], []).append(dict(url=url, ext='bili-json'))
    if not tracks and data.get('need_login_subtitle'):
        raise MediaError('subtitle_login_required')
    return tracks


def _choices(info):
    """Keep upstream language priorities, including a labelled first-track fallback."""
    from app.core.subtitles import _orig_lang, _zh_sub, pick_subtitles
    tracks = dict(manual={}, automatic={}, translated={})
    for group in ('subtitles', 'automatic_captions'):
        for key, formats in (info.get(group) or {}).items():
            if not isinstance(key, str) or not isinstance(formats, list):
                continue
            formats = [f for f in formats if isinstance(f, dict)]
            if not formats:
                continue
            # Different encodings of one track are alternatives. Prefer a text
            # representation to a segmented manifest or a player JSON format.
            fmt = next((f for ext in ('srt', 'vtt') for f in reversed(formats)
                        if f.get('ext') == ext), formats[-1])
            code = key.replace('_', '-')
            automatic = group == 'automatic_captions' or code.lower().startswith('ai-')
            lang = re.sub(r'(?i)^ai-|-orig$', '', code)
            if not re.fullmatch('[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8}){0,2}', lang):
                continue  # Excludes danmaku, live_chat and unsafe file components.
            query = parse_qs(str(fmt.get('url') or '').partition('?')[2].partition('#')[0])
            kind = 'automatic' if automatic else 'manual'
            if 'tlang' in query or fmt.get('translated'):
                kind = 'translated'
            key = lang.lower()
            if kind != 'manual' and code.lower().endswith('-orig'):
                key += '-orig'
            tracks[kind].setdefault(key, (dict(language=lang, kind=kind), fmt))

    # Preserve Mac labels and manual > automatic > translation, including plain zh.
    # Let the shared picker handle exact, regional and -orig language preferences.
    subs = tracks['manual'].copy()
    original = _orig_lang(info)
    for pool in tracks.values():
        languages = [k.removesuffix('-orig') for k in pool]
        zh = _zh_sub(languages) or next((k for k in languages if k.startswith('zh-')), None)
        if zh:
            subs['zh'] = pool.get(zh + '-orig') or pool[zh]
            break
    for pool in (tracks['automatic'], tracks['translated']):
        auto = {k: v for k, v in pool.items() if k.partition('-')[0] == original}
        if auto:
            auto.setdefault(original, next(iter(auto.values())))  # e.g. en-US for en
            break
    if not subs and not auto:
        subs = tracks['automatic'] or tracks['translated']  # first-track fallback
    human, autos = pick_subtitles(dict(info, subtitles=subs, automatic_captions=auto))

    seen = set()
    for label, fmt in [subs[k] for k in human] + [auto[k] for k in autos]:
        source = (fmt.get('url'), fmt.get('data'))
        if source not in seen:
            seen.add(source)
            yield label, fmt


def _read(task, label, track):
    # This label is also returned on network and conversion failures.
    if task.network.access:
        try:
            task.network.access.guard(label)
        except MediaError as exc:
            # Never echo a label that the current grant could not validate.
            return dict(status='failed', code=exc.code), None
    try:
        if 'data' in track:
            raw = track['data'].encode()
        else:
            raw = media_requests.fetch_bytes(track['url'], task.network, _LIMIT, report_access=True)
            if raw is None:
                return dict(label, status='failed', code='fetch_failed'), None
        if track.get('ext') == 'bili-json':
            from yt_dlp.extractor.bilibili import BilibiliBaseIE
            captions = json.loads(raw)
            # json2srt stringifies non-text values, including JSON null.
            for cue in captions['body']:
                content = cue['content']
                if not isinstance(content, str) or not content.strip():
                    raise ValueError
            raw = BilibiliBaseIE().json2srt(captions).encode()
        data = _srt(raw)
        # Inline tracks, JSON and entity decoding can reconstruct text which
        # was absent from the raw network bytes. Check the actual output too.
        if task.network.access:
            task.network.access.guard(data, label)
        return label, data
    except MediaError as exc:
        return dict(label, status='failed', code=exc.code), None
    except Exception:
        return dict(label, status='failed', code='invalid_subtitle'), None


def prepare(task):
    """Fetch before committing the video. Only non-sensitive labels leave this module."""
    try:
        results = []
        info = task.video.info
        index = (info.get('subtitles') or {}).get('bili-cc')
        if index and 'cid' in index[0]:
            info = dict(info, subtitles=_bilibili(index[0], task))
        for label, track in _choices(info):
            if task._stop:
                break
            results.append(_read(task, label, track))
        return results or [(dict(status='missing'), None)]
    except MediaError as exc:
        return [(dict(status='failed', code=exc.code), None)]
    except Exception:
        return [(dict(status='failed', code='invalid_subtitle'), None)]


def deliver(task, video, index, label, data):
    # Keep each published handle alive alongside the video's until the last
    # sidecar writer stops. A subsequent save can race a move of the first.
    if data is None:
        return label, None
    storage = None
    try:
        storage = Storage(video.parent, task.jobs.library.root)
        if identity(storage.dest) != task.job['owner']:
            raise MediaError('unsafe_destination')
        name = f"{video.stem}.{label['language']}.srt"
        path = storage.folder / 'captions.srt'
        with os.fdopen(storage.create(path), 'wb') as out:
            out.write(data)

        def validate(fd):
            if os.pread(fd, len(data) + 1, 0) != data:
                raise MediaError('content_changed')

        def record(target, fd, digest):
            intent = publication(storage.dest, target, fd, digest, label)
            task.jobs.intent(task.job, intent, subtitle_index=index)

        storage.publish(path, name, validate, record)
        return label, storage
    except Exception:
        if storage and storage.attempted:
            return dict(label, status='unknown', code='unknown_outcome'), None
        return dict(label, status='failed', code='save_failed'), None
    finally:
        if storage:
            task.files.storage.resources.callback(storage.close)
            if not storage.cleanup():
                task.files.failure = 'ownership_changed'


def receipt(label, storage):
    if storage is None:
        return label
    try:
        return dict(label, **storage.receipt())
    except MediaError:
        return dict(label, status='unknown', code='unknown_outcome')
