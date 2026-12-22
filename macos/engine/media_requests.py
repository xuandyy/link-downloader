"""Keep nested media, manifests and redirect hops on the same HTTP policy."""
from ipaddress import ip_address
import re
import socket
import time
from urllib.parse import urljoin, urlsplit

from macos.engine.media_core import MediaError
from macos.engine.media_proxy import bypass, system_settings


def ambiguous_headers(headers):
    # A Message can contain multiple values even if .get() exposes only one.
    names = [key.lower() for key in headers]
    return (any(names.count(key) > 1 for key in ('etag', 'content-range', 'content-length', 'content-encoding'))
            or ('transfer-encoding' in names and 'content-length' in names))


def strong_tag(headers):
    tag = headers.get('ETag', '')
    return tag if re.fullmatch(r'"[!#-~]*"', tag) else None


def range_identity(response, start, end):
    """Only combine ranges pinned to one resolved URL, strong tag and size."""
    headers = response.headers
    tag = strong_tag(headers)
    if (response.status != 206 or not tag or ambiguous_headers(headers)
            or headers.get('Content-Encoding', 'identity') != 'identity'):
        raise MediaError('entity_changed')
    value = headers.get('Content-Range', '')
    match = re.fullmatch(rf'bytes {start}-{end - 1}/([1-9][0-9]{{0,18}})', value)
    if not match or int(match[1]) < end:
        raise MediaError('short_range')
    return response.url, tag, int(match[1])


def parse_content_length(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError('Invalid Content-Length')
    return int(value)


def download_length(headers, network, error, default=None):
    if 'Content-Length' not in headers:
        return default
    try:
        return parse_content_length(headers['Content-Length'])
    except ValueError:
        # The upstream worker flattens exceptions into text. Preserve the
        # protocol classification unless a transport error already explains it.
        if network.failure is None:
            network.failure = 'incomplete_media'
        raise MediaError(error) from None


def _loopback(host):
    host = host.rstrip('.')
    if host == 'localhost':
        return True
    try:
        # Darwin accepts abbreviated or integer IPv4 forms. Use the same
        # numeric parser as connect(), never DNS or inet_aton's octal rules.
        numeric = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
        address = ip_address(numeric[0][4][0])
        return (getattr(address, 'ipv4_mapped', None) or address).is_loopback
    except (socket.gaierror, ValueError):
        return False


class Network:
    loopback_only = False
    probe_hash = None
    single_episode = None

    def __init__(self, *, access=None):
        self.access = access
        self.failure = None
        self.xiaohongshu_hint = None
        try:
            self.settings = None if self.loopback_only else system_settings()
        except Exception:
            self.settings = None

    def authorize(self, request):
        # Never inherit extractor headers or a prior hop's cookies. Only add
        # grants after Requests has normalized the actual destination.
        request.headers.pop('Cookie', None)
        if self.access:
            request.headers.pop('Host', None)
            try:
                return self.access.authorize(request)
            except MediaError as exc:
                self.failure = exc.code
                raise
        return False

    def proxies(self, url):
        parts = urlsplit(url)
        key = parts.scheme.upper()
        settings = self.settings
        if _loopback(parts.hostname):
            return {}
        if settings is None:
            raise ValueError
        if bypass(parts, settings):
            return {}
        if any(settings.get(flag, 0) != 0 for flag in ('ProxyAutoConfigEnable', 'ProxyAutoDiscoveryEnable')):
            raise ValueError
        if settings.get(key + 'Enable', 0) == 0:
            if settings.get('SOCKSEnable', 0) != 0:
                raise ValueError
            return {}
        host, port = settings.get(key + 'Proxy'), settings.get(key + 'Port')
        if (settings[key + 'Enable'] != 1 or settings.get(key + 'User')
                or not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535):
            raise ValueError
        if ':' in host:
            if '%' in host or host.startswith('[') != host.endswith(']'):
                raise ValueError
            host = f'[{ip_address(host.removeprefix("[").removesuffix("]"))}]'
        elif not re.fullmatch(r'[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*[.]?', host):
            raise ValueError
        # Both macOS HTTP and Secure Web Proxy endpoints speak plain HTTP.
        # requests will tunnel the latter using CONNECT and verify origin TLS.
        return {parts.scheme: f'http://{host}:{port}'}


def public_http(url):
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme in ('http', 'https') and bool(parts.hostname)
                and parts.username is None and parts.port != 0)
    except ValueError:
        return False


