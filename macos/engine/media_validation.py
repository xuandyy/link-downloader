"""Verify one completed media descriptor without reopening its pathname."""
import json
import math
import os
import select
import stat
import subprocess

from macos.engine.media_core import MediaError, TOOLS
from macos.engine.media_process import ManagedTool

# The managed FFmpeg pair supports seekable fd: input. Permit no secondary
# network/file protocols even if the candidate itself describes other inputs.
_INPUT = ('-protocol_whitelist', 'fd', '-i', 'fd:')


def failure_detail(exc):
    """Map engine errors to public hints without forwarding tool or network text."""
    if exc.code == 'invalid_media':
        reason = exc.details.get('reason')
        if reason in ('ffmpeg', 'ffprobe'):
            return 'decode'
        if reason in ('size', 'digest', 'changed'):
            return 'changed'
    if exc.code in ('incomplete_media', 'short_range', 'invalid_response', 'range_gap', 'entity_changed'):
        return 'transfer'
    if exc.code in ('content_changed', 'ownership_changed', 'short_read'):
        return 'changed'
    if exc.code == 'unknown_outcome':
        return 'unknown'
    return None


def _check_cancelled(cancelled):
    if cancelled():
        raise MediaError('cancelled')


def _probe(fd, duration, cancelled, only=None):
    # Read a bounded packet sample, not every decoded frame. For seekable
    # indexed media, sample the final keyframe group to catch a missing tail.
    intervals = '%+#512'
    if only:
        intervals = '%+#1'
    elif isinstance(duration, (float, int)) and math.isfinite(duration) and duration > 0:
        intervals += f',{duration:f}%+#512'
    args = [TOOLS / 'ffprobe', '-v', 'error', *_INPUT, '-count_packets',
            '-read_intervals', intervals, '-show_entries',
            'format=format_name:stream=codec_type,codec_name,nb_read_packets'
            ':stream_disposition=attached_pic', '-of', 'json']
    if only:
        args += ['-select_streams', 'a' if only == 'audio' else 'V']
    _check_cancelled(cancelled)
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        # ffprobe can report "partial file" on stderr and still exit zero.
        # An error in the JSON stream invalidates the probe without logging it.
        proc = ManagedTool(args, stdin=fd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as exc:
        raise MediaError('missing_tool', tool='ffprobe') from exc
    with proc:
        try:
            data = bytearray()
            while True:
                _check_cancelled(cancelled)
                if not select.select([proc.stdout], [], [], .1)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > 1_048_576:
                    raise MediaError('invalid_media', reason='oversized_metadata')
            while proc.poll() is None:
                _check_cancelled(cancelled)
                try:
                    proc.wait(.1)
                except subprocess.TimeoutExpired:
                    pass
            _check_cancelled(cancelled)
            if proc.returncode:
                raise MediaError('invalid_media', reason='ffprobe')
            try:
                return json.loads(data)
            except ValueError as exc:
                raise MediaError('invalid_media', reason='ffprobe') from exc
        finally:
            if proc.poll() is None:
                proc.kill()


def _streams(metadata, container, tracks):
    names = metadata['format']['format_name'].split(',')
    ext = container.lower().lstrip('.')
    expected = {'mkv': 'matroska', 'mka': 'matroska', 'm4v': 'mp4', 'ts': 'mpegts',
                'm2ts': 'mpegts', 'opus': 'ogg', 'oga': 'ogg'}
    if expected.get(ext, ext) not in names:
        raise MediaError('invalid_media', reason='container')
    streams = [stream for stream in metadata.get('streams', [])
               if stream['codec_type'] in ('video', 'audio')
               and not stream.get('disposition', {}).get('attached_pic')]
    present = {stream['codec_type'] for stream in streams}
    required = {track for track in tracks if not track.endswith('?')}
    allowed = {track.removesuffix('?') for track in tracks}
    if (not present or not required <= present <= allowed
            or any(not stream.get('codec_name') for stream in streams)):
        raise MediaError('invalid_media', reason='tracks')
    return required - {s['codec_type'] for s in streams if int(s.get('nb_read_packets', 0)) > 0}


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def validate_media(fd, *, container, tracks, duration=None, size=None,
                   cancelled=lambda: False):
    """Inspect the finished descriptor. Transfer integrity belongs to its writer."""
    candidate = os.fstat(fd)
    if not stat.S_ISREG(candidate.st_mode) or candidate.st_size == 0 or size not in (None, candidate.st_size):
        raise MediaError('invalid_media', reason='size')
    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        metadata = _probe(fd, duration, cancelled)
        for kind in _streams(metadata, container, tracks):
            # A late track may be outside both samples. Look for its first packet.
            if _streams(_probe(fd, None, cancelled, only=kind), container, (kind,)):
                raise MediaError('invalid_media', reason='tracks')
        _check_cancelled(cancelled)
        if _stamp(os.fstat(fd)) != _stamp(candidate):
            raise MediaError('invalid_media', reason='changed')
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise MediaError('invalid_media', reason='metadata') from exc
    finally:
        os.lseek(fd, offset, os.SEEK_SET)
