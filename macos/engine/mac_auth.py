"""macOS authentication & browser-login CLI bridge for Swift (AuthBridge.swift).

Invoked as:
  .venv-macos/bin/python -I -B macos/engine/mac_auth.py <subcommand> [args]

Never writes plaintext cookies or tokens to disk, and never prints secrets to
stderr or tracebacks.
"""
from __future__ import annotations

import argparse
import http.cookiejar
from ipaddress import ip_address
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import time
from urllib.parse import parse_qsl, urlsplit

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from macos.engine import mac_browser  # noqa: E402
from macos.engine.mac_browser import BrowserBusyError, BrowserError  # noqa: E402

# mac_browser already isolates app.config before importing app.*.
from app import bilibili, login_check, secure_store, site_login  # noqa: E402

SITE_MAP = {
    'bilibili': 'bilibili.com',
    'douyin': 'douyin.com',
    'xiaohongshu': 'xiaohongshu.com',
    'x': 'x.com',
}
BROWSER_LOGIN_SITES = ('douyin', 'xiaohongshu', 'x')

_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9a-zA-Z-]+$")
_COOKIE_VALUE_RE = re.compile(r'^[!-:<-~]*$')
_COOKIE_PATH_RE = re.compile(r'^/[ -:<-~]*$')
_DOMAIN_LABEL_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
_QR_KEY_RE = re.compile(r'^[a-zA-Z0-9_-]{8,128}$')
_WEB_SCAN_PREFIX = 'https://account.bilibili.com/h5/account-h5/auth/scan-web?'

_PRIORITY_COOKIES = (
    'SESSDATA', 'bili_jct', 'DedeUserID', 'DedeUserID__ckMd5', 'sid',
    'buvid3', 'buvid4', 'b_nut',
    'sessionid', 'passport_csrf_token', 'ttwid', 'odin_tt',
    'web_session', 'a1', 'webId',
    'auth_token', 'ct0', 'twid',
)
_MAX_COOKIES = 256


def _valid_domain(domain):
    if not isinstance(domain, str) or not domain or len(domain.encode('utf-8')) > 253:
        return False
    labels = domain.split('.')
    return all(_DOMAIN_LABEL_RE.fullmatch(label) for label in labels)


def _site_info(site_name):
    key = SITE_MAP.get(site_name)
    if key is None:
        raise ValueError(f'unsupported site: {site_name!r}')
    name, domains, required = login_check.SITES[key]
    return key, name, domains, required


def _site_obj(site_name):
    key, name, domains, required = _site_info(site_name)
    existing = site_login._BY_KEY.get(key)
    if existing is not None:
        return existing
    return site_login.Site(key, name, f'https://{key}/', domains, required)


def _extract_cookie_fields(raw):
    if isinstance(raw, http.cookiejar.Cookie):
        orig_domain = raw.domain or ''
        host_only = not (bool(getattr(raw, 'domain_initial_dot', False)) or orig_domain.startswith('.'))
        expires = raw.expires
        session = bool(getattr(raw, 'discard', False)) and expires is None
        return (
            raw.name,
            raw.value,
            orig_domain,
            raw.path or '/',
            bool(raw.secure),
            host_only,
            expires,
            session,
        )
    if isinstance(raw, dict):
        orig_domain = raw.get('domain') or ''
        if isinstance(raw.get('hostOnly'), bool):
            host_only = raw['hostOnly']
        else:
            host_only = not orig_domain.startswith('.')
        return (
            raw.get('name'),
            raw.get('value'),
            orig_domain,
            raw.get('path') or '/',
            bool(raw.get('secure', False)),
            host_only,
            raw.get('expires'),
            bool(raw.get('session', False)),
        )
    return None


