"""Observe anonymous traffic from the Swift CLI, with only local destinations."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import urlsplit

from macos import test_media_cli


def controlled_root(root: Path, settings: Path):
    """Test-only engine launcher. Both 'direct' and 'proxy' hosts stay on loopback."""
    root.mkdir(parents=True, exist_ok=True)
    (root / '.venv-macos').symlink_to(test_media_cli.ROOT / '.venv-macos')
    (root / 'macos').mkdir()
    (root / 'macos/media_engine.py').write_text(f"""
import json, os, plistlib, socket, sys
from pathlib import Path
sys.path.insert(0, {str(test_media_cli.ROOT)!r})
from macos import media_engine, media_proxy

lookup = socket.getaddrinfo
def local(host, *args, **kwargs):
    if host not in ('localhost', '127.0.0.1') and not host.endswith('.invalid'):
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
        self.client.start(controlled_root(home / 'cli', self.settings))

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
        from macos import media_requests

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