def install(runtime):
    # Install only on the process-local upstream adapter. A check at extract_info
    # misses basic auth synthesized by yt-dlp and redirects followed by requests.
    from requests.cookies import RequestsCookieJar
    from requests.exceptions import RequestException
    from yt_dlp.networking._requests import RequestsRH
    from yt_dlp.networking.exceptions import RequestError, TransportError

    class ScopedRH(RequestsRH):
        def _send(self, request):
            # GenericIE normally GETs the full resource for its content type.
            # During re-extraction of a saved direct entity use headers only.
            if self.network.probe_hash and request.method == 'GET':
                import hashlib
                if hashlib.sha256(request.url.encode()).hexdigest() == self.network.probe_hash:
                    request = request.copy()
                    request.method = 'HEAD'
            response = super()._send(request)
            read = response.read
            network = self.network

            def read_body(*args, **kwargs):
                # Success headers can precede a dropped stream. Attribute it
                # to the final hop rather than a previous URL's expired token.
                try:
                    data = read(*args, **kwargs)
                    # Reuse the extractor's own episode query. An unavailable
                    # or incomplete response cannot authorize automatic P1.
                    if response.url.startswith('https://api.bilibili.com/x/player/pagelist?'):
                        from urllib.parse import parse_qs
                        import json
                        try:
                            payload = json.loads(data)
                            pages = payload.get('data')
                            if (payload.get('code') == 0 and isinstance(pages, list)
                                    and len(pages) == 1 and pages[0].get('page') == 1):
                                network.single_episode = parse_qs(urlsplit(response.url).query)['bvid'][0]
                        except (AttributeError, KeyError, ValueError, RecursionError):
                            pass
                    return data
                except TransportError:
                    try:
                        proxies = network.proxies(response.url)
                    except Exception:
                        proxies = None
                    network.failure = 'proxy_failed' if proxies else 'network_failed'
                    raise

            response.read = read_body
            return response

        def _create_instance(self, *args, **kwargs):
            session = super()._create_instance(*args, **kwargs)
            send = session.send
            sessions = {}

            def origin(url):
                addr = urlsplit(url)
                return addr.scheme, addr.hostname, addr.port

            def remember(response, **kwargs):
                # A short link may land on an error page before the extractor
                # sees a note ID. Keep only advice for the final response.
                self.network.xiaohongshu_hint = None
                if response.status_code in (200, 404):
                    page = urlsplit(response.url)
                    if (page.scheme == 'https' and page.port in (None, 443)
                            and page.hostname in ('www.xiaohongshu.com', 'xiaohongshu.com')):
                        if response.status_code == 404 or page.path in ('/404', '/404/'):
                            self.network.xiaohongshu_hint = 'share_required'
                        elif page.path in ('/login', '/login/'):
                            self.network.xiaohongshu_hint = 'site_restricted'
                if response.status_code == 407:
                    self.network.failure = 'proxy_unsupported'
                    response.close()
                    raise RequestError('Proxy authentication required')
                if response.status_code in (502, 503, 504):
                    self.network.failure = 'proxy_failed' if kwargs.get('proxies') else 'network_failed'
                elif response.status_code in (412, 429):
                    self.network.failure = 'site_restricted'
                elif response.status_code in (401, 403):
                    if self.network.access and 'Cookie' in response.request.headers:
                        self.network.failure = 'access_expired' if response.status_code == 401 else 'access_denied'
                    else:
                        self.network.failure = 'site_restricted'
                # Only accept temporary playback cookies set by this origin in
                # this extractor session. Never import persisted credentials.
                if response.cookies and self.network.access is None:
                    jar = sessions.setdefault(origin(response.url), RequestsCookieJar())
                    jar.update(response.cookies)

            session.hooks['response'].append(remember)

            def checked(request, **options):
                if (not public_http(request.url)
                        or 'Authorization' in request.headers or 'Proxy-Authorization' in request.headers):
                    raise RequestError('Anonymous HTTP required')
                # The extractor can also serialize cookies into format metadata
                # and replay them in a later download session.
                try:
                    options['proxies'] = self.network.proxies(request.url)
                except Exception:
                    self.network.failure = 'proxy_unsupported'
                    raise RequestError('Unsupported proxy configuration') from None
                try:
                    self.network.authorize(request)
                except MediaError:
                    raise RequestError('Session expired') from None
                if self.network.access is None and (jar := sessions.get(origin(request.url))):
                    request.prepare_cookies(jar.copy())
                try:
                    return send(request, **options)
                except RequestException as exc:
                    # A redirect's exception also unwinds through its parent.
                    if exc.request is None or exc.request is request:
                        self.network.failure = 'proxy_failed' if options['proxies'] else 'network_failed'
                    raise
                finally:
                    # No response history or exception delivered to yt-dlp
                    # should retain the credential-bearing request header.
                    if self.network.access:
                        request.headers.pop('Cookie', None)

            session.send = checked
            return session

    class ScopedDL(runtime.YoutubeDL):
        def build_request_director(self, handlers, preferences=None):
            # Do not silently fall back to a transport without per-hop checks.
            director = super().build_request_director([ScopedRH])
            director.handlers[ScopedRH.RH_KEY].network = self.params['mac_network']
            return director

    runtime.YoutubeDL = ScopedDL