def normalize_cookies(site_name, raw_cookies, now=None):
    """Normalize http.cookiejar.Cookie or Chrome CDP cookie dicts to Swift SessionCookie dicts."""
    primary_domain, _label, allowed_domains, required_names = _site_info(site_name)
    current_now = time.time() if now is None else float(now)

    dedup = {}
    order = []
    for raw in raw_cookies or ():
        fields = _extract_cookie_fields(raw)
        if fields is None:
            continue
        name, value, orig_domain, path, secure, host_only, raw_expires, is_session = fields
        if not all(isinstance(v, str) for v in (name, value, orig_domain, path)):
            continue
        if not _COOKIE_NAME_RE.fullmatch(name):
            continue
        if not _COOKIE_VALUE_RE.fullmatch(value):
            continue
        domain = orig_domain.lower().lstrip('.')
        if not _valid_domain(domain):
            continue
        if not any(login_check.match(domain, base) for base in allowed_domains):
            continue
        if not path.startswith('/') or not _COOKIE_PATH_RE.fullmatch(path):
            continue
        if name.startswith('__Secure-') and not secure:
            continue
        if name.startswith('__Host-') and not (secure and host_only and path == '/'):
            continue

        if is_session or raw_expires is None or isinstance(raw_expires, bool):
            expires = None
        elif isinstance(raw_expires, (int, float)) and math.isfinite(raw_expires) and raw_expires > 0:
            expires = float(raw_expires)
        else:
            expires = None

        if expires is not None and expires <= current_now:
            continue

        item = {
            'name': name,
            'value': value,
            'domain': domain,
            'path': path,
            'secure': bool(secure),
            'hostOnly': bool(host_only),
            'expires': expires,
        }
        key = (name, domain, path)
        if key in dedup:
            # Keep latest, preferring non-empty value.
            if value or not dedup[key]['value']:
                dedup[key] = item
                order.remove(key)
                order.append(key)
        else:
            dedup[key] = item
            order.append(key)

    items = [dedup[k] for k in order]

    # Ensure required login cookies don't carry conflicting non-empty values across
    # subdomains/aliases (AccountSite.usable & media_access reject multi-identity sets).
    for req in required_names:
        login_items = [c for c in items if c['name'] == req and c['value']]
        if len({c['value'] for c in login_items}) > 1:
            # Prefer exact primary domain, then shortest domain matching primary, then latest.
            def _login_rank(c):
                idx = items.index(c)
                exact = 2 if c['domain'] == primary_domain else (1 if login_check.match(c['domain'], primary_domain) else 0)
                return (exact, -len(c['domain']), idx)
            chosen_value = max(login_items, key=_login_rank)['value']
            items = [c for c in items if not (c['name'] == req and c['value'] and c['value'] != chosen_value)]

    if len(items) > _MAX_COOKIES:
        priority_index = {n: i for i, n in enumerate(_PRIORITY_COOKIES)}
        required_set = set(required_names)

        def _cap_rank(pair):
            idx, c = pair
            if c['name'] in required_set:
                return (0, 0, idx)
            if c['name'] in priority_index:
                return (1, priority_index[c['name']], idx)
            return (2, 0, idx)

        ranked = sorted(enumerate(items), key=_cap_rank)[:_MAX_COOKIES]
        items = [c for _, c in sorted(ranked, key=lambda pair: pair[0])]

    return items


def _dict_to_cookie(item):
    domain = str(item['domain']).lower().lstrip('.')
    host_only = bool(item.get('hostOnly', False))
    cj_domain = domain if host_only else '.' + domain
    exp = item.get('expires')
    if isinstance(exp, (int, float)) and not isinstance(exp, bool) and math.isfinite(exp) and exp > 0:
        exp_int = int(exp)
    else:
        exp_int = None
    return http.cookiejar.Cookie(
        version=0,
        name=str(item['name']),
        value=str(item['value']),
        port=None,
        port_specified=False,
        domain=cj_domain,
        domain_specified=not host_only,
        domain_initial_dot=not host_only,
        path=str(item.get('path') or '/'),
        path_specified=True,
        secure=bool(item.get('secure', False)),
        expires=exp_int,
        discard=exp_int is None,
        comment=None,
        comment_url=None,
        rest={},
    )


def _meta_to_upstream(meta):
    if not isinstance(meta, dict):
        return {}
    out = {}
    mapping = (
        ('login_type', ('login_type', 'loginType')),
        ('refresh_token', ('refresh_token', 'refreshToken')),
        ('tv_refresh_token', ('tv_refresh_token', 'tvRefreshToken')),
        ('tv_expires_at', ('tv_expires_at', 'tvExpiresAt')),
        ('login_time', ('login_time', 'loginTime')),
        ('last_refresh', ('last_refresh', 'lastRefresh')),
    )
    for dst, candidates in mapping:
        for src in candidates:
            if src in meta and meta[src] is not None:
                out[dst] = meta[src]
                break
    return out


