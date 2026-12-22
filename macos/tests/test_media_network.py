"""Observe anonymous traffic from the Swift CLI, with only local destinations."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

from macos.tests import test_media_cli


class ResponseTest(unittest.TestCase):
    def test_lengths(self):
        from macos.engine.media_requests import parse_content_length

        self.assertEqual(parse_content_length('0'), 0)
        self.assertEqual(parse_content_length('0012'), 12)
        for value in ('', ' 1', '1 ', '1\n', '１', '1,1', '-1', '+1', '1_0', 'bad', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_content_length(value)

    def test_cover_length(self):
        from unittest.mock import patch
        from macos.engine import media_requests

        with patch('requests.Session.send') as send, patch.object(media_requests, 'system_settings', return_value={}):
            response = send.return_value.__enter__.return_value
            response.is_redirect = False
            response.status_code = 200
            response.headers = {'Content-Length': '-1', 'Content-Type': 'image/png'}
            response.raw.read1.side_effect = [b'abc', b'']
            self.assertIsNone(media_requests.fetch_cover('http://127.0.0.1/cover'))
            send.assert_called_once()
            response.raw.read1.assert_not_called()

    def test_transport_and_hook(self):
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from yt_dlp.networking import Request
        from yt_dlp.networking._requests import RequestsRH
        from yt_dlp.networking.exceptions import TransportError
        from macos.engine import media_requests

        class Director:
            def build_request_director(self, handlers):
                handler = handlers[0]
                return SimpleNamespace(handlers={handler.RH_KEY: object.__new__(handler)})

        runtime = SimpleNamespace(YoutubeDL=Director)
        media_requests.install(runtime)
        dl = runtime.YoutubeDL()
        network = Mock(spec=media_requests.Network, probe_hash=None)
        request = Request('http://127.0.0.1/sample.mp4')
        dl.params = {'mac_network': network}
        handler, = dl.build_request_director([]).handlers.values()
        error = TransportError('stream')
        network.proxies.side_effect = ValueError('proxy')
        with patch.object(RequestsRH, '_send') as send:
            send.return_value.read.side_effect = error
            with self.assertRaises(TransportError) as caught:
                handler._send(request).read()
            send.assert_called_once_with(request)
            self.assertEqual(request.method, 'GET')
            self.assertIs(caught.exception, error)
            self.assertEqual(network.failure, 'network_failed')
        with patch.object(RequestsRH, '_send') as send:
            network.probe_hash = hashlib.sha256(request.url.encode()).hexdigest()
            handler._send(request)
            self.assertEqual(send.call_args.args[0].method, 'HEAD')
            self.assertEqual(request.method, 'GET')
            other = Request('http://127.0.0.1/another.mp4')
            handler._send(other)
            send.assert_called_with(other)
            self.assertEqual(other.method, 'GET')
        with patch.object(RequestsRH, '_create_instance') as create:
            create.return_value.hooks = {'response': []}
            hook, = handler._create_instance().hooks['response']
            network.failure = None
            hook(SimpleNamespace(status_code=502, cookies={}))
            self.assertEqual(network.failure, 'network_failed')


def controlled_root(root: Path, settings: Path):
    """Test-only engine launcher. Both 'direct' and 'proxy' hosts stay on loopback."""
    root.mkdir(parents=True, exist_ok=True)
    (root / '.venv-macos').symlink_to(test_media_cli.ROOT / '.venv-macos')
    (root / 'macos/engine').mkdir(parents=True)
    (root / 'macos/engine/media_engine.py').write_text(f"""
import json, os, plistlib, socket, sys
from pathlib import Path
os.environ['TMPDIR'] = str(Path.cwd())
sys.path.insert(0, {str(test_media_cli.ROOT)!r})
from macos.engine import media_engine, media_proxy

lookup = socket.getaddrinfo
def local(host, *args, **kwargs):
    if kwargs.get('flags', 0) & socket.AI_NUMERICHOST:
        return lookup(host, *args, **kwargs)
    if host not in ('localhost', '127.0.0.1', '127.1', '2130706433', '0x7f000001', '0177.0.0.1') and not host.endswith('.invalid'):
        raise socket.gaierror()
    return lookup('127.0.0.1', *args, **kwargs)
