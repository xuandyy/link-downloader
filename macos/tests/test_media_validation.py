"""Use synthetic, local media to verify the descriptor-level delivery gate."""
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from macos.engine.media_core import MediaError, TOOLS
from macos.engine.media_validation import failure_detail, validate_media


class MediaValidationTest(unittest.TestCase):
    def media(self, *options, container='mp4'):
        stream = self.enterContext(tempfile.TemporaryFile())
        subprocess.run([TOOLS / 'ffmpeg', '-nostdin', '-v', 'error',
                        '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=12:duration=2',
                        '-f', 'lavfi', '-i', 'sine=duration=2', '-c:v', 'libx264', '-c:a', 'aac',
                        *options, '-f', container, 'fd:'], stdout=stream, check=True, timeout=10)
        return stream.fileno()

    def rejected(self, fd, *, container='mp4', tracks=('video', 'audio'), code='invalid_media', **params):
        with self.assertRaises(MediaError) as error:
            validate_media(fd, container=container, tracks=tracks, **params)
        self.assertEqual(error.exception.code, code)
        return error.exception

    def test_progress_uses_slowest_track_and_limits_frequency(self):
        fd = self.media()
        reports = []
        now = 0

        def tick():
            nonlocal now
            now += .02
            return now

        # No extractor duration. The MP4 header still provides a usable estimate.
        with patch('macos.engine.media_validation.monotonic', tick):
            validate_media(fd, container='mp4', tracks=('video', 'audio'),
                           progress=lambda value: reports.append((now, value)))
        self.assertGreater(len(reports), 1)
        fractions = [value for _, value in reports]
        self.assertTrue(all(0 < value < 1 for value in fractions))
        self.assertEqual(fractions, sorted(set(fractions)))
        for (before, _), (after, _) in zip(reports, reports[1:]):
            self.assertGreaterEqual(after - before, .25)

    def test_progress_withdrawn_on_timestamp_jump(self):
        fd = self.media()
        reports = []

        def run(tool, fd, args, cancelled, parse=None):
            if tool == 'ffprobe':
                return json.dumps({'format': {'format_name': 'mp4'},
                                   'streams': [dict(index=i, codec_type='video', avg_frame_rate='4')
                                               for i in range(2)]})
            for line in [b'0 0 100', b'0 0.25 100', b'1 0 100', b'0 0.50 100',
                         b'0 1.75 100', b'1 1.75 100']:
                parse(line)

        with patch('macos.engine.media_validation._run', run), patch(
                'macos.engine.media_validation.monotonic', side_effect=range(100)):
            for duration in (None, 2):
                reports.clear()
                validate_media(fd, container='mp4', tracks=('video',), duration=duration,
                               progress=reports.append)
                self.assertEqual(reports, [.125, None] if duration else [])

    def test_only_known_failure_details_leave_the_validator(self):
        fd = self.media()
        self.assertEqual(failure_detail(self.rejected(fd, duration=3)), 'duration')
        self.assertEqual(failure_detail(self.rejected(fd, sha256='0' * 64)), 'changed')
        self.assertEqual(failure_detail(MediaError('content_changed')), 'changed')
        self.assertEqual(failure_detail(MediaError('unknown_outcome')), 'unknown')
        self.assertEqual(failure_detail(MediaError('incomplete_media')), 'transfer')
        self.assertIsNone(failure_detail(MediaError('invalid_media', reason='private details')))
        self.assertIsNone(failure_detail(MediaError('private details')))

    def test_rejects_text_and_empty_file(self):
        with tempfile.TemporaryFile() as stream:
            self.rejected(stream.fileno())
            os.write(stream.fileno(), b'not a movie\n' * 8000)
            self.rejected(stream.fileno())
        fd = self.media()
        validate_media(fd, container='mp4', tracks=('video', 'audio'))

    def test_container_and_selected_tracks(self):
        av = self.media()
        audio = self.media('-vn')
        video = self.media('-an')
        self.rejected(av, container='webm')
        self.rejected(av, tracks=('audio',))
        self.rejected(audio)
        self.rejected(video)
        validate_media(audio, container='m4a', tracks=('audio',))
        validate_media(video, container='mp4', tracks=('video', 'audio?'))
        validate_media(av, container='mp4', tracks=('video', 'audio?'))

    def test_strict_decode_includes_second_audio(self):
        fd = self.media('-map', '0:v', '-map', '1:a', '-map', '1:a')
        validate_media(fd, container='mp4', tracks=('video', 'audio'))
        os.lseek(fd, 0, os.SEEK_SET)
        packets = json.loads(subprocess.check_output([
            TOOLS / 'ffprobe', '-v', 'error', '-select_streams', 'a:1', '-show_packets',
            '-show_entries', 'packet=pos,size', '-of', 'json', '-i', 'fd:'], stdin=fd, timeout=5))
        packet = packets['packets'][20]
        os.pwrite(fd, bytes(int(packet['size'])), int(packet['pos']))
        self.assertEqual(failure_detail(self.rejected(fd)), 'decode')

    def test_time_range_requires_each_track_after_accounting_for_gaps(self):
        full = self.media()
        validate_media(full, container='mp4', tracks=('video', 'audio'), duration=2)
        self.rejected(full, duration=3)
        validate_media(full, container='mp4', tracks=('video', 'audio'), duration=3, missing_seconds=1)
        self.rejected(full, duration=3.5, missing_seconds=1)
        self.rejected(full, duration=1)
        short_audio = self.media('-af', 'atrim=duration=1')
        self.rejected(short_audio, duration=2)
        self.rejected(short_audio, duration=3, missing_seconds=1)

    def test_cancellation_reaps_blocked_decoder(self):
        from pathlib import Path
        import shlex
        fd = self.media()
        offset = os.lseek(fd, 7, os.SEEK_SET)
        tools = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tools / 'ffprobe').symlink_to(TOOLS / 'ffprobe')
        helper = tools / 'ffmpeg'
        marker = tools / 'running'
        helper.write_text(f"#!/bin/sh\necho $$ > {shlex.quote(str(marker))}\nexec /bin/sleep 2\n")
        helper.chmod(0o700)
        with patch('macos.engine.media_validation.TOOLS', tools):
            self.rejected(fd, code='cancelled', cancelled=lambda: marker.exists() and marker.stat().st_size > 0)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(marker.read_text()), 0)
        self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), offset)

    def test_input_integrity_and_offset(self):
        fd = self.media()
        size = os.fstat(fd).st_size
        original = os.pread(fd, size, 0)
        digest = hashlib.sha256(original).hexdigest()
        os.lseek(fd, 27, os.SEEK_SET)
        validate_media(fd, container='mp4', tracks=('video', 'audio'), size=size, sha256=digest)
        self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 27)
        self.assertEqual(os.pread(fd, size, 0), original)
        self.rejected(fd, size=size - 1)
        # A different file may also decode, so verify the transfer digest independently.
        self.rejected(fd, sha256='0' * 64)
        os.pwrite(fd, bytes(512), 0)
        self.rejected(fd, size=size, sha256=digest)
        self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 27)

    def test_changed_during_validation(self):
        fd = self.media()
        changed = False

        def cancel_check():
            nonlocal changed
            if not changed:
                os.pwrite(fd, b'\0\0\0\x08free', os.fstat(fd).st_size)
                changed = True
            return False

        self.rejected(fd, cancelled=cancel_check)
        self.assertTrue(changed)

    def test_duration_header_cannot_hide_missing_audio(self):
        fd = self.media('-af', "aselect='not(between(t,0.4,1.2))'")
        self.rejected(fd, duration=2)
        self.rejected(fd, duration=2, missing_seconds=.2)
        validate_media(fd, container='mp4', tracks=('video', 'audio'), duration=2, missing_seconds=.8)

    def test_short_video_gap_does_not_extend_tail_tolerance(self):
        # At 12 fps the skipped interval is only 1/6 s. Four additional
        # missing frames at the end exceed the total 0.25 s tolerance.
        fd = self.media('-vf', "select='not(between(n,6,7))*lt(n,20)'",
                        '-fps_mode', 'passthrough', '-bf', '0')
        self.rejected(fd, duration=2, missing_seconds={'video': 2 / 12})

    def test_held_frame_is_not_a_second_missing_segment(self):
        # A variable-rate shot holds one frame, followed by a 0.5 s gap.
        fd = self.media('-vf', "select='not(between(n,1,5)+between(n,12,17))'",
                        '-fps_mode', 'passthrough', '-bf', '0')
        validate_media(fd, container='mp4', tracks=('video', 'audio'),
                       duration=2, missing_seconds={'video': .5})

    def test_authored_tail_and_equal_trim_require_independent_evidence(self):
        # A 250 fps clock represents a 388 ms video tail exactly. PCM avoids
        # encoder padding when comparing a 400 ms audio tail.
        for track, length in (('audio', 1.6), ('video', 1.612)):
            for trimmed in (False, True):
                with self.subTest(track=track, trimmed=trimmed), tempfile.TemporaryFile() as stream:
                    audio = length if track == 'audio' and not trimmed else 2
                    video = length if track == 'video' and not trimmed else 2
                    options = ['-af', f'atrim=duration={length}'] if track == 'audio' else [
                        '-vf', f'trim=duration={length}']
                    subprocess.run([
                        TOOLS / 'ffmpeg', '-nostdin', '-v', 'error',
                        '-f', 'lavfi', '-i', f'testsrc2=size=64x48:rate=250:duration={video}',
                        '-f', 'lavfi', '-i', f'sine=duration={audio}',
                        *(options if trimmed else []), '-c:a', 'pcm_s16le',
                        '-c:v', 'libx264', '-threads', '1', '-f', 'mov', 'fd:'],
                        stdout=stream, check=True, timeout=10)
                    stream.seek(0)
                    observed = json.loads(subprocess.check_output([
                        TOOLS / 'ffprobe', '-v', 'error', '-show_entries',
                        'stream=codec_type,duration', '-of', 'json', '-i', 'fd:'], stdin=stream, timeout=5))
                    times = {item['codec_type']: float(item['duration']) for item in observed['streams']}
                    self.assertEqual(times[track], length)
                    self.assertEqual(max(times.values()), 2)
                    error = self.rejected(stream.fileno(), container='mov', duration=2)
                    self.assertEqual(error.details['reason'], 'duration')

    def test_readable_header_with_truncated_tail(self):
        fd = self.media('-movflags', '+frag_keyframe+empty_moov')
        os.ftruncate(fd, os.fstat(fd).st_size - 3000)
        os.lseek(fd, 0, os.SEEK_SET)
        probe = subprocess.check_output([
            TOOLS / 'ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type',
            '-of', 'json', '-i', 'fd:'], stdin=fd, timeout=5)
        self.assertEqual([s['codec_type'] for s in json.loads(probe)['streams']], ['video', 'audio'])
        self.rejected(fd, duration=2)
