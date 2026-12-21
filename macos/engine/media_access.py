"""In-memory site grants. Only the final HTTP hop gets a Cookie header."""
from dataclasses import dataclass
import math
import re
import threading
import time
from urllib.parse import unquote, urlsplit
from uuid import UUID

from macos.engine.media_core import MediaError


SITE_MAP = {
    'bilibili': 'bilibili.com',
    'douyin': 'douyin.com',
    'xiaohongshu': 'xiaohongshu.com',
    'x': 'x.com',
}
_LOCAL = ('127.0.0.1', 'localhost')


def _domains(site):
    from app.login_check import SITES
    return _LOCAL if site == 'loopback' else SITES[SITE_MAP[site]][1]


def _belongs(site, url):
    # A share link selects a site, but aliases never widen cookie domains.
    from app.login_check import key_of
    if site == 'loopback':
        return urlsplit(url).hostname in _LOCAL
    return key_of(url) == SITE_MAP[site]


def _matches(host, domain):
    return host == domain or host.endswith('.' + domain)


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except ValueError:
        return False


@dataclass(frozen=True, repr=False)
class _Cookie:
    name: str
    value: str
    domain: str
    path: str
    secure: bool
    hostOnly: bool
    expires: float | None = None

    def validate(self, site):
        if (not all(isinstance(v, str) for v in (self.name, self.value, self.domain, self.path))
                or type(self.secure) is not bool or type(self.hostOnly) is not bool
                or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-zA-Z-]+", self.name)
                or not re.fullmatch(r'[!-:<-~]*', self.value)
                or not re.fullmatch(r'(?:[a-z0-9-]+\.)*[a-z0-9-]+', self.domain)
                or not any(_matches(self.domain, base) for base in _domains(site))
                or site == 'loopback' and (self.domain not in _domains(site) or not self.hostOnly)
                or not re.fullmatch(r'/[ -:<-~]*', self.path)
                or self.name.startswith('__Secure-') and not self.secure
                or self.name.startswith('__Host-') and not (self.secure and self.hostOnly and self.path == '/')
                or self.expires is not None and (type(self.expires) not in (int, float)
                                                 or not 0 <= self.expires < math.inf)):
            raise MediaError('access_denied')

    def matches(self, target):
        host, path = target.hostname, target.path or '/'
        return ((not self.secure or target.scheme == 'https')
                and (host == self.domain or not self.hostOnly and _matches(host, self.domain))
                and (path == self.path or path.startswith(self.path if self.path.endswith('/') else self.path + '/')))


class Access:
    def __init__(self, store, site, revision, identity):
        self.store, self.site, self.revision, self.identity = store, site, revision, identity

    def __deepcopy__(self, memo):
        # Download tasks copy mutable format metadata. They must share revocation.
        return self

    def check(self):
        self.store.cookies(self)

    def check_source(self, url):
        if not _belongs(self.site, url):
            raise MediaError('access_denied')
        self.check()

    def guard(self, *values):
        # A server can reflect a credential into a Location URL, a title,
        # or an attachment. Refuse the response instead of persisting it.
        from app.login_check import SITES
        cookies = self.store.cookies(self)
        login = SITES[SITE_MAP[self.site]][2] if self.site != 'loopback' else ()
        secrets = [c.value.encode() for c in cookies if c.value and (c.name in login or len(c.value) >= 8)]
        for value in values:
            data = value if isinstance(value, bytes) else str(value).encode()
            if any(secret in data for secret in secrets):
                raise MediaError('access_denied')
            if isinstance(value, str) and '%' in value:
                decoded = unquote(value).encode()
                if any(secret in decoded for secret in secrets):
                    raise MediaError('access_denied')
        return cookies

    def _target(self, url):
        target = urlsplit(url)
        if target.scheme != 'https' and self.site != 'loopback':
            return None
        # Requests decodes escaped dots after normalization, while a lower
        # layer may still remove dot segments. Do not guess the server path.
        if (re.search(r'(?i)%(?:2f|5c|25)', target.path)
                or any(segment in ('.', '..') for segment in target.path.split('/'))):
            return None
        return target

    def has_cookie(self, url, name):
        """Tell a site extractor whether its request qualifies, without disclosing a value."""
        target = self._target(url)
        return target is not None and any(c.name == name and c.value and c.matches(target)
                                          for c in self.store.cookies(self))

    def authorize(self, request):
        self.guard(request.url, *request.headers.values(), request.body or '')
        target = self._target(request.url)
        if target is None:
            return False
        # Validation may be slow. Serialize only the final grant check and
        # header assignment with revoke(), never the request or response I/O.
        with self.store.lock:
            cookies = self.store.current_cookies(self)
            pairs = [f'{c.name}={c.value}' for c in cookies if c.matches(target)]
            if pairs:
                request.headers['Cookie'] = '; '.join(pairs)
            return bool(pairs)


class AccessStore:
    def __init__(self, *, loopback_only=False, clock=time.time):
        self.loopback_only = loopback_only
        self.clock = clock
        self.lock = threading.Lock()
        self.current = {}
        self.seen = set()

    def install(self, site, revision, cookies, identity=None):
        if (not isinstance(site, str) or site not in (*SITE_MAP, 'loopback') or (site == 'loopback') != self.loopback_only
                or not _uuid(revision) or identity is not None and not _uuid(identity)
                or not isinstance(cookies, list) or not 1 <= len(cookies) <= 256):
            raise MediaError('access_denied')
        try:
            values = [_Cookie(**item) for item in cookies]
        except TypeError:
            raise MediaError('access_denied') from None
        for cookie in values:
            cookie.validate(site)
        if len({(c.name, c.domain, c.path) for c in values}) != len(values):
            raise MediaError('access_denied')
        values.sort(key=lambda c: -len(c.path))
        access = Access(self, site, revision, identity or revision)
        with self.lock:
            if revision.lower() in self.seen:
                raise MediaError('access_denied')
            self._valid(site, values)
            self.seen.add(revision.lower())
            self.current[site] = access, tuple(values)

    def revoke_all(self):
        with self.lock:
            self.current.clear()

    def revoke(self, site):
        with self.lock:
            self.current.pop(site, None)

    def lookup(self, url, revision):
        with self.lock:
            for access, cookies in self.current.values():
                if access.revision == revision:
                    if not _belongs(access.site, url):
                        raise MediaError('access_denied')
                    self._valid(access.site, cookies)
                    return access
        raise MediaError('access_expired')

    def for_identity(self, site, identity):
        with self.lock:
            access, cookies = self.current.get(site, (None, None))
            if access is None or access.identity != identity:
                raise MediaError('access_expired')
            self._valid(access.site, cookies)
            return access

    def _valid(self, site, cookies):
        from app.login_check import SITES
        now = self.clock()
        valid = tuple(c for c in cookies if c.expires is None or c.expires > now)
        if not valid:
            raise MediaError('access_expired')
        if site != 'loopback':
            names = SITES[SITE_MAP[site]][2]
            identities = {c.value for c in valid if c.name in names and c.value}
            if not identities:
                raise MediaError('access_expired')
            if len(identities) > 1:
                raise MediaError('access_denied')
        return valid

    def cookies(self, access):
        with self.lock:
            return self.current_cookies(access)

    def current_cookies(self, access):
        # Requires self.lock.
        current, cookies = self.current.get(access.site, (None, None))
        if access is not current:
            raise MediaError('access_expired')
        return self._valid(access.site, cookies)