socket.getaddrinfo = local
def snapshot(_):
    payload = plistlib.dumps(json.loads(Path({str(settings)!r}).read_text()))
    ref = media_proxy._data(None, payload, len(payload))
    try:
        return media_proxy._deserialize(None, ref, 0, None, None)
    finally:
        media_proxy._release(ref)
media_proxy._copy = snapshot
Path('engine.pid').write_text(str(os.getpid()))
media_engine.main()
""")
    return root


class NetworkTest(unittest.TestCase):
    def setUp(self):
        self.client = test_media_cli.CLITest()
        self.addCleanup(self.client.doCleanups)
        home = self.client.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = home / 'settings.json'
        self.seen = []
        self.routes = {}
        self.sensitive = set()
        self.origin = self.listen('direct')
        self.first = self.listen('first')
        self.second = self.listen('second')
        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.first)
        self.addCleanup(self.assertFalse, self.sensitive)
        self.client.start(controlled_root(home / 'cli', self.settings), loopback_only=False)

    def configure(self, **settings):
        self.settings.write_text(json.dumps(settings))

    def listen(self, source):
        case = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def parse_request(self):
                ok = super().parse_request()
                if ok:
                    for name in ('Authorization', 'Proxy-Authorization', 'Cookie'):
                        if name in self.headers:
                            case.sensitive.add(name)
                return ok

            def do_CONNECT(self):
                case.seen.append((source, 'CONNECT', self.path))
                self.send_error(407)

            def do_GET(self):
                path = urlsplit(self.path).path
                case.seen.append((source, path, self.headers.get('Range')))
                if path in case.routes:
                    return case.routes[path](self)
                self.respond(b'video', 'video/mp4')

            def respond(self, body, content_type, status=200, **headers):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except ConnectionError:
                    pass

        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server.server_port

    def url(self, path, host='media.invalid'):
        return f'http://{host}:{self.origin}/{path}'

    def test_http(self):
        self.client.parse(self.url('first.mp4'))
        self.assertEqual({source for source, *_ in self.seen}, {'first'})

    def test_redirect(self):
        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.second,
                       ExceptionsList=['*.bypass.invalid'], ExcludeSimpleHostnames=1)
        destinations = [
            ('a.mp4', 'media.invalid', 'second'),
            ('b.mp4', '127.0.0.1', 'direct'),
            ('c.mp4', 'x.bypass.invalid', 'direct'),
            ('d.mp4', 'media.invalid', 'second'),
            ('e.mp4', 'localhost', 'direct'),
        ]
        for (path, *_), (target, host, _) in zip(destinations, destinations[1:]):
            self.routes['/' + path] = lambda h, dest=self.url(target, host): h.respond(
                b'', 'text/plain', 302, Location=dest)
        self.client.parse(self.url('a.mp4'))
        self.assertEqual(sorted(set((s, p) for s, p, _ in self.seen), key=lambda row: row[1]),
                         [(source, '/' + path) for path, _, source in destinations])
        self.configure()
        self.client.parse(self.url('new.mp4'))
        self.assertEqual(self.seen[-1][:2], ('direct', '/new.mp4'))

    def refused(self, url, code):
        rid = self.client.send('parse', url=url)
        self.assertTrue(self.client.receive()['result']['accepted'])
        self.assertEqual(self.client.receive(), dict(id=rid, event='parse_end', count=0, code=code))

    def test_reject(self):
        for unsupported in (dict(ProxyAutoConfigEnable=1), dict(ProxyAutoDiscoveryEnable=1),
                            dict(SOCKSEnable=1), dict(HTTPEnable=1),
                            dict(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.first, HTTPUser=True),
                            dict(HTTPEnable=1, HTTPProxy='fake:fixture@127.0.0.1', HTTPPort=self.first),
                            dict(HTTPEnable=1, HTTPProxy='::1%name:secret@host', HTTPPort=self.first),
                            dict(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=0)):
            with self.subTest(keys=list(unsupported)):
                self.configure(**unsupported)
                self.refused(self.url('blocked.mp4'), 'proxy_unsupported')
                self.assertFalse(self.seen)
        self.settings.write_text('unavailable')
        self.refused(self.url('blocked.mp4'), 'proxy_unsupported')
        self.assertFalse(self.seen)
        self.client.parse(self.url('loopback.mp4', '127.0.0.1'))
        self.assertEqual(self.seen[-1][0], 'direct')

    def test_tunnel(self):
        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.first,
                       HTTPSEnable=1, HTTPSProxy='127.0.0.1', HTTPSPort=self.second)
        self.refused('https://media.invalid:443/clip.mp4', 'proxy_failed')
        self.assertEqual(set(self.seen), {('second', 'CONNECT', 'media.invalid:443')})

    def test_proxy_failure(self):
        self.routes['/failed.mp4'] = lambda h: h.send_error(407)
        self.refused(self.url('failed.mp4'), 'proxy_unsupported')
        self.assertEqual({source for source, *_ in self.seen}, {'first'})
        self.routes['/gateway.mp4'] = lambda h: h.send_error(502)
        self.refused(self.url('gateway.mp4'), 'proxy_failed')
        self.assertNotIn('direct', [source for source, *_ in self.seen])

    def test_cover(self):
        from unittest.mock import patch
        from macos.engine import media_requests

        self.routes['/thumb'] = lambda h: h.respond(
            b'', 'text/plain', 302, Location=self.url('cover.png', '127.0.0.1'))
        self.routes['/cover.png'] = lambda h: h.respond(b'photo', 'image/png')
        self.routes['/oversize'] = lambda h: h.respond(bytes(512 * 1024 + 1), 'image/jpeg')
        self.routes['/auth'] = lambda h: h.send_error(407)
        self.routes['/blocked'] = lambda h: h.respond(
            b'', 'text/plain', 302, Location=self.url('secret', 'example:fictional@127.0.0.1'))
        with patch.object(media_requests, 'system_settings', return_value=json.loads(self.settings.read_text())):
            self.assertEqual(media_requests.fetch_cover(self.url('thumb')), b'photo')
            self.assertEqual([row[:2] for row in self.seen], [('first', '/thumb'), ('direct', '/cover.png')])
            for path in ('oversize', 'auth', 'blocked', 'wrong-format'):
                self.assertIsNone(media_requests.fetch_cover(self.url(path)))
            self.assertFalse(any(row[1] == '/secret' for row in self.seen))

    def transfer(self, item):
        out = self.client.home / 'out'
        out.mkdir(exist_ok=True)
        task = self.client.download(item, out)
        while True:
            event = self.client.receive()
            self.assertEqual(task, event['taskId'])
            if event['status'] != 'progress':
                return event

    def test_download_failure(self):
        item, = self.client.parse(self.url('movie.mp4'))
        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.second)
        self.routes['/movie.mp4'] = lambda h: h.send_error(407)
        event = self.transfer(item)
        self.assertEqual(self.seen[-1][0], 'second')
        self.assertEqual(event['status'], 'failed')
        self.assertEqual(event['code'], 'proxy_unsupported')
        self.configure(ProxyAutoDiscoveryEnable=1)
        self.seen.clear()
        self.assertEqual(self.transfer(item)['code'], 'proxy_unsupported')
        self.assertFalse(self.seen)
        self.assertFalse(list((self.client.home / 'out').iterdir()))

    def test_redirected_download_keeps_the_first_complete_response(self):
        samples = self.client.samples()
        samples.url('slow.mp4')
        movie = (samples.root / 'slow.mp4').read_bytes()
        item, = self.client.parse(self.url('movie.mp4'))
        self.seen.clear()

        def relocate(h):
            target = 'other.mp4' if h.headers.get('Range') else 'first.mp4'
            h.respond(b'', 'text/plain', 302, Location=self.url(target))

        def serve(h):
            headers = {'ETag': '"source"', 'Accept-Ranges': 'bytes'}
            if span := h.headers.get('Range'):
                lo, hi = map(int, span.removeprefix('bytes=').split('-'))
                headers['Content-Range'] = f'bytes {lo}-{hi}/{len(movie)}'
                h.respond(movie[lo:hi+1], 'video/mp4', 206, **headers)
            else:
                h.respond(movie, 'video/mp4', **headers)

        self.routes.update({'/movie.mp4': relocate, '/first.mp4': serve, '/other.mp4': serve})
        event = self.transfer(item)
        self.assertEqual(event['status'], 'delivered', event)
        self.assertEqual(Path(event['path']).read_bytes(), movie)
        self.assertEqual([(path, span) for _, path, span in self.seen],
                         [('/movie.mp4', None), ('/first.mp4', None)])

    def test_download_snapshot(self):
        samples = self.client.samples()
        samples.url('slow.mp4')
        movie = (samples.root / 'slow.mp4').read_bytes()
        item, = self.client.parse(self.url('movie.mp4'))
        self.assertEqual({source for source, *_ in self.seen}, {'first'})
        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.second)
        self.seen.clear()

        def movie_source(h):
            headers = {'ETag': '"source"', 'Accept-Ranges': 'bytes'}
            if span := h.headers.get('Range'):
                lo, hi = map(int, span.removeprefix('bytes=').split('-'))
                headers['Content-Range'] = f'bytes {lo}-{hi}/{len(movie)}'
                h.respond(movie[lo:hi+1], 'video/mp4', 206, **headers)
            else:
                self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.first)
                h.respond(movie, 'video/mp4', **headers)

        self.routes['/movie.mp4'] = movie_source
        event = self.transfer(item)
        self.assertEqual(event['status'], 'delivered', event)
        self.assertEqual(Path(event['path']).read_bytes(), movie)
        self.assertTrue(any(span for source, path, span in self.seen))
        self.assertEqual({source for source, *_ in self.seen}, {'second'})
        self.client.parse(self.url('new.mp4'))
        self.assertEqual(self.seen[-1][0], 'first')

    def test_fragments(self):
        import subprocess

        root = self.client.home
        subprocess.run([
            test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=6',
            '-f', 'lavfi', '-i', 'sine=duration=6', '-c:v', 'libx264', '-g', '10',
            '-c:a', 'aac', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod', 'sample.m3u8'
        ], cwd=root, check=True, timeout=15)
        for file in root.glob('sample*.ts'):
            self.routes['/' + file.name] = lambda h, f=file: h.respond(f.read_bytes(), 'video/mp2t')
        playlist = (root / 'sample.m3u8').read_bytes()
        self.routes['/sample.m3u8'] = lambda h: h.respond(playlist, 'application/vnd.apple.mpegurl')
        item, = self.client.parse(self.url('sample.m3u8'))
        self.seen.clear()
        self.routes['/sample2.ts'] = lambda h: h.send_error(407)
        event = self.transfer(item)
        self.assertEqual(event['status'], 'failed', event)
        self.assertEqual(event['code'], 'proxy_unsupported')
        self.assertNotIn('missingFragments', event)
        self.assertFalse(list((root / 'out').iterdir()))
        self.assertEqual({source for source, *_ in self.seen}, {'first'})

        self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.second)
        self.seen.clear()
        def retry(h):
            if sum(p == '/sample2.ts' for _, p, _ in self.seen) == 1:
                self.configure(ProxyAutoConfigEnable=1)
                h.send_error(404)
            else:
                h.respond((root / 'sample2.ts').read_bytes(), 'video/mp2t')

        self.routes['/sample2.ts'] = retry
        event = self.transfer(item)
        self.assertEqual(event['status'], 'delivered', event)
        self.assertNotIn('missingFragments', event)
        self.assertTrue(Path(event['path']).is_file())
        self.assertEqual({source for source, *_ in self.seen}, {'second'})
        self.assertIn('/sample.m3u8', [p for _, p, _ in self.seen])
        self.assertGreaterEqual(sum(p == '/sample2.ts' for _, p, _ in self.seen), 2)

    def test_access_denied_does_not_reparse(self):
        self.routes['/page.html'] = lambda h: h.respond(b'<video src="/movie.mp4"></video>', 'text/html')
        item, = self.client.parse(self.url('page.html'))
        self.seen.clear()
        self.routes['/movie.mp4'] = lambda h: h.send_error(403)
        self.assertEqual(self.transfer(item)['code'], 'site_restricted')
        self.assertEqual([path for _, path, _ in self.seen], ['/movie.mp4'])

    def test_expired(self):
        self.routes['/page.html'] = lambda h: h.respond(
            b'<video src="/movie.mp4"></video>', 'text/html')
        movie = (self.client.samples().root / 'clip.mp4').read_bytes()
        self.routes['/movie.mp4'] = lambda h: h.respond(movie, 'video/mp4')
        item, = self.client.parse(self.url('page.html'))
        self.seen.clear()

        def expired(h):
            self.configure(HTTPEnable=1, HTTPProxy='127.0.0.1', HTTPPort=self.second)
            self.routes['/movie.mp4'] = lambda h: h.respond(movie, 'video/mp4')
            h.send_error(410)

        self.routes['/movie.mp4'] = expired
        event = self.transfer(item)
        self.assertIn('/page.html', [p for _, p, _ in self.seen], (event, self.seen))
        self.assertEqual({source for source, *_ in self.seen}, {'first'})
        self.assertEqual(event['status'], 'delivered', event)

    def test_offline(self):
        client = self.client
        client.send('shutdown')
        self.assertTrue(client.receive()['result'])
        self.assertEqual(client.cli.wait(timeout=5), 0)
        client.start(controlled_root(client.home / 'restricted', self.settings))
        self.refused(self.url('blocked.mp4'), 'proxy_unsupported')
        self.assertFalse(self.seen)
        client.parse(self.url('ok.mp4', '127.0.0.1'))
        self.assertEqual({source for source, *_ in self.seen}, {'direct'})

    def test_changed_selection(self):
        import subprocess

        samples = self.client.samples()
        movie = (samples.root / 'clip.mp4').read_bytes()
        subprocess.run([
            test_media_cli.ROOT / 'ffmpeg/ffmpeg', '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'color=c=red:s=320x180:r=12:d=2',
            '-f', 'lavfi', '-i', 'sine=frequency=800:duration=2', '-c:v', 'libx264', '-c:a', 'aac',
            'changed.mp4'], cwd=samples.root, check=True, timeout=15)
        other = (samples.root / 'changed.mp4').read_bytes()
        self.assertNotEqual(movie, other)
        self.routes['/page.html'] = lambda h: h.respond(
            b'<title>One</title><video src="/one.mp4"></video>', 'text/html')
        self.routes['/one.mp4'] = lambda h: h.respond(movie, 'video/mp4')
        item, = self.client.parse(self.url('page.html'))
        self.routes['/one.mp4'] = lambda h: h.send_error(410)
        self.routes['/two.mp4'] = lambda h: h.respond(other, 'video/mp4')
        self.routes['/other.html'] = lambda h: h.respond(
            b'<title>Two</title><video src="/two.mp4"></video>', 'text/html')
        self.routes['/page.html'] = lambda h: h.respond(
            b'', 'text/html', 302, Location=self.url('other.html'))
        event = self.transfer(item)
        self.assertEqual(event['status'], 'failed', event)
        self.assertEqual(event['code'], 'invalid_selection')
        self.assertFalse(list((self.client.home / 'out').iterdir()))
        # Same page ID and title do not establish stream identity.
        self.routes['/page.html'] = lambda h: h.respond(
            b'<title>One</title><video src="/two.mp4"></video>', 'text/html')
        self.assertEqual(self.transfer(item)['code'], 'invalid_selection')
        self.assertFalse(list((self.client.home / 'out').iterdir()))

    def test_numeric_loopback(self):
        for host in ('127.1', '2130706433', '0x7f000001'):
            self.client.parse(self.url('local.mp4', host))
        self.assertEqual({source for source, *_ in self.seen}, {'direct'})
        self.client.parse(self.url('external.mp4', '0177.0.0.1'))
        self.assertEqual(self.seen[-1][0], 'first')

    def test_latest_failure(self):
        self.routes['/page.html'] = lambda h: h.respond(
            b'<video src="/movie.mp4"></video>', 'text/html')
        item, = self.client.parse(self.url('page.html'))
        self.routes['/movie.mp4'] = lambda h: h.send_error(410)
        self.routes['/page.html'] = lambda h: h.connection.close()
        self.assertEqual(self.transfer(item)['code'], 'proxy_failed')
        self.assertFalse(list((self.client.home / 'out').iterdir()))

    def test_proxy_disconnect(self):
        item, = self.client.parse(self.url('movie.mp4'))

        def short(h):
            h.send_response(200)
            h.send_header('Content-Length', '200')
            h.end_headers()
            h.wfile.write(b'abcd')

        self.routes['/movie.mp4'] = short
        self.assertEqual(self.transfer(item)['code'], 'proxy_failed')
        self.assertFalse(list((self.client.home / 'out').iterdir()))