def fetch_cover(url, access=None):
    """Run only on an artwork worker. Return bounded bytes for UI decoding."""
    return fetch_bytes(url, Network(access=access), 512 * 1024, ('image/jpeg', 'image/png', 'image/webp', 'image/gif'))


def single_hop_session():
    import requests

    class SingleHop(requests.Session):
        # Even with allow_redirects=False requests otherwise preloads the
        # redirect body. The caller decides whether to follow each hop.
        def resolve_redirects(self, *args, **kwargs):
            return iter(())

    session = SingleHop()
    session.trust_env = False
    session.headers['Accept-Encoding'] = 'identity'
    return session


def read_bounded(response, network, limit, deadline, stop=None):
    if (response.headers.get('Content-Encoding', 'identity') != 'identity'
            or parse_content_length(response.headers.get('Content-Length', '0')) > limit):
        raise ValueError
    data = bytearray()
    while len(data) <= limit:
        if stop is not None and stop.is_set():
            raise MediaError('cancelled')
        if time.monotonic() >= deadline:
            raise TimeoutError
        chunk = response.raw.read1(min(65536, limit + 1 - len(data)))
        if not chunk:
            result = bytes(data)
            if network.access:
                network.access.guard(result)
            return result
        data.extend(chunk)
    raise ValueError


def fetch_bytes(url, network, limit, mimes=None, *, user_agent=None, report_access=False):
    import requests

    deadline = time.monotonic() + 6
    try:
        with single_hop_session() as session:
            for hop in range(6):
                if not public_http(url) or time.monotonic() >= deadline:
                    return None
                session.cookies.clear()
                request = session.prepare_request(requests.Request('GET', url))
                if not public_http(request.url) or 'Authorization' in request.headers:
                    return None
                if hop == 0 and user_agent:
                    request.headers['User-Agent'] = user_agent
                proxies = network.proxies(request.url)
                authorized = network.authorize(request)
                with session.send(request, proxies=proxies, timeout=3,
                                  stream=True, allow_redirects=False) as response:
                    if response.is_redirect:
                        url = urljoin(request.url, response.headers['Location'])
                        continue
                    # A redirect may end at an anonymous CDN. Only classify a
                    # login failure when this hop actually carried a grant.
                    if authorized and response.status_code in (401, 403):
                        raise MediaError('access_expired' if response.status_code == 401 else 'access_denied')
                    mime = response.headers.get('Content-Type', '').partition(';')[0].strip().lower()
                    if response.status_code != 200 or (mimes and mime not in mimes):
                        return None
                    return read_bounded(response, network, limit, deadline) or None
    except MediaError:
        if report_access:
            raise
        return None
    except Exception:
        return None
    return None