def _meta_to_swift(meta, default_login_type='web'):
    raw = meta if isinstance(meta, dict) else {}
    return {
        'loginType': raw.get('login_type') or default_login_type,
        'refreshToken': raw.get('refresh_token'),
        'tvRefreshToken': raw.get('tv_refresh_token'),
        'tvExpiresAt': raw.get('tv_expires_at'),
    }


def _disabled_io(*_args, **_kwargs):
    raise OSError('Disk credential I/O disabled in mac_auth')


class _BiliMemoryStore:
    """In-memory secure_store adapter for upstream app/bilibili.py (zero disk writes)."""

    COOKIE_KEY = '__mem_bili_cookies__'
    META_KEY = '__mem_bili_meta__'

    def __init__(self, cookies=None, meta=None):
        self.cookies = [_dict_to_cookie(c) for c in (cookies or ())]
        self.meta = _meta_to_upstream(meta)
        self._saved_bili = {}
        self._saved_ss = {}

    def __enter__(self):
        self._saved_bili = {
            '_migrated': bilibili._migrated,
            'COOKIE_PATH': bilibili.COOKIE_PATH,
            'META_PATH': bilibili.META_PATH,
            '_OLD_PATHS': bilibili._OLD_PATHS,
            '_OLD_META': bilibili._OLD_META,
        }
        ss_names = (
            'load_cookies', 'save_cookies', 'read_json', 'write_json',
            'remove', 'forget', 'import_plain_cookies', 'read', 'write',
            'protect', 'unprotect',
        )
        self._saved_ss = {n: getattr(secure_store, n) for n in ss_names}

        bilibili._migrated = True
        bilibili.COOKIE_PATH = self.COOKIE_KEY
        bilibili.META_PATH = self.META_KEY
        bilibili._OLD_PATHS = []
        bilibili._OLD_META = '__mem_bili_old_meta__'

        store = self

        def load_cookies(path):
            return list(store.cookies) if path == store.COOKIE_KEY else []

        def save_cookies(path, cookies):
            if path == store.COOKIE_KEY:
                store.cookies = list(cookies)

        def read_json(path, default=None):
            if path == store.META_KEY:
                return dict(store.meta) if store.meta else (default if default is not None else {})
            return default

        def write_json(path, data):
            if path == store.META_KEY:
                store.meta = dict(data or {})

        def remove(path):
            if path == store.COOKIE_KEY:
                store.cookies = []
            elif path == store.META_KEY:
                store.meta = {}

        def forget(path):
            if path == store.COOKIE_KEY:
                store.cookies = []

        secure_store.load_cookies = load_cookies
        secure_store.save_cookies = save_cookies
        secure_store.read_json = read_json
        secure_store.write_json = write_json
        secure_store.remove = remove
        secure_store.forget = forget
        secure_store.import_plain_cookies = _disabled_io
        secure_store.read = _disabled_io
        secure_store.write = _disabled_io
        secure_store.protect = _disabled_io
        secure_store.unprotect = _disabled_io
        return self

    def __exit__(self, exc_type, exc, tb):
        for name, value in self._saved_ss.items():
            setattr(secure_store, name, value)
        for name, value in self._saved_bili.items():
            setattr(bilibili, name, value)


def _system_proxies(url='https://passport.bilibili.com/'):
    """Read macOS HTTP/HTTPS proxy without touching Keychain."""
    if os.environ.get('VD_MEDIA_LOOPBACK_ONLY') == '1' or os.environ.get('NO_PROXY') == '*':
        return {}
    try:
        from macos.engine.media_proxy import bypass, system_settings
        settings = system_settings()
        parts = urlsplit(url)
        if bypass(parts, settings):
            return {}
        if any(settings.get(flag, 0) != 0 for flag in ('ProxyAutoConfigEnable', 'ProxyAutoDiscoveryEnable')):
            return {}
        out = {}
        for scheme, prefix in (('http', 'HTTP'), ('https', 'HTTPS')):
            if settings.get(prefix + 'Enable') == 1 and not settings.get(prefix + 'User'):
                host = settings.get(prefix + 'Proxy')
                port = settings.get(prefix + 'Port')
                if isinstance(host, str) and type(port) is int and 1 <= port <= 65535:
                    if ':' in host:
                        if '%' in host or host.startswith('[') != host.endswith(']'):
                            continue
                        host = f'[{ip_address(host.removeprefix("[").removesuffix("]"))}]'
                    elif not re.fullmatch(r'[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*[.]?', host):
                        continue
                    out[scheme] = f'http://{host}:{port}'
        return out
    except Exception:
        return {}


