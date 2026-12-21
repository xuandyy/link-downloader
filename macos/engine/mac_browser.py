"""macOS Chromium browser & CDP adapter reusing upstream app/browser.py and app/site_login.py."""
from __future__ import annotations

import atexit
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import warnings

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_app_isolated():
    """Prevent upstream app/config.py from creating ~/VideoDownloader on import."""
    if 'app.config' in sys.modules:
        return
    sentinel = '/dev/null/link-downloader-isolated'
    had = 'APPDATA' in os.environ
    old = os.environ.get('APPDATA')
    os.environ['APPDATA'] = sentinel
    try:
        import app.config  # noqa: F401
    finally:
        if had:
            os.environ['APPDATA'] = old
        else:
            os.environ.pop('APPDATA', None)


_ensure_app_isolated()

from app import site_login  # noqa: E402
from app.browser import BrowserError, Cdp  # noqa: E402

# macOS Chromium browsers in priority order.
KNOWN_BROWSERS = (
    ('Chrome', 'Google Chrome.app/Contents/MacOS/Google Chrome'),
    ('Edge', 'Microsoft Edge.app/Contents/MacOS/Microsoft Edge'),
    ('Brave', 'Brave Browser.app/Contents/MacOS/Brave Browser'),
)
NAMES = tuple(name for name, _ in KNOWN_BROWSERS)
_OWNER = 'vd_browser.txt'
NOT_FOUND = '没有找到 Chrome、Edge 或 Brave 浏览器'

_SITE_KEY_ALIASES = {
    'bilibili': 'bilibili.com',
    'douyin': 'douyin.com',
    'xiaohongshu': 'xiaohongshu.com',
    'x': 'x.com',
}


class BrowserBusyError(BrowserError):
    """Raised when an interactive login browser is currently holding the profile lock."""


_active_headless_lock = threading.Lock()
_active_headless: tuple['HeadlessBrowser', ...] = ()


def _register_headless(browser: 'HeadlessBrowser') -> None:
    global _active_headless
    with _active_headless_lock:
        if browser not in _active_headless:
            _active_headless = _active_headless + (browser,)


def _unregister_headless(browser: 'HeadlessBrowser') -> None:
    global _active_headless
    with _active_headless_lock:
        if browser in _active_headless:
            _active_headless = tuple(b for b in _active_headless if b is not browser)


def cleanup_active_headless(*, from_signal: bool = False) -> None:
    """Terminate all active HeadlessBrowser instances and delete DevToolsActivePort."""
    for browser in _active_headless:
        try:
            browser.kill(unregister=not from_signal)
        except Exception:
            pass


atexit.register(cleanup_active_headless)


def _default_search_roots():
    return (Path('/Applications'), Path.home() / 'Applications')


def _standard_executable_paths():
    roots = _default_search_roots()
    return [str(root / rel) for root in roots for _, rel in KNOWN_BROWSERS]


def installed(search_roots=None):
    """Return installed macOS Chromium browsers as [(name, path), ...] in priority order."""
    if search_roots is None and os.environ.get('LD_TEST_DISABLE_HOST_BROWSER') == '1':
        return []
    roots = _default_search_roots() if search_roots is None else tuple(Path(r) for r in search_roots)
    found = []
    for name, rel in KNOWN_BROWSERS:
        for root in roots:
            candidate = root / rel
            if candidate.is_file() and os.access(candidate, os.X_OK):
                found.append((name, str(candidate)))
                break
    return found


def find_browser(name=''):
    """Return (exe_path, browser_name) for preferred or first installed browser; (None, '') if none."""
    have = installed()
    want = (name or '').strip()
    if want:
        for browser_name, path in have:
            if browser_name.lower() == want.lower():
                return path, browser_name
    return (have[0][1], have[0][0]) if have else (None, '')


def available(name=''):
    """Return True if a matching (or any) Chromium browser is installed."""
    exe, found = find_browser(name)
    if not exe:
        return False
    if name and found.lower() != name.strip().lower():
        return False
    return True


