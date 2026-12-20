"""Convert selected in-memory or HTTP captions, then publish beside verified video."""
import html
import os
import re

from macos.engine import media_requests
from macos.engine.media_core import MediaError
from macos.engine.media_library import identity
from macos.engine.media_storage import Storage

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


def prepare(task):
    """Fetch before committing the video. Only non-sensitive labels leave this module."""
    from app.core import pick_subtitles
    label = {}
    info = task.video.info
    try:
        human, _ = pick_subtitles(info)
        if not human:
            return [(dict(status='missing'), None)]
        lang = human[0]
        if not re.fullmatch('[a-zA-Z]{2,3}(?:[_-][a-zA-Z0-9]{2,8}){0,2}', lang):
            raise ValueError
        label = dict(language=lang.replace('_', '-'), kind='manual')
        track = info['subtitles'][lang][-1]
        if 'data' in track:
            raw = track['data'].encode()
        else:
            raw = media_requests.fetch_bytes(track['url'], task.network, _LIMIT)
            if raw is None:
                return [(dict(label, status='failed', code='fetch_failed'), None)]
        return [(label, _srt(raw))]
    except Exception:
        return [(dict(label, status='failed', code='invalid_subtitle'), None)]


def deliver(task, video, label, data):
    if data is None:
        return label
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

        storage.publish(path, name, validate)
        return dict(label, **storage.receipt())
    except Exception:
        if storage and storage.attempted:
            return dict(label, status='unknown', code='unknown_outcome')
        return dict(label, status='failed', code='save_failed')
    finally:
        if storage:
            storage.cleanup()
            storage.close()