def _apply_session_proxies(session):
    proxies = _system_proxies()
    if proxies and hasattr(session, 'proxies') and isinstance(session.proxies, dict):
        session.proxies.update(proxies)


def validate_qr_payload(url, key, mode):
    """Validate Bilibili QR challenge payload URL and key."""
    if not isinstance(key, str) or not _QR_KEY_RE.fullmatch(key):
        return False
    if not isinstance(url, str) or not url or len(url.encode('utf-8')) > 2048:
        return False
    if any(ch.isspace() or ord(ch) < 32 for ch in url) or '#' in url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != 'https' or not parts.hostname:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.port is not None or ':' in (parts.netloc or ''):
        return False
    if parts.fragment:
        return False

    query = parse_qsl(parts.query, keep_blank_values=True)
    qr_keys = [v for k, v in query if k == 'qrcode_key']
    auth_codes = [v for k, v in query if k == 'auth_code']
    host = parts.hostname.lower()

    if mode == 'web':
        if not (host == 'passport.bilibili.com' or url.startswith(_WEB_SCAN_PREFIX)):
            return False
        return qr_keys == [key]
    if mode == 'tv':
        trusted_host = (
            host in ('passport.bilibili.com', 'passport.snm0516.aisee.tv')
            or (host == 'account.bilibili.com' and parts.path.startswith('/h5/account-h5/auth/'))
        )
        if not trusted_host:
            return False
        return auth_codes == [key] and not qr_keys
    return False


def _safe_error_message(exc):
    if isinstance(exc, BrowserBusyError):
        return '请先关闭登录浏览器窗口后再继续'
    if isinstance(exc, BrowserError):
        return str(exc) or '浏览器操作失败'
    if isinstance(exc, ValueError):
        return '参数无效'
    return f'操作失败（{type(exc).__name__}）'


