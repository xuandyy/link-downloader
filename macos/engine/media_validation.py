"""Verify one completed media descriptor without reopening its pathname."""
from fractions import Fraction
import hashlib
import json
import math
import os
import select
import stat
import subprocess
from time import monotonic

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
        if reason in ('duration', 'start'):
            return 'duration'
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


def _run(tool, fd, args, cancelled, parse=None):
    _check_cancelled(cancelled)
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        proc = ManagedTool([TOOLS / tool, '-v', 'error', *args], stdin=fd, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise MediaError('missing_tool', tool=tool) from exc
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
                if parse:
                    *lines, remainder = data.split(b'\n')
                    for line in lines:
                        parse(line)
                    data = remainder
                if len(data) > 1_048_576:
                    raise MediaError('invalid_media', reason='oversized_metadata')
            while proc.poll() is None:
                _check_cancelled(cancelled)
                try:
                    proc.wait(.1)
                except subprocess.TimeoutExpired:
                    pass
            _check_cancelled(cancelled)
            if proc.returncode or (parse and data):
                raise MediaError('invalid_media', reason=tool)
            return data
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
    if not present or not required <= present <= allowed:
        raise MediaError('invalid_media', reason='tracks')
    return streams


class _TimeRange:
    """Record decoded output timestamps without retaining per-frame data."""

    tolerance = .25

    def __init__(self, stream, missing_seconds):
        self.start, self.end = math.inf, -math.inf
        self.missing_seconds = missing_seconds
        self.audio = stream['codec_type'] == 'audio'
        self.decoded_audio = 0
        self.video_gaps = 0
        if self.audio:
            # The null muxer receives uncompressed signed 16-bit samples.
            self.byte_rate = 2 * int(stream['channels']) * int(stream['sample_rate'])
        else:
            rate = stream.get('avg_frame_rate')
            # A preserved gap lowers the average rate without lengthening frames.
            if missing_seconds and stream.get('r_frame_rate') not in (None, '0/0'):
                rate = stream['r_frame_rate']
            self.frame_duration = float(1 / Fraction(rate)) if rate and rate != '0/0' else 0

    def add(self, pts, size):
        if self.audio:
            length = size / self.byte_rate
            self.decoded_audio += length
        else:
            length = self.frame_duration
            # Remuxing may preserve or close a skipped segment's timestamp
            # jump. A preserved hole must not also excuse a shortened tail.
            if self.missing_seconds and math.isfinite(self.end) and pts - self.end > length / 2:
                self.video_gaps += pts - self.end
        self.start = min(self.start, pts)
        self.end = max(self.end, pts + length)

    def verify(self, expected):
        # Allow short encoder delay and rounding. The gap budget comes only
        # from verified missing fragments, never from the candidate itself.
        if not math.isfinite(expected) or not 0 <= self.missing_seconds < expected:
            raise MediaError('invalid_media', reason='duration')
        if not math.isfinite(self.start) or abs(self.start) > self.tolerance:
            raise MediaError('invalid_media', reason='start')
        minimum = expected - self.missing_seconds - self.tolerance
        # A variable frame rate can also leave long intervals. Only debit
        # the confirmed segment allowance, never all pauses in the picture.
        covered = self.decoded_audio if self.audio else self.end - min(self.video_gaps, self.missing_seconds)
        if not minimum <= self.end <= expected + self.tolerance or covered < minimum:
            raise MediaError('invalid_media', reason='duration')


class _DecodeProgress:
    """Estimate decoded time only while every track has a continuous clock."""

    def __init__(self, ranges, duration, header, report):
        self.ranges = ranges
        self.report = report
        self.last = 0
        self.next_report = monotonic() + .25
        try:
            self.total = float(duration or header)
            if (not math.isfinite(self.total) or self.total <= 0
                    or header is not None and not abs(float(header) - self.total) <= _TimeRange.tolerance
                    or any(span.missing_seconds for span in ranges)):
                self.report = None
        except (TypeError, ValueError, OverflowError):
            self.report = None

    def update(self, span, pts, previous_end):
        if self.report is None:
            return
        previous = previous_end if math.isfinite(previous_end) else 0
        if (not math.isfinite(pts) or abs(pts - previous) > span.tolerance
                or span.end <= previous_end or span.end > self.total + span.tolerance):
            if self.last:
                self.report(None)
            self.report = None
            return
        now = monotonic()
        if now >= self.next_report:
            fraction = min(item.end for item in self.ranges) / self.total
            if self.last < fraction < 1:
                self.report(fraction)
                self.last = fraction
                self.next_report = now + .25


def _verify_hash(fd, size, expected, cancelled):
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        _check_cancelled(cancelled)
        chunk = os.pread(fd, min(1 << 20, size - offset), offset)
        if not chunk:
            raise MediaError('invalid_media', reason='size')
        digest.update(chunk)
        offset += len(chunk)
    if digest.hexdigest() != expected:
        raise MediaError('invalid_media', reason='digest')


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def validate_media(fd, *, container, tracks, duration=None, missing_seconds=0, size=None, sha256=None,
                   cancelled=lambda: False, progress=None):
    """Check a completed descriptor and restore its position.

    Pass the intended final container extension and required stream types.
    An explicitly optional type (e.g. audio?) still undergoes strict decoding.
    Progress estimates are optional. None withdraws a previous estimate.
    The caller verifies fragment identity, any missing interval and publication.
    """
    candidate = os.fstat(fd)
    if not stat.S_ISREG(candidate.st_mode) or candidate.st_size == 0 or size not in (None, candidate.st_size):
        raise MediaError('invalid_media', reason='size')
    offset = os.lseek(fd, 0, os.SEEK_CUR)
    try:
        metadata = json.loads(_run('ffprobe', fd, [
            *_INPUT, '-show_entries',
            'format=format_name,duration:stream=index,codec_type,avg_frame_rate,r_frame_rate,sample_rate,channels'
            ':stream_disposition=attached_pic', '-of', 'json'], cancelled))
        streams = _streams(metadata, container, tracks)
        mapping = [arg for stream in streams for arg in ('-map', f"0:{stream['index']}")]
        ranges = []
        for stream in streams:
            allowance = (missing_seconds.get(stream['codec_type'], 0)
                         if isinstance(missing_seconds, dict) else missing_seconds)
            ranges.append(_TimeRange(stream, allowance))

        clock = _DecodeProgress(ranges, duration, metadata['format'].get('duration'), progress)

        # Read the muxer's serial reports. Per-encoder reports can interleave
        # partial lines when audio and video are processed concurrently.
        def packet(line):
            index, seconds, size_bytes = line.split()
            span, pts = ranges[int(index)], float(seconds)
            previous_end = span.end
            span.add(pts, int(size_bytes))
            clock.update(span, pts, previous_end)

        _run('ffmpeg', fd, [
            '-nostdin', '-xerror', '-err_detect', 'explode', '-max_error_rate', '0',
            '-abort_on', 'empty_output_stream', *_INPUT, *mapping, '-fps_mode', 'passthrough',
            '-c:a', 'pcm_s16le', '-stats_mux_pre', 'pipe:1', '-stats_mux_pre_fmt', '{sidx} {t} {size}',
            '-f', 'null', '-'],
            cancelled, parse=packet)
        expected = duration or metadata['format'].get('duration') or max(span.end for span in ranges)
        for span in ranges:
            span.verify(float(expected))
        if sha256 is not None:
            _verify_hash(fd, candidate.st_size, sha256, cancelled)
        _check_cancelled(cancelled)
        if _stamp(os.fstat(fd)) != _stamp(candidate):
            raise MediaError('invalid_media', reason='changed')
    except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError) as exc:
        raise MediaError('invalid_media', reason='metadata') from exc
    finally:
        os.lseek(fd, offset, os.SEEK_SET)
