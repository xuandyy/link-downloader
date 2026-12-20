"""Exercise advertised choices and actual requests through Swift and Python."""
import json
import subprocess
import unittest

from macos.tests import test_media_cli


class DisplayTest(unittest.TestCase):
    def test_single_format(self):
        from types import SimpleNamespace
        from macos.engine.media_core import _display

        video = SimpleNamespace(info=dict(vcodec='h264', tbr=512), title='clip',
                                platform=None, uploader=None, duration=10)
        option = SimpleNamespace(streams=[('one',)], kind='video', label='MP4', size=None)
        for formats in (None, [], [{'format_id': 'other'}]):
            if formats is not None:
                video.info['formats'] = formats
            item, = _display(video, 'r1', {'f1': option})['formats']
            self.assertEqual((item['codec'], item['bitrate']), ('h264', 512))


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.client = test_media_cli.CLITest()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()
        self.samples = self.client.samples()
        self.out = self.client.home / '成品 目录'
        self.out.mkdir()

    def test_dash_audio_then_video(self):
        client = self.client
        item, = client.parse(self.samples.dash())
        audio, = [o for o in item['formats'] if '仅音频' in o['label']]
        for choice, tracks in [(audio, ['audio']), (item['formats'][0], ['audio', 'video'])]:
            task = client.download(dict(item, formats=[choice]), self.out)
            path = client.completed(task)
            data = json.loads(subprocess.check_output([
                test_media_cli.ROOT / 'ffmpeg/ffprobe', '-v', 'error', '-of', 'json',
                '-show_streams', '-show_format', path], timeout=10))
            self.assertCountEqual([s['codec_type'] for s in data['streams']], tracks)
            self.assertAlmostEqual(float(data['format']['duration']), 2, delta=.2)
            subprocess.run([test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-v', 'error', '-xerror',
                            '-nostdin', '-i', path, '-map', '0', '-f', 'null', '-'],
                           check=True, timeout=10)
        self.assertEqual(len(list(self.out.iterdir())), 2)

    def test_nested_credentials_and_redirect(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        seen = []
        content = (self.samples.root / 'clip.mp4').read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append((self.path, bool(self.headers.get('Authorization'))))
                if self.path.startswith('/hop'):
                    self.send_response(302)
                    self.send_header('Location', sources[self.path])
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Content-Length', str(len(content)))
                self.end_headers()
                self.wfile.write(content)

        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
        base = f'http://127.0.0.1:{server.server_port}'
        bad = base.replace('://', '://mock:fictional@') + '/private.mp4'
        sources = {'/hop.mp4': bad, '/hop-public.mp4': base + '/clip.mp4'}
        thread = Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        client = self.client
        for source in (bad, base + '/hop.mp4', 'data:video/mp4;base64,QUFBQUFB'):
            with self.subTest(source=source.split(':')[0]):
                (self.samples.root / 'page.html').write_text(
                    f'<title>Test</title><video><source type="video/mp4" src="{source}"></video>')
                client.send('parse', url=self.samples.url('page.html'))
                self.assertTrue(client.receive()["result"]["accepted"])
                message = client.receive()
                if message['event'] == 'item':
                    self.assertEqual(client.receive()['event'], 'parse_end')
                    client.download(message, self.out)
                    while (last := client.receive())['status'] == 'progress':
                        pass
                    self.assertEqual(last['status'], 'failed')
                else:
                    self.assertEqual(message['event'], 'parse_end')
                    self.assertIn('code', message)
                self.assertFalse(any(auth or path == '/private.mp4' for path, auth in seen))
                self.assertFalse(list(self.out.glob('*.mp4')))
        item, = client.parse(base + '/hop-public.mp4')
        self.assertEqual(client.completed(client.download(item, self.out)).read_bytes(), content)
        self.assertIn(('/clip.mp4', False), seen)

    def test_redirect_does_not_forward_cookies_between_origins(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        observed = []
        data = (self.samples.root / 'clip.mp4').read_bytes()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/start.mp4':
                    self.send_response(302)
                    self.send_header('Set-Cookie', 'synthetic=fixture; Path=/')
                    self.send_header('Location', target)
                    self.end_headers()
                    return
                observed.append(bool(self.headers.get('Cookie')))
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except ConnectionError:
                    pass

        def listen():
            server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
            thread = Thread(target=server.serve_forever, args=(.05,), daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            return f'http://127.0.0.1:{server.server_port}'

        target = listen() + '/clip.mp4'
        item, = self.client.parse(listen() + '/start.mp4')
        path = self.client.completed(self.client.download(item, self.out))
        self.assertEqual(path.read_bytes(), data)
        self.assertTrue(observed)
        self.assertFalse(any(observed))
        observed.clear()
        origin = listen()
        target = origin + '/clip.mp4'
        self.client.parse(origin + '/start.mp4')
        self.assertTrue(observed[0], 'same-origin temporary playback cookie lost')

    def test_oldest_selection_expires(self):
        client = self.client
        url = self.samples.url('clip.mp4')
        first, = client.parse(url)
        for _ in range(64):
            newest, = client.parse(url)
        rid = client.send('download', resultId=first['resultId'],
                          formatId=first['formats'][0]['formatId'], directory=str(self.out))
        self.assertEqual(client.receive(), dict(id=rid, error={'code': 'invalid_selection'}))
        self.assertEqual(list(self.out.iterdir()), [])
        result = client.completed(client.download(newest, self.out))
        self.assertEqual(result.read_bytes(), (self.samples.root / 'clip.mp4').read_bytes())