def _emit(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def _read_one_json_line(stream=None):
    src = sys.stdin if stream is None else stream
    line = src.readline()
    if not line:
        return {}
    data = json.loads(line)
    if not isinstance(data, dict):
        raise ValueError('input must be a JSON object')
    return data


def _map_poll_status(status):
    return {
        bilibili.SUCCESS: 'confirmed',
        bilibili.WAITING: 'waiting',
        bilibili.SCANNED: 'scanned',
        bilibili.EXPIRED: 'expired',
        bilibili.ERROR: 'error',
    }.get(status, 'error')


def _map_refresh_status(raw):
    if raw in ('ok', 'not_needed', 'no_token'):
        return raw
    return 'failed'


def run_bili_qr(mode, stdin=None, stdout=None):
    """Handle newline-delimited JSON commands for Bilibili TV or Web QR login."""
    if mode not in ('tv', 'web'):
        raise ValueError(f'invalid mode: {mode!r}')
    inp = sys.stdin if stdin is None else stdin
    out = sys.stdout if stdout is None else stdout

    def send(obj):
        out.write(json.dumps(obj, ensure_ascii=False) + '\n')
        out.flush()

    login = None
    store_ctx = None
    store = None
    try:
        for raw_line in inp:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError:
                send({'ok': False, 'error': 'invalid_json', 'message': '无效的指令格式'})
                continue
            if not isinstance(req, dict):
                send({'ok': False, 'error': 'invalid_command', 'message': '无效的指令'})
                continue
            cmd = req.get('cmd')
            if cmd == 'cancel':
                break
            if cmd == 'generate':
                if store_ctx is not None:
                    store_ctx.__exit__(None, None, None)
                    store_ctx = None
                seed_cookies = normalize_cookies('bilibili', req.get('cookies') or []) if req.get('cookies') else []
                store_ctx = _BiliMemoryStore(cookies=seed_cookies)
                store = store_ctx.__enter__()
                try:
                    login = bilibili.TvQrLogin() if mode == 'tv' else bilibili.QrLogin()
                    _apply_session_proxies(login.session)
                    url = login.generate()
                    if not validate_qr_payload(url, login.key, mode):
                        login = None
                        send({'ok': False, 'error': 'invalid_payload', 'message': '二维码链接校验失败'})
                        continue
                    send({'ok': True, 'key': login.key, 'payload': url, 'mode': mode})
                except Exception as exc:
                    login = None
                    send({'ok': False, 'error': 'generate_failed', 'message': _safe_error_message(exc)})
            elif cmd == 'poll':
                if login is None or store is None:
                    send({'ok': False, 'error': 'not_generated', 'message': '尚未生成二维码'})
                    continue
                try:
                    status, msg = login.poll()
                    mapped = _map_poll_status(status)
                    if mapped == 'confirmed':
                        cookies = normalize_cookies('bilibili', store.cookies)
                        meta = _meta_to_swift(store.meta, default_login_type=mode)
                        send({
                            'ok': True,
                            'status': mapped,
                            'message': msg or '',
                            'cookies': cookies,
                            'meta': meta,
                        })
                    else:
                        send({
                            'ok': True,
                            'status': mapped,
                            'message': msg or '',
                            'cookies': [],
                            'meta': None,
                        })
                except Exception as exc:
                    send({'ok': False, 'error': 'poll_failed', 'message': _safe_error_message(exc)})
            else:
                send({'ok': False, 'error': 'unknown_command', 'message': '不支持的指令'})
    finally:
        if store_ctx is not None:
            store_ctx.__exit__(None, None, None)


def _check_bili_nav(timeout=10):
    """Query Bilibili nav API and distinguish valid, explicit logout, and transient errors."""
    if not bilibili.is_logged_in():
        return 'expired', None
    session = bilibili._session_with_cookies()
    _apply_session_proxies(session)
    resp = session.get('https://api.bilibili.com/x/web-interface/nav', timeout=timeout)
    status_code = getattr(resp, 'status_code', 200)
    if status_code != 200:
        return 'offline', None
    body = resp.json()
    if not isinstance(body, dict):
        return 'offline', None
    code = body.get('code')
    data = body.get('data') if isinstance(body.get('data'), dict) else {}
    if code == 0 and data.get('isLogin') is True:
        label = (data.get('vip_label') or {}).get('text') or ''
        vip = data.get('vipStatus') == 1
        return 'valid', {
            'name': data.get('uname') or '',
            'mid': data.get('mid'),
            'vip': vip,
            'vip_label': label or ('大会员' if vip else ''),
        }
    if code == -101 or (code == 0 and data.get('isLogin') is False):
        return 'expired', None
    return 'offline', None


def run_bili_refresh(payload):
    """Refresh and verify Bilibili cookies purely in memory."""
    import requests

    raw_cookies = normalize_cookies('bilibili', payload.get('cookies') or [])
    raw_meta = payload.get('meta') or {}
    force = bool(payload.get('force', False))
    default_type = (raw_meta.get('loginType') or raw_meta.get('login_type') or 'web') if isinstance(raw_meta, dict) else 'web'

    network_errors = (requests.RequestException, OSError, TimeoutError, ValueError)

    with _BiliMemoryStore(cookies=raw_cookies, meta=raw_meta) as store:
        if not bilibili.is_logged_in():
            return {
                'state': 'expired',
                'refreshed': False,
                'refreshStatus': 'no_token',
                'identity': None,
                'name': None,
                'vip': False,
                'vipLabel': None,
                'cookies': normalize_cookies('bilibili', store.cookies),
                'meta': _meta_to_swift(store.meta, default_login_type=default_type),
            }

        try:
            refresh_raw = bilibili.refresh(force=force)
            refresh_status = _map_refresh_status(refresh_raw)
        except network_errors:
            refresh_status = 'failed'

        nav_state = 'offline'
        info = None
        try:
            nav_state, info = _check_bili_nav()
        except network_errors:
            nav_state, info = 'offline', None

        if nav_state == 'expired' and refresh_status != 'ok' and store.meta.get('refresh_token') and not force:
            try:
                retry_raw = bilibili.refresh(force=True)
                refresh_status = _map_refresh_status(retry_raw)
                if refresh_status == 'ok':
                    nav_state, info = _check_bili_nav()
            except network_errors:
                nav_state, info = 'offline', None

        if nav_state == 'valid' and info is not None:
            state = 'valid'
        elif nav_state == 'expired':
            state = 'expired'
        else:
            state = 'offline'

        out_cookies = normalize_cookies('bilibili', store.cookies)
        out_meta = _meta_to_swift(store.meta, default_login_type=default_type)
        return {
            'state': state,
            'refreshed': refresh_status == 'ok',
            'refreshStatus': refresh_status,
            'identity': str(info['mid']) if (info and info.get('mid') is not None) else None,
            'name': (info.get('name') or None) if info else None,
            'vip': bool(info.get('vip')) if info else False,
            'vipLabel': (info.get('vip_label') or None) if info else None,
            'cookies': out_cookies,
            'meta': out_meta,
        }


def run_bili_logout(payload):
    """Notify Bilibili exit endpoint in memory without touching disk."""
    raw_cookies = normalize_cookies('bilibili', payload.get('cookies') or [])
    with _BiliMemoryStore(cookies=raw_cookies):
        bilibili.logout()
    return {'ok': True}


def run_browser_info(profile_root, browser_name=''):
    have = mac_browser.installed()
    browsers = [n for n, _ in have]
    exe, selected = mac_browser.find_browser(browser_name)
    if not exe:
        return {
            'available': False,
            'browsers': browsers,
            'selected': None,
            'used': False,
            'profileDir': None,
        }
    pdir = mac_browser.profile_dir(profile_root, selected)
    return {
        'available': True,
        'browsers': browsers,
        'selected': selected,
        'used': mac_browser.used(profile_root, selected),
        'profileDir': pdir or None,
    }


def run_browser_open(profile_root, site_name, browser_name=''):
    if site_name not in BROWSER_LOGIN_SITES:
        raise ValueError(f'unsupported browser login site: {site_name!r}')
    site_key = SITE_MAP[site_name]
    url = site_login._BY_KEY[site_key].url
    exe, _ = mac_browser.find_browser(browser_name)
    if not exe:
        return {'ok': False, 'error': 'not_found', 'message': mac_browser.NOT_FOUND}
    try:
        info = mac_browser.open_plain(profile_root, url, name=browser_name)
    except BrowserError as exc:
        err = 'not_found' if str(exc) == mac_browser.NOT_FOUND else 'launch_failed'
        return {'ok': False, 'error': err, 'message': _safe_error_message(exc)}
    return {
        'ok': True,
        'browser': info['browser'],
        'pid': info['pid'],
        'profileDir': info['profileDir'],
    }


def run_browser_status(profile_root, browser_name=''):
    pdir = mac_browser.profile_dir(profile_root, browser_name)
    if not pdir:
        return {'running': False, 'pids': [], 'profileDir': None}
    procs = mac_browser.profile_processes(profile_root, browser_name)
    return {
        'running': bool(procs),
        'pids': [pid for pid, _ in procs],
        'profileDir': pdir,
    }


def run_browser_close(profile_root, browser_name=''):
    stopped = mac_browser.close_plain(profile_root, browser_name)
    return {'ok': True, 'stopped': bool(stopped)}


def run_browser_read(profile_root, sites_csv, browser_name=''):
    sites = [s.strip() for s in (sites_csv or '').split(',') if s.strip()]
    if not sites or any(s not in SITE_MAP for s in sites):
        raise ValueError('invalid sites list')
    try:
        raw_cookies, resolved_browser = mac_browser.read_cookies(profile_root, browser_name)
    except BrowserBusyError as exc:
        return {'ok': False, 'error': 'browser_running', 'message': _safe_error_message(exc)}
    except BrowserError as exc:
        return {'ok': False, 'error': 'browser_error', 'message': _safe_error_message(exc)}

    out_sites = {}
    has_login = {}
    for site_name in sites:
        site = _site_obj(site_name)
        filtered = site_login.of_site(site, raw_cookies)
        normalized = normalize_cookies(site_name, filtered)
        out_sites[site_name] = normalized
        has_login[site_name] = bool(site_login.has_login(site, normalized))
    return {
        'ok': True,
        'browser': resolved_browser or None,
        'sites': out_sites,
        'hasLogin': has_login,
    }


def run_browser_logout(profile_root, site_name, browser_name=''):
    if site_name not in BROWSER_LOGIN_SITES:
        raise ValueError(f'unsupported browser login site: {site_name!r}')
    had_used = False
    try:
        if browser_name and browser_name.strip():
            had_used = mac_browser.used(profile_root, browser_name)
        else:
            had_used = any(
                mac_browser.used(profile_root, name)
                for name in mac_browser._profile_browser_names(profile_root)
            )
        deleted = mac_browser.delete_site_cookies(profile_root, site_name, browser_name)
    except BrowserBusyError as exc:
        return {'ok': False, 'error': 'browser_running', 'message': _safe_error_message(exc)}
    except BrowserError as exc:
        return {'ok': False, 'error': 'browser_error', 'message': _safe_error_message(exc)}
    return {'ok': True, 'cleared': bool(had_used or deleted > 0), 'deletedCount': int(deleted)}


def run_browser_clear(profile_root):
    try:
        mac_browser.clear_profiles(profile_root)
    except BrowserBusyError as exc:
        return {'ok': False, 'error': 'browser_running', 'message': _safe_error_message(exc)}
    except (BrowserError, OSError) as exc:
        return {'ok': False, 'error': 'clear_failed', 'message': _safe_error_message(exc)}
    root = mac_browser._validate_profile_root(profile_root)
    if root.exists():
        return {'ok': False, 'error': 'clear_failed', 'message': '未能清除独立浏览器资料目录'}
    return {'ok': True}


def _build_parser():
    parser = argparse.ArgumentParser(prog='mac_auth.py', add_help=False)
    sub = parser.add_subparsers(dest='command', required=True)

    p_qr = sub.add_parser('bili-qr')
    p_qr.add_argument('--mode', choices=('tv', 'web'), required=True)

    sub.add_parser('bili-refresh')
    sub.add_parser('bili-logout')

    p_info = sub.add_parser('browser-info')
    p_info.add_argument('--profile-root', required=True)
    p_info.add_argument('--browser', default='')

    p_open = sub.add_parser('browser-open')
    p_open.add_argument('--profile-root', required=True)
    p_open.add_argument('--site', choices=BROWSER_LOGIN_SITES, required=True)
    p_open.add_argument('--browser', default='')

    p_status = sub.add_parser('browser-status')
    p_status.add_argument('--profile-root', required=True)
    p_status.add_argument('--browser', default='')

    p_close = sub.add_parser('browser-close')
    p_close.add_argument('--profile-root', required=True)
    p_close.add_argument('--browser', default='')

    p_read = sub.add_parser('browser-read')
    p_read.add_argument('--profile-root', required=True)
    p_read.add_argument('--sites', required=True)
    p_read.add_argument('--browser', default='')

    p_logout = sub.add_parser('browser-logout')
    p_logout.add_argument('--profile-root', required=True)
    p_logout.add_argument('--site', choices=BROWSER_LOGIN_SITES, required=True)
    p_logout.add_argument('--browser', default='')

    p_clear = sub.add_parser('browser-clear')
    p_clear.add_argument('--profile-root', required=True)
    return parser


_OWN_PGRP_COMMANDS = frozenset({
    'browser-read',
    'browser-logout',
    'bili-qr',
    'bili-refresh',
    'bili-logout',
})


def _configure_cli_process(cmd):
    if cmd in _OWN_PGRP_COMMANDS:
        try:
            os.setpgrp()
        except OSError:
            pass

    def _handle_termination(signum, _frame):
        mac_browser.cleanup_active_headless(from_signal=True)
        os._exit(128 + signum)

    signal.signal(signal.SIGTERM, _handle_termination)
    signal.signal(signal.SIGINT, _handle_termination)


def main(argv=None, *, _standalone=False):
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    if _standalone:
        _configure_cli_process(args.command)

    try:
        cmd = args.command
        if cmd == 'bili-qr':
            run_bili_qr(args.mode)
            return 0
        if cmd == 'bili-refresh':
            _emit(run_bili_refresh(_read_one_json_line()))
            return 0
        if cmd == 'bili-logout':
            _emit(run_bili_logout(_read_one_json_line()))
            return 0
        if cmd == 'browser-info':
            _emit(run_browser_info(args.profile_root, args.browser))
            return 0
        if cmd == 'browser-open':
            _emit(run_browser_open(args.profile_root, args.site, args.browser))
            return 0
        if cmd == 'browser-status':
            _emit(run_browser_status(args.profile_root, args.browser))
            return 0
        if cmd == 'browser-close':
            _emit(run_browser_close(args.profile_root, args.browser))
            return 0
        if cmd == 'browser-read':
            _emit(run_browser_read(args.profile_root, args.sites, args.browser))
            return 0
        if cmd == 'browser-logout':
            _emit(run_browser_logout(args.profile_root, args.site, args.browser))
            return 0
        if cmd == 'browser-clear':
            _emit(run_browser_clear(args.profile_root))
            return 0
    except Exception as exc:
        # Never print raw tracebacks or secrets to stderr.
        _emit({'ok': False, 'error': 'internal_error', 'message': _safe_error_message(exc)})
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main(_standalone=True))
