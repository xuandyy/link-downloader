"""Real HLS remux, bounded retries, and missing-fragment terminal information."""
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

from macos.tests import media_samples, test_media_cli


class LengthTest(unittest.TestCase):
    def test_range_refuses_ambiguous_entity(self):
        from email.message import Message
        from unittest.mock import MagicMock
        from macos.engine.media_core import MediaError
        from macos.engine.media_fragments import _read

        fd = MagicMock()
        fd.params = {'vd_cancel': lambda: False, 'mac_vod': MagicMock()}
        response = fd.ydl.urlopen.return_value.__enter__.return_value
        response.status, response.headers = 206, Message()
        response.headers['Content-Range'] = 'bytes 0-2/6'
        response.headers['ETag'] = '"first"'
        response.headers['ETag'] = '"second"'
        response.read.return_value = b'abc'
        with self.assertRaisesRegex(MediaError, 'entity_changed'):
            _read(fd, {}, dict(url='http://127.0.0.1/object.ts', byte_range=dict(start=0, end=3)), {})

    def test_malformed_length(self):
        from unittest.mock import MagicMock
        from macos.engine.media_core import MediaError
        from macos.engine.media_fragments import _read

        fd = MagicMock()
        fd.params = {'vd_cancel': lambda: False, 'mac_vod': MagicMock()}
        response = fd.ydl.urlopen.return_value.__enter__.return_value
        response.status = 200
        response.headers = {'Content-Length': 'bad'}
        response.read.return_value = b'abc'
        with self.assertRaisesRegex(MediaError, 'invalid_fragment'):
            _read(fd, {}, {'url': 'http://127.0.0.1/clip.ts'}, {})


