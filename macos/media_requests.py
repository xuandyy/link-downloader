"""Keep nested media, manifests and redirect hops on the anonymous HTTP path."""
from urllib.parse import urlsplit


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
                return send(request, **options)

            session.send = checked
            return session

    class AnonymousDL(runtime.YoutubeDL):
        def build_request_director(self, handlers, preferences=None):
            # Do not silently fall back to a transport without per-hop checks.
            return super().build_request_director([AnonymousRH])

    runtime.YoutubeDL = AnonymousDL