def _validate_profile_root(profile_root):
    if not profile_root or not isinstance(profile_root, (str, os.PathLike)):
        raise ValueError('profile_root is required')
    raw = os.fspath(profile_root)
    if '\0' in raw:
        raise ValueError('profile_root contains null byte')
    root = Path(raw)
    if not root.is_absolute():
        raise ValueError('profile_root must be an absolute path')
    if '..' in root.parts:
        raise ValueError('profile_root must not contain parent traversal')
    if root.is_symlink():
        raise ValueError('profile_root must not be a symlink')
    if root.exists() and not root.is_dir():
        raise ValueError('profile_root must be a directory')
    # Canonicalize parent (handles macOS /var -> /private/var) while rejecting root symlinks.
    parent = root.parent.resolve()
    expected = root.parent
    if expected.parts[1:2] in (('var',), ('tmp',)):
        expected = Path('/private') / expected.relative_to('/')
    if parent != expected:
        raise ValueError('profile parent must not be redirected')
    canonical = parent / root.name
    if canonical.is_symlink():
        raise ValueError('profile_root must not be a symlink')
    return canonical


def _validate_browser_subdir(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', name):
        raise ValueError(f'invalid browser name: {name!r}')
    return name.lower()


def profile_dir(profile_root, name=''):
    """Return the isolated per-browser profile directory path under profile_root."""
    root = _validate_profile_root(profile_root)
    resolved = (name or '').strip() or find_browser()[1]
    if not resolved:
        return ''
    sub = _validate_browser_subdir(resolved)
    pdir = root / sub
    if pdir.is_symlink():
        raise ValueError('profile directory must not be a symlink')
    if pdir.exists() and not pdir.resolve().is_relative_to(root.resolve()):
        raise ValueError('profile directory escapes profile_root')
    return str(pdir)


def used(profile_root, name=''):
    """Return True if the browser profile has been initialized (contains Default/)."""
    pdir = profile_dir(profile_root, name)
    return bool(pdir) and os.path.isdir(os.path.join(pdir, 'Default'))


def _require_owned_profile(directory):
    marker = directory / _OWNER
    if (directory.is_symlink() or not directory.is_dir()
            or directory.name not in {n.lower() for n in NAMES}
            or marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 32
            or marker.read_bytes().lower() != directory.name.encode('ascii')):
        raise ValueError('unrecognized browser profile')


def make_profile(profile_root, name):
    """Create the isolated per-browser profile directory (0o700) and write vd_browser.txt."""
    root = _validate_profile_root(profile_root)
    sub = _validate_browser_subdir(name)
    os.makedirs(root, mode=0o700, exist_ok=True)
    pdir = root / sub
    if pdir.is_symlink():
        raise ValueError('profile directory must not be a symlink')
    if pdir.exists():
        _require_owned_profile(pdir)
    else:
        pdir.mkdir(mode=0o700)
        with (pdir / _OWNER).open('x', encoding='utf-8') as marker:
            marker.write(name)
    return str(pdir)


def _matches_exact_profile_arg(cmd, pdir):
    """Return True iff cmd contains an exact --user-data-dir=<pdir> argument token."""
    needle = f'--user-data-dir={pdir}'
    start = 0
    while True:
        idx = cmd.find(needle, start)
        if idx == -1:
            return False
        before_ok = idx > 0 and cmd[idx - 1].isspace()
        end = idx + len(needle)
        after_ok = end == len(cmd) or cmd[end].isspace()
        if before_ok and after_ok:
            return True
        start = idx + 1


def _cmd_is_browser_exe(cmd, known_exes, injected_exes=()):
    for exe in known_exes:
        if cmd == exe or cmd.startswith(exe + ' '):
            return True
    # Allow shebang-launched test fakes when explicitly injected via installed().
    for exe in injected_exes:
        idx = cmd.find(exe)
        if idx > 0 and cmd[idx - 1].isspace():
            end = idx + len(exe)
            if end == len(cmd) or cmd[end].isspace():
                prefix = cmd[:idx].strip()
                if prefix and ' --' not in prefix:
                    return True
    return False


def _parse_ps_output(output, pdir, known_exes, injected_exes=(), exclude_pid=None):
    rows = []
    for line in (output or '').splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid = int(parts[0])
        if exclude_pid is not None and pid == exclude_pid:
            continue
        cmd = parts[1]
        if not _matches_exact_profile_arg(cmd, pdir):
            continue
        is_main = ('--type=' not in cmd) and _cmd_is_browser_exe(cmd, known_exes, injected_exes)
        rows.append((pid, is_main))
    return rows


def _run_ps():
    try:
        # Force UTF-8 LC_CTYPE (without LC_ALL override) so macOS /bin/ps does not
        # vis-escape non-ASCII directory names when launched from Finder.
        ps_env = {k: v for k, v in os.environ.items() if k != 'LC_ALL'}
        ps_env['LC_CTYPE'] = 'UTF-8'
        res = subprocess.run(
            ['/bin/ps', '-axww', '-o', 'pid=,command='],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=ps_env,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise BrowserError('暂时无法查询独立浏览器进程') from None
    # A failed ps cannot confirm the profile is idle for reading or clearing.
    if res.returncode or not res.stdout.strip():
        raise BrowserError('暂时无法查询独立浏览器进程')
    return res.stdout


def _profile_processes_for_dir(pdir):
    if not pdir:
        return []
    installed_paths = [path for _, path in installed()]
    standard = set(_standard_executable_paths())
    known_exes = list(dict.fromkeys([*installed_paths, *standard]))
    injected_exes = [p for p in installed_paths if p not in standard]
    return _parse_ps_output(
        _run_ps(),
        pdir,
        known_exes,
        injected_exes=injected_exes,
        exclude_pid=os.getpid(),
    )


def profile_processes(profile_root, name=''):
    """Return [(pid, is_main), ...] for processes using the exact profile directory."""
    pdir = profile_dir(profile_root, name)
    return _profile_processes_for_dir(pdir)


def _validate_https_url(url):
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise ValueError('url must be a valid https:// URL')
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname:
        raise ValueError('url must use https://')
    return url


def open_plain(profile_root, url, name=''):
    """Launch a normal interactive Chromium window (NO debugging port or automation flags)."""
    _validate_https_url(url)
    exe, resolved_name = find_browser(name)
    if not exe:
        raise BrowserError(NOT_FOUND)
    pdir = make_profile(profile_root, resolved_name)
    if _profile_processes_for_dir(pdir):
        close_plain(profile_root, resolved_name)
    args = [
        exe,
        f'--user-data-dir={pdir}',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-background-mode',
        url,
    ]
    try:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise BrowserError(f'无法启动 {resolved_name} 浏览器（{type(exc).__name__}）') from None
    pid = proc.pid
    # Intentionally detached GUI browser outlives the short-lived mac_auth CLI;
    # avoid Popen.__del__ emitting ResourceWarning or polling its exit status.
    proc.returncode = 0
    return {'browser': resolved_name, 'pid': pid, 'profileDir': pdir}


def _close_dir_processes(pdir, timeout=10.0):
    procs = _profile_processes_for_dir(pdir)
    if not procs:
        return True
    main_pids = [pid for pid, is_main in procs if is_main]
    targets = main_pids if main_pids else [pid for pid, _ in procs]
    for pid in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    deadline = time.monotonic() + max(float(timeout), 0.0)
    while procs and time.monotonic() < deadline:
        time.sleep(0.2)
        procs = _profile_processes_for_dir(pdir)
    if procs:
        for pid, _ in procs:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        kill_deadline = time.monotonic() + 1.0
        while procs and time.monotonic() < kill_deadline:
            time.sleep(0.1)
            procs = _profile_processes_for_dir(pdir)
    return not procs


def close_plain(profile_root, name='', timeout=10.0):
    """Gracefully shut down interactive browser processes matching the exact profile directory."""
    pdir = profile_dir(profile_root, name)
    if not pdir:
        return True
    return _close_dir_processes(pdir, timeout=timeout)


class HeadlessBrowser:
    """Short-lived headless Chromium process connected over loopback CDP without proxy."""

    def __init__(self, profile_root, name='', *, timeout=20.0):
        exe, resolved_name = find_browser(name)
        if not exe or (name and resolved_name.lower() != name.strip().lower()):
            raise BrowserError(NOT_FOUND)
        self.name = resolved_name
        self.profile_dir = make_profile(profile_root, resolved_name)
        self._port_file = os.path.join(self.profile_dir, 'DevToolsActivePort')
        try:
            os.remove(self._port_file)
        except OSError:
            pass
        args = [
            exe,
            f'--user-data-dir={self.profile_dir}',
            '--remote-debugging-port=0',
            '--remote-debugging-address=127.0.0.1',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-background-mode',
            '--headless=new',
            '--disable-gpu',
            '--mute-audio',
            '--disable-component-update',
            'about:blank',
        ]
        try:
            # Stay in the caller's process group so SIGTERM/SIGKILL to mac_auth's
            # process group reaps headless Chrome and all its helpers cleanly.
            self.proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise BrowserError(f'无法启动后台浏览器（{type(exc).__name__}）') from None
        self.cdp = None
        _register_headless(self)
        try:
            ws_url = self._wait_ws(timeout=timeout)
            # Upstream app/browser.py connects via websockets.sync.client.connect()
            # without a context manager; silence that specific library notice so CLI
            # stderr and verbose unittest output stay clean without modifying app/.
            warnings.filterwarnings(
                'ignore',
                category=DeprecationWarning,
                module=r'websockets\.sync\.connection',
            )
            self.cdp = Cdp(ws_url)
        except Exception:
            self.kill()
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def _wait_ws(self, timeout=20.0):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                with open(self._port_file, encoding='utf-8') as f:
                    lines = f.read().splitlines()
                if len(lines) >= 2 and lines[0].strip().isdigit():
                    port = int(lines[0].strip())
                    path = lines[1].strip()
                    if 1 <= port <= 65535 and path.startswith('/'):
                        return f'ws://127.0.0.1:{port}{path}'
            except OSError:
                pass
            if self.proc.poll() is not None and time.monotonic() - t0 > 1.0:
                raise BrowserError('后台浏览器启动失败（可能上一个浏览器尚未完全退出，请稍后再试）')
            time.sleep(0.05)
        raise BrowserError('后台浏览器启动超时')

    def cookies(self):
        return self.cdp.call('Storage.getCookies').get('cookies') or []

    def pages(self):
        infos = self.cdp.call('Target.getTargets').get('targetInfos') or []
        return [t for t in infos if t.get('type') == 'page']

    def delete_cookies(self, cookies_to_delete):
        if not cookies_to_delete:
            return 0
        pages = self.pages()
        if pages:
            target_id = pages[0]['targetId']
        else:
            target_id = self.cdp.call('Target.createTarget', {'url': 'about:blank'}).get('targetId')
        if not target_id:
            raise BrowserError('无法创建浏览器页面以清理 Cookie')
        session = self.cdp.call(
            'Target.attachToTarget',
            {'targetId': target_id, 'flatten': True},
        )['sessionId']
        deleted = 0
        for c in cookies_to_delete:
            self.cdp.call(
                'Network.deleteCookies',
                {
                    'name': c['name'],
                    'domain': c['domain'],
                    'path': c.get('path') or '/',
                },
                session=session,
            )
            deleted += 1
        return deleted

    def close(self, wait=4.0):
        try:
            if self.cdp is not None and not self.cdp.closed:
                self.cdp.call('Browser.close', timeout=3)
        except BrowserError:
            pass
        try:
            self.proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            pass
        self.kill()

    def kill(self, *, unregister: bool = True):
        if self.cdp is not None:
            try:
                self.cdp.close()
            except Exception:
                pass
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                except OSError:
                    pass
                try:
                    self.proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
        try:
            os.remove(self._port_file)
        except OSError:
            pass
        if unregister:
            _unregister_headless(self)


def read_cookies(profile_root, name='', *, retry_delay=1.5):
    """Read decrypted cookies via short-lived headless CDP; refuses if interactive browser is running."""
    exe, resolved_name = find_browser(name)
    if not exe or (name and resolved_name.lower() != name.strip().lower()):
        return [], ''
    if profile_processes(profile_root, resolved_name):
        raise BrowserBusyError('browser_running')
    if not used(profile_root, resolved_name):
        return [], resolved_name
    for attempt in (1, 2):
        if profile_processes(profile_root, resolved_name):
            raise BrowserBusyError('browser_running')
        try:
            with HeadlessBrowser(profile_root, resolved_name) as browser:
                return browser.cookies(), resolved_name
        except BrowserBusyError:
            raise
        except BrowserError:
            if attempt == 2:
                raise
            time.sleep(retry_delay)
    return [], resolved_name


def _resolve_site(site_key):
    key = _SITE_KEY_ALIASES.get((site_key or '').strip().lower(), (site_key or '').strip().lower())
    site = site_login._BY_KEY.get(key)
    if site is None:
        raise ValueError(f'unsupported site: {site_key!r}')
    return site


def _profile_browser_names(profile_root):
    """Return known/used browser names discovered under profile_root."""
    root = _validate_profile_root(profile_root)
    if not root.is_dir():
        return []
    known_by_lower = {n.lower(): n for n in NAMES}
    found = []
    seen = set()
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.is_symlink():
            continue
        owner_name = ''
        mark = entry / _OWNER
        if mark.is_file() and not mark.is_symlink():
            try:
                raw = mark.read_text(encoding='utf-8').strip()
                if re.fullmatch(r'[A-Za-z0-9_-]{1,32}', raw):
                    owner_name = raw
            except OSError:
                pass
        candidate = owner_name or known_by_lower.get(entry.name.lower()) or entry.name
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', candidate):
            continue
        key = candidate.lower()
        if key not in seen:
            seen.add(key)
            found.append(candidate)
    return found


def _delete_site_cookies_one(profile_root, site, browser_name, *, retry_delay=1.5):
    if profile_processes(profile_root, browser_name):
        raise BrowserBusyError('browser_running')
    if not used(profile_root, browser_name):
        return 0, False
    exe, resolved_name = find_browser(browser_name)
    if not exe or resolved_name.lower() != browser_name.strip().lower():
        raise BrowserError(NOT_FOUND)
    for attempt in (1, 2):
        if profile_processes(profile_root, resolved_name):
            raise BrowserBusyError('browser_running')
        try:
            with HeadlessBrowser(profile_root, resolved_name) as browser:
                mine = site_login.of_site(site, browser.cookies())
                if not mine:
                    return 0, True
                deleted = browser.delete_cookies(mine)
                if site_login.of_site(site, browser.cookies()):
                    raise BrowserError('未能清除本站全部登录信息')
                return deleted, True
        except BrowserBusyError:
            raise
        except BrowserError:
            if attempt == 2:
                raise
            time.sleep(retry_delay)
    return 0, True


def delete_site_cookies(profile_root, site_key, name='', *, retry_delay=1.5):
    """Delete all cookies belonging to site_key via headless CDP; returns deleted count."""
    site = _resolve_site(site_key)
    want = (name or '').strip()
    if want:
        deleted, _ = _delete_site_cookies_one(profile_root, site, want, retry_delay=retry_delay)
        return deleted

    # When browser name is omitted, inspect all profile subdirs under profile_root
    # so retries after vault deletion clean every used browser profile.
    targets = _profile_browser_names(profile_root)
    if not targets:
        _, fallback_name = find_browser('')
        if fallback_name:
            targets = [fallback_name]
    for browser_name in targets:
        if profile_processes(profile_root, browser_name):
            raise BrowserBusyError('browser_running')
    total_deleted = 0
    for browser_name in targets:
        if not used(profile_root, browser_name):
            continue
        deleted, _ = _delete_site_cookies_one(profile_root, site, browser_name, retry_delay=retry_delay)
        total_deleted += deleted
    return total_deleted


def clear_profiles(profile_root):
    """Close any browser processes under profile_root and remove the browser profile tree."""
    root = _validate_profile_root(profile_root)
    if root.name != 'browser' or not root.parent.name.endswith('.accounts'):
        raise ValueError('unexpected browser profile location')
    if not root.exists():
        return
    metadata = root / '.DS_Store'
    profiles = [entry for entry in root.iterdir() if entry != metadata]
    if metadata.is_symlink() or (metadata.exists() and not metadata.is_file()):
        raise ValueError('unexpected Finder metadata')
    for profile in profiles:
        _require_owned_profile(profile)
    for profile in profiles:
        if not _close_dir_processes(str(profile), timeout=5.0):
            raise BrowserBusyError('browser_running')
    for profile in profiles:
        _require_owned_profile(profile)
        shutil.rmtree(profile)
    metadata.unlink(missing_ok=True)
    root.rmdir()
