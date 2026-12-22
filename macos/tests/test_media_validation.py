"""Use synthetic, local media to verify the descriptor-level delivery gate."""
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

    def test_daily_check_only_needs_the_probe(self):
        from pathlib import Path
        fd = self.media()
        tools = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tools / 'ffprobe').symlink_to(TOOLS / 'ffprobe')
        with patch('macos.engine.media_validation.TOOLS', tools):
            validate_media(fd, container='mp4', tracks=('video', 'audio'), duration=2)

    def test_only_known_failure_details_leave_the_validator(self):
        fd = self.media()
        self.assertEqual(failure_detail(self.rejected(fd, size=1)), 'changed')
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

    def test_required_audio_can_start_late_but_cannot_be_empty(self):
        empty = self.media('-af', 'aselect=0', container='matroska')
        self.rejected(empty, container='mkv')
        late = self.media('-vf', 'fps=300', '-af', 'asetpts=PTS+2/TB', container='matroska')
        validate_media(late, container='mkv', tracks=('video', 'audio'))

    def test_strict_decode_includes_second_audio(self):
        fd = self.media('-map', '0:v', '-map', '1:a', '-map', '1:a')
        validate_media(fd, container='mp4', tracks=('video', 'audio'))

        def decode():
            # Full decode belongs to the regression suite, outside the daily probe.
            os.lseek(fd, 0, os.SEEK_SET)
            return subprocess.run([TOOLS / 'ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                                   '-protocol_whitelist', 'fd', '-i', 'fd:', '-map', '0:v', '-map', '0:a',
                                   '-f', 'null', '-'], stdin=fd, capture_output=True, timeout=10)

        decode().check_returncode()
        os.lseek(fd, 0, os.SEEK_SET)
        packets = json.loads(subprocess.check_output([
            TOOLS / 'ffprobe', '-v', 'error', '-select_streams', 'a:1', '-show_packets',
            '-show_entries', 'packet=pos,size', '-of', 'json', '-i', 'fd:'], stdin=fd, timeout=5))
        packet = packets['packets'][20]
        os.pwrite(fd, bytes(int(packet['size'])), int(packet['pos']))
        self.assertNotEqual(decode().returncode, 0)

    def test_source_duration_is_only_a_probe_hint(self):
        # Advertised duration and a sibling track's end cannot prove a cut.
        for fd in (self.media(), self.media('-af', 'atrim=duration=1')):
            for advertised in (1, 2, 3):
                validate_media(fd, container='mp4', tracks=('video', 'audio'), duration=advertised)

    def test_cancellation_reaps_blocked_probe(self):
        from pathlib import Path
        import shlex
        fd = self.media()
        offset = os.lseek(fd, 7, os.SEEK_SET)
        tools = Path(self.enterContext(tempfile.TemporaryDirectory()))
        helper = tools / 'ffprobe'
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
        os.lseek(fd, 27, os.SEEK_SET)
        validate_media(fd, container='mp4', tracks=('video', 'audio'), size=size)
        self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 27)
        self.assertEqual(os.pread(fd, size, 0), original)
        self.rejected(fd, size=size - 1)
        os.pwrite(fd, bytes(512), 0)
        self.rejected(fd, size=size)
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

    def test_normal_track_tails_are_not_rejected(self):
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
                    validate_media(stream.fileno(), container='mov', tracks=('audio', 'video'), duration=2)

    def test_readable_header_with_truncated_tail(self):
        fd = self.media('-movflags', '+frag_keyframe+empty_moov')
        os.ftruncate(fd, os.fstat(fd).st_size - 3000)
        os.lseek(fd, 0, os.SEEK_SET)
        probe = subprocess.check_output([
            TOOLS / 'ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type',
            '-of', 'json', '-i', 'fd:'], stdin=fd, timeout=5)
        self.assertEqual([s['codec_type'] for s in json.loads(probe)['streams']], ['video', 'audio'])
        self.rejected(fd, duration=2)
