"""Keep nested media, manifests and redirect hops on the anonymous HTTP path."""
from ipaddress import ip_address
import re
from urllib.parse import urlsplit

from macos.media_proxy import bypass, system_settings


def _loopback(host):
    host = host.rstrip('.')
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        address = ip_address(host)
        return (getattr(address, 'ipv4_mapped', None) or address).is_loopback
    except ValueError:
        return False


class Network:
    def __init__(self):
        self.failure = None
        try:
            self.settings = system_settings()
        except Exception:
            self.settings = None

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
        host, port = settings[key + 'Proxy'], settings[key + 'Port']
        if (settings[key + 'Enable'] != 1 or settings.get(key + 'User')
                or type(port) is not int or not 1 <= port <= 65535):
            raise ValueError
        if ':' in host:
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
    from yt_dlp.networking.exceptions import RequestError

    class AnonymousRH(RequestsRH):
        def _create_instance(self, *args, **kwargs):
            session = super()._create_instance(*args, **kwargs)
            send = session.send
            sessions = {}

            def origin(url):
                addr = urlsplit(url)
                return addr.scheme, addr.hostname, addr.port

            def remember(response, **kwargs):
                if response.status_code == 407:
                    self.network.failure = 'proxy_unsupported'
                    response.close()
                    raise RequestError('Proxy authentication required')
                if response.status_code in (502, 503, 504):
                    self.network.failure = 'proxy_failed' if kwargs['proxies'] else 'network_failed'
                elif response.status_code in (401, 403):
                    self.network.failure = 'site_restricted'
                # Only accept temporary playback cookies set by this origin in
                # this extractor session. Never import persisted credentials.
                if response.cookies:
                    jar = sessions.setdefault(origin(response.url), RequestsCookieJar())
                    jar.update(response.cookies)

            session.hooks['response'].append(remember)

            def checked(request, **options):
                if (not public_http(request.url)
                        or 'Authorization' in request.headers or 'Proxy-Authorization' in request.headers):
                    raise RequestError('Anonymous HTTP required')
                # The extractor can also serialize cookies into format metadata
                # and replay them in a later download session.
                request.headers.pop('Cookie', None)
                if jar := sessions.get(origin(request.url)):
                    request.prepare_cookies(jar.copy())
                try:
                    options['proxies'] = self.network.proxies(request.url)
                except Exception:
                    self.network.failure = 'proxy_unsupported'
                    raise RequestError('Unsupported proxy configuration') from None
                try:
                    return send(request, **options)
                except RequestException:
                    if not self.network.failure:
                        self.network.failure = 'proxy_failed' if options['proxies'] else 'network_failed'
                    raise

            session.send = checked
            return session

    class AnonymousDL(runtime.YoutubeDL):
        def build_request_director(self, handlers, preferences=None):
            # Do not silently fall back to a transport without per-hop checks.
            director = super().build_request_director([AnonymousRH])
            director.handlers[AnonymousRH.RH_KEY].network = self.params.get('mac_network') or Network()
            return director

    runtime.YoutubeDL = AnonymousDL