class FragmentTest(unittest.TestCase):
    def setUp(self):
        self.client = c = test_media_cli.CLITest()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.samples = s = c.samples()
        subprocess.run([
            test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=6',
            '-f', 'lavfi', '-i', 'sine=duration=6', '-c:v', 'libx264', '-g', '10',
            '-c:a', 'aac', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod', 'sample.m3u8'
        ], cwd=s.root, check=True, timeout=15)
        self.item, = c.parse(s.url('sample.m3u8'))
        self.out = c.home / 'out'
        self.out.mkdir()

    def route(self, callback):
        handler = media_samples._Handler
        get = handler.do_GET

        def serve(request):
            code = callback(request.path)
            if code:
                request.send_response(code)
                request.send_header('Content-Length', '0')
                request.end_headers()
            else:
                get(request)

        self.enterContext(patch.object(handler, 'do_GET', serve))

    def run_task(self):
        return self.wait_task(self.client.download(self.item, self.out))

    def wait_task(self, task):
        deadline = time.monotonic() + 20
        while True:
            last = self.client.receive(timeout=deadline - time.monotonic())
            self.assertEqual(last['taskId'], task)
            if last['status'] != 'progress':
                return last

    def check_movie(self, event):
        self.assertEqual(event['status'], 'delivered', event)
        target = Path(event['path'])
        self.assertEqual(list(self.out.iterdir()), [target])
        subprocess.run([test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                        '-i', target, '-map', '0:v', '-map', '0:a', '-f', 'null', '-'],
                       check=True, timeout=10)

    def test_remux(self):
        result = self.run_task()
        self.check_movie(result)
        self.assertNotIn('missingFragments', result)

    def test_malformed_content_length(self):
        send = media_samples._Handler.send_header

        def malformed(request, name, value):
            if request.path == '/sample2.ts' and name.lower() == 'content-length':
                value = 'bad'
            send(request, name, value)

        with patch.object(media_samples._Handler, 'send_header', malformed):
            result = self.run_task()
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))
        self.assertEqual(result['code'], 'incomplete_media')
        self.check_movie(self.run_task())

    def test_missing_middle(self):
        (self.samples.root / 'sample2.ts').unlink()
        result = self.run_task()
        self.check_movie(result)
        self.assertEqual(result['missingFragments'], 1)
        self.assertAlmostEqual(result['missingSeconds'], 1, delta=.25)

    def variable_hls(self, name, *, audio=6, video=6, mapped=False):
        # A 6 s playlist split at 1, 4 and 5 s, with optional fMP4 initialization.
        folder = self.samples.root / name
        folder.mkdir()
        subprocess.run([
            media_samples.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
            f'testsrc2=size=160x90:rate=10:duration={video}', '-f', 'lavfi', '-i',
            f'sine=sample_rate=48000:duration={audio}', '-c:v', 'libx264', '-bf', '0',
            '-g', '120', '-sc_threshold', '0', '-force_key_frames', '1,4,5', '-c:a', 'aac',
            '-f', 'hls', '-hls_segment_type', 'fmp4' if mapped else 'mpegts',
            '-hls_time', '1', '-hls_playlist_type', 'vod', 'sample.m3u8',
        ], cwd=folder, check=True, timeout=12)
        self.item, = self.client.parse(self.samples.url(name + '/sample.m3u8'))
        self.out = self.client.home / name
        self.out.mkdir()
        return folder

    def test_hls_gap_uses_segment_duration(self):
        # The UI estimates by count; actual gaps and track lengths can differ.
        for audio, missing, remaining in ((5.55, 'sample2.ts', 4.55), (6, 'sample1.ts', 3),
                                          (6, 'sample2.ts', 5), (6, 'sample1.m4s', 3)):
            with self.subTest(audio=audio, missing=missing):
                folder = self.variable_hls(f'hls-{audio}-{missing}', audio=audio, mapped=missing.endswith('.m4s'))
                (folder / missing).unlink()
                result = self.run_task()
                self.check_movie(result)
                self.assertEqual(result['missingFragments'], 1)
                self.assertAlmostEqual(result['missingSeconds'], 1.5)
                pcm = subprocess.check_output([
                    media_samples.FFMPEG, '-nostdin', '-v', 'error', '-i', result['path'],
                    '-map', '0:a:0', '-f', 's16le', '-',
                ], timeout=10)
                self.assertAlmostEqual(len(pcm) / (2 * 48000), remaining, delta=.1)

    def test_hls_gap_allows_normal_track_end_difference(self):
        folder = self.variable_hls('different', video=5.1)
        (folder / 'sample1.ts').unlink()
        result = self.run_task()
        self.check_movie(result)
        self.assertEqual(result['missingFragments'], 1)

    def test_hls_gap_does_not_mask_truncated_video(self):
        # The last response ends before its declared byte count. This is
        # a transfer failure even if the middle gap could have been skipped.
        (self.samples.root / 'sample2.ts').unlink()
        send = media_samples._Handler.send_header

        def truncated(request, name, value):
            if request.path == '/sample5.ts' and name.lower() == 'content-length':
                value = str(int(value) + 1)
            send(request, name, value)

        with patch.object(media_samples._Handler, 'send_header', truncated):
            self.assertEqual(self.run_task()['status'], 'failed')
            self.assertFalse(list(self.out.iterdir()))

    def test_hls_gap_reports_missing_with_imprecise_timing(self):
        # Per-fragment timing is ambiguous; the known gap still needs a warning.
        root = self.samples.root
        manifest = (root / 'sample.m3u8').read_text().splitlines()
        index = manifest.index('sample2.ts')
        manifest[index-1], manifest[index] = manifest[index], manifest[index-1]
        (root / 'ambiguous.m3u8').write_text('\n'.join(manifest) + '\n')
        (root / 'sample2.ts').unlink()
        self.item, = self.client.parse(self.samples.url('ambiguous.m3u8'))
        result = self.run_task()
        self.check_movie(result)
        self.assertEqual(result['missingFragments'], 1)
        self.assertAlmostEqual(result['missingSeconds'], 1, delta=.2)

    def test_missing_last(self):
        (self.samples.root / 'sample5.ts').unlink()
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def test_retry_fills_gap(self):
        requests = []

        def retry(path):
            if path == missing:
                requests.append(path)
                if len(requests) <= 2:
                    return 404

        self.route(retry)
        for missing in ('/sample2.ts', '/variable/sample1.ts'):
            with self.subTest(missing=missing):
                if missing.startswith('/variable/'):
                    self.variable_hls('variable')
                requests.clear()
                result = self.run_task()
                self.check_movie(result)
                self.assertEqual(len(requests), 3)
                self.assertNotIn('missingFragments', result)
                self.assertNotIn('missingSeconds', result)

    def test_limited(self):
        self.route(lambda path: 429 if path == '/sample2.ts' else None)
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def test_lost_source_is_not_an_isolated_gap(self):
        # One segment disappears, but the last known good one now fails too.
        seen = set()

        def source(path):
            if path == '/sample2.ts':
                return 404
            if path == '/sample1.ts' and path in seen:
                return 503
            seen.add(path)

        self.route(source)
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def test_too_many_missing(self):
        for idx in range(1, 5):
            (self.samples.root / f'sample{idx}.ts').unlink()
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def prepare_fmp4(self):
        subprocess.run([
            test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error', '-y',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=6',
            '-c:v', 'libx264', '-g', '10', '-f', 'hls', '-hls_segment_type', 'fmp4',
            '-hls_time', '1', '-hls_playlist_type', 'vod', 'mapped.m3u8',
        ], cwd=self.samples.root, check=True, timeout=15)
        self.item, = self.client.parse(self.samples.url('mapped.m3u8'))

    def test_missing_initialization(self):
        self.prepare_fmp4()
        (self.samples.root / 'init.mp4').unlink()
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def test_first_after_initialization(self):
        self.prepare_fmp4()
        (self.samples.root / 'mapped0.m4s').unlink()
        self.assertEqual(self.run_task()['status'], 'failed')
        self.assertFalse(list(self.out.iterdir()))

    def insert_external_segments(self):
        samples = self.samples

        def delayed(path):
            if path == '/sample0.ts':
                samples.blocked.set()
                samples.release.wait(10)

        self.route(delayed)
        task = self.client.download(self.item, self.out)
        self.assertTrue(samples.blocked.wait(5))
        part, = self.client.home.rglob('*.part')
        foreign = [Path(str(part) + '-Frag1'), part.with_suffix('.ytdl')]
        for path in foreign:
            path.write_bytes(b'untouched')
        return task, part, foreign

    def test_success_preserves_external_segments(self):
        task, part, foreign = self.insert_external_segments()
        self.samples.release.set()
        result = self.wait_task(task)
        self.check_movie(result)
        self.assertEqual(result.get('code'), 'ownership_changed')
        self.assertFalse(part.exists())
        for path in foreign:
            self.assertEqual(path.read_bytes(), b'untouched')

    def test_cancel_preserves_external_segments(self):
        task, part, foreign = self.insert_external_segments()
        result = self.client.cancel(task)
        self.samples.release.set()
        self.assertEqual(result.get('code'), 'ownership_changed')
        self.assertFalse(part.exists())
        for path in foreign:
            self.assertEqual(path.read_bytes(), b'untouched')
        self.assertFalse(list(self.out.iterdir()))

    def test_byte_ranges_share_one_entity(self):
        root = self.samples.root
        chunks = [(root / f'sample{i}.ts').read_bytes() for i in range(6)]
        data = b''.join(chunks)
        manifest = ['#EXTM3U', '#EXT-X-VERSION:4', '#EXT-X-TARGETDURATION:1',
                    '#EXT-X-PLAYLIST-TYPE:VOD']
        offset = 0
        for chunk in chunks:
            manifest.extend(['#EXTINF:1.0,', f'#EXT-X-BYTERANGE:{len(chunk)}@{offset}', 'object.ts'])
            offset += len(chunk)
        (root / 'range.m3u8').write_text('\n'.join([*manifest, '#EXT-X-ENDLIST', '']))
        get = media_samples._Handler.do_GET

        def serve(request):
            if request.path != '/object.ts':
                return get(request)
            start, end = map(int, request.headers['Range'][6:].split('-'))
            etag = '"v1"' if start == 0 else later
            requests.append((start, request.headers.get('If-Range')))
            request.send_response(206)
            request.send_header('ETag', etag)
            request.send_header('Content-Type', 'video/mp2t')
            request.send_header('Content-Range', f'bytes {start}-{end}/{len(data)}')
            request.send_header('Content-Length', str(end - start + 1))
            request.end_headers()
            request.wfile.write(data[start:end+1])

        with patch.object(media_samples._Handler, 'do_GET', serve):
            for later in ('"v2"', 'W/"v1"', '"v1"'):
                requests = []
                self.item, = self.client.parse(self.samples.url('range.m3u8'))
                result = self.run_task()
                if later == '"v1"':
                    self.check_movie(result)
                    self.assertIn('"v1"', [tag for _, tag in requests])
                else:
                    self.assertEqual(result['status'], 'failed')
                    self.assertFalse(list(self.out.iterdir()))

    def test_dash_gap_allows_different_track_lengths(self):
        for audio, gap in ((6, 0), (6, 1), (5, 0)):
            with self.subTest(audio=audio, gap=gap):
                folder = self.samples.root / f'dash-{audio}-{gap}'
                folder.mkdir()
                subprocess.run([
                    media_samples.FFMPEG, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=size=160x90:rate=10:duration=6', '-f', 'lavfi', '-i',
                    f'sine=duration={audio}', '-c:v', 'libx264', '-g', '10', '-c:a', 'aac',
                    '-map', '0:v', '-map', '1:a', '-f', 'dash', '-seg_duration', '1',
                    '-adaptation_sets', 'id=0,streams=v id=1,streams=a', 'manifest.mpd',
                ], cwd=folder, check=True, timeout=12)
                (folder / f'chunk-stream{gap}-00003.m4s').unlink()
                self.item, = self.client.parse(self.samples.url(folder.name + '/manifest.mpd'))
                self.out = self.client.home / folder.name
                self.out.mkdir()
                result = self.run_task()
                self.check_movie(result)
                self.assertEqual(result['missingFragments'], 1)
                self.assertAlmostEqual(result['missingSeconds'], 1, delta=.2)
