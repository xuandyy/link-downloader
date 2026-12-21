"""Offline unit tests for macos/engine/mac_browser.py."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from websockets.sync.server import serve

from macos.engine import mac_auth, mac_browser


def _make_fake_app(root: Path, rel_path: str) -> Path:
    exe = root / rel_path
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
    exe.chmod(0o755)
    return exe


class FakeCdpServer:
    """Minimal loopback WebSocket CDP server for testing HeadlessBrowser + app.browser.Cdp."""

    def __init__(self, cookies=None, has_initial_page=True):
        self.cookies = list(cookies or [])
        self.has_initial_page = has_initial_page
        self.methods = []
        self.deleted = []
        self.closed_event = threading.Event()
        self._server = None
        self._thread = None
        self.port = None

    def _handler(self, websocket):
        for raw in websocket:
            msg = json.loads(raw)
            cid = msg['id']
            method = msg['method']
            params = msg.get('params') or {}
            self.methods.append((method, params, msg.get('sessionId')))
            if method == 'Storage.getCookies':
                result = {'cookies': list(self.cookies)}
            elif method == 'Target.getTargets':
                targets = [{'targetId': 'page-1', 'type': 'page'}] if self.has_initial_page else []
                result = {'targetInfos': targets}
            elif method == 'Target.createTarget':
                result = {'targetId': 'created-page-1'}
            elif method == 'Target.attachToTarget':
                result = {'sessionId': 'sess-1'}
            elif method == 'Network.deleteCookies':
                self.deleted.append(params)
                self.cookies = [
                    c for c in self.cookies
                    if not (
                        c['name'] == params.get('name')
                        and c['domain'] == params.get('domain')
                        and (c.get('path') or '/') == (params.get('path') or '/')
                    )
                ]
                result = {}
            elif method == 'Browser.close':
                result = {}
                websocket.send(json.dumps({'id': cid, 'result': result}))
                self.closed_event.set()
                return
            else:
                result = {}
            websocket.send(json.dumps({'id': cid, 'result': result}))

    def __enter__(self):
        self._server = serve(self._handler, '127.0.0.1', 0)
        self.port = self._server.socket.getsockname()[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._server is not None:
            self._server.shutdown()
        if self._thread is not None:
            self._thread.join(timeout=3)


def _write_fake_cdp_browser(script_path: Path, cdp_port: int, stop_file: Path) -> Path:
    """Create a fake browser executable that writes DevToolsActivePort and waits until signaled/stopped."""
    code = f"""#!{sys.executable}
import os, signal, sys, time
from pathlib import Path

pdir = None
for arg in sys.argv[1:]:
    if arg.startswith('--user-data-dir='):
        pdir = arg.split('=', 1)[1]
if pdir:
    Path(pdir).mkdir(parents=True, exist_ok=True)
    Path(pdir, 'DevToolsActivePort').write_text('{cdp_port}\\n/devtools/browser/fake-test-id\\n', encoding='utf-8')

stopping = False
def _handle(_sig, _frame):
    global stopping
    stopping = True

signal.signal(signal.SIGTERM, _handle)
deadline = time.monotonic() + 15.0
stop_path = Path({str(stop_file)!r})
while not stopping and time.monotonic() < deadline:
    if stop_path.exists():
        break
    time.sleep(0.05)
"""
    script_path.write_text(code, encoding='utf-8')
    script_path.chmod(0o755)
    return script_path


class MacBrowserTest(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {'LD_TEST_DISABLE_HOST_BROWSER': '1'})
        self._env.start()
        self.addCleanup(self._env.stop)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_browser_discovery_prefers_chrome_over_edge_and_brave(self):
        # Guard prevents host discovery by default.
        self.assertEqual(mac_browser.installed(), [])
        self.assertEqual(mac_browser.find_browser(), (None, ''))
        self.assertFalse(mac_browser.available())

        sys_apps = self.tmp / 'Applications'
        user_apps = self.tmp / 'UserApplications'
        brave = _make_fake_app(user_apps, 'Brave Browser.app/Contents/MacOS/Brave Browser')
        edge = _make_fake_app(user_apps, 'Microsoft Edge.app/Contents/MacOS/Microsoft Edge')
        chrome_user = _make_fake_app(user_apps, 'Google Chrome.app/Contents/MacOS/Google Chrome')
        chrome_sys = _make_fake_app(sys_apps, 'Google Chrome.app/Contents/MacOS/Google Chrome')

        found = mac_browser.installed(search_roots=(sys_apps, user_apps))
        self.assertEqual(
            found,
            [
                ('Chrome', str(chrome_sys)),
                ('Edge', str(edge)),
                ('Brave', str(brave)),
            ],
        )
        self.assertNotIn(('Chrome', str(chrome_user)), found)

        with mock.patch.object(mac_browser, 'installed', return_value=found):
            self.assertEqual(mac_browser.find_browser(), (str(chrome_sys), 'Chrome'))
            self.assertEqual(mac_browser.find_browser('Edge'), (str(edge), 'Edge'))
            self.assertEqual(mac_browser.find_browser('brave'), (str(brave), 'Brave'))
            self.assertTrue(mac_browser.available())
            self.assertTrue(mac_browser.available('Edge'))
            self.assertFalse(mac_browser.available('Safari'))

    def test_failed_process_probe_never_reports_browser_stopped(self):
        root = self.tmp / 'browser'
        for outcome in (OSError(), subprocess.TimeoutExpired('ps', 10),
                        subprocess.CompletedProcess('ps', 1, '123 unrelated'),
                        subprocess.CompletedProcess('ps', 0, '')):
            with self.subTest(outcome=outcome), mock.patch.object(subprocess, 'run', side_effect=[outcome]):
                with self.assertRaises(mac_browser.BrowserError):
                    mac_auth.run_browser_status(root, 'Chrome')
        with mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess('ps', 0, '123 unrelated')):
            status = mac_auth.run_browser_status(root, 'Chrome')
        self.assertFalse(status['running'])
        self.assertEqual(status['pids'], [])

    def test_process_matching_isolates_exact_profile_dir(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        pdir = mac_browser.profile_dir(profile_root, 'Chrome')
        chrome_exe = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        helper_exe = '/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/Helpers/Google Chrome Helper'

        ps_output = '\n'.join([
            # User's daily Chrome (must NEVER match)
            f'101 {chrome_exe} --user-data-dir=/Users/alice/Library/Application Support/Google/Chrome',
            f'102 {chrome_exe}',
            # Prefix-similar profiles (must NEVER match)
            f'103 {chrome_exe} --user-data-dir={pdir}-page-1 --headless=new about:blank',
            f'104 {chrome_exe} --user-data-dir={pdir}2 --no-first-run https://x.com',
            f'105 {chrome_exe} --user-data-dir={pdir}/nested --no-first-run https://x.com',
            # Exact profile main process (MUST match as main=True)
            f'201 {chrome_exe} --user-data-dir={pdir} --no-first-run https://www.douyin.com/',
            # Exact profile renderer helper (MUST match as main=False)
            f'202 {helper_exe} --type=renderer --user-data-dir={pdir} --lang=zh-CN',
            # Exact profile at end of command line (MUST match as main=True)
            f'203 {chrome_exe} --no-first-run --user-data-dir={pdir}',
            # Unrelated process mentioning flag (not a known browser exe -> main=False)
            f'204 /usr/bin/python3 worker.py --user-data-dir={pdir}',
        ])

        with mock.patch.object(mac_browser, '_run_ps', return_value=ps_output):
            procs = mac_browser.profile_processes(profile_root, 'Chrome')

        self.assertEqual(procs, [(201, True), (202, False), (203, True), (204, False)])

        # close_plain must SIGTERM only main PIDs (201, 203), never daily Chrome (101, 102) or siblings (103-105).
        signaled = []
        calls = iter([procs, []])

        def fake_kill(pid, sig):
            signaled.append((pid, sig))

        with (
            mock.patch.object(mac_browser, '_profile_processes_for_dir', side_effect=lambda _d: next(calls)),
            mock.patch.object(os, 'kill', side_effect=fake_kill),
        ):
            stopped = mac_browser.close_plain(profile_root, 'Chrome', timeout=2.0)

        self.assertTrue(stopped)
        self.assertEqual(signaled, [(201, signal.SIGTERM), (203, signal.SIGTERM)])

    def test_process_matching_handles_spaces_and_unicode_paths(self):
        profile_root = self.tmp / 'Application Support' / '链接解析下载器.accounts' / 'browser'
        fake_chrome = self.tmp / 'fake-unicode-chrome'
        fake_chrome.write_text(
            f"#!{sys.executable}\nimport signal, time\nsignal.signal(signal.SIGTERM, lambda *_: exit(0))\ntime.sleep(10)\n",
            encoding='utf-8',
        )
        fake_chrome.chmod(0o755)
        pdir = mac_browser.make_profile(profile_root, 'Chrome')
        proc = subprocess.Popen(
            [str(fake_chrome), f'--user-data-dir={pdir}', '--no-first-run'],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with (
                mock.patch.dict(os.environ, {'LC_ALL': 'C', 'LC_CTYPE': 'C'}),
                mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', str(fake_chrome))]),
            ):
                procs = mac_browser.profile_processes(profile_root, 'Chrome')
            self.assertIn((proc.pid, True), procs)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)

    def test_open_plain_uses_isolated_profile_without_debugging_port(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        args_file = self.tmp / 'captured_args.json'
        fake_chrome = self.tmp / 'fake-chrome'
        fake_chrome.write_text(
            f"#!{sys.executable}\nimport json, sys\nopen({str(args_file)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
            encoding='utf-8',
        )
        fake_chrome.chmod(0o755)

        with mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', str(fake_chrome))]):
            with self.assertRaises(ValueError):
                mac_browser.open_plain(profile_root, 'http://www.douyin.com/')
            with self.assertRaises(ValueError):
                mac_browser.open_plain(profile_root, 'javascript:alert(1)')

            info = mac_browser.open_plain(profile_root, 'https://www.douyin.com/')

        self.assertEqual(info['browser'], 'Chrome')
        self.assertIsInstance(info['pid'], int)
        pdir = Path(info['profileDir'])
        self.assertEqual(pdir, (profile_root / 'chrome').resolve())
        self.assertEqual(stat.S_IMODE(pdir.stat().st_mode), 0o700)
        self.assertEqual((pdir / 'vd_browser.txt').read_text(encoding='utf-8'), 'Chrome')

        # Wait briefly for the tiny script to flush args and reap child PID.
        for _ in range(40):
            if args_file.exists():
                break
            threading.Event().wait(0.05)
        try:
            os.waitpid(info['pid'], 0)
        except ChildProcessError:
            pass
        self.assertTrue(args_file.exists())
        argv = json.loads(args_file.read_text(encoding='utf-8'))
        self.assertIn(f'--user-data-dir={pdir}', argv)
        self.assertIn('--no-first-run', argv)
        self.assertIn('--no-default-browser-check', argv)
        self.assertIn('--disable-background-mode', argv)
        self.assertEqual(argv[-1], 'https://www.douyin.com/')
        self.assertFalse(any('remote-debugging' in a for a in argv))
        self.assertFalse(any('automation' in a.lower() for a in argv))
        self.assertFalse(any('headless' in a.lower() for a in argv))

    def test_headless_cdp_reads_cookies_and_closes_browser(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        sample_cookies = [
            {
                'name': 'sessionid',
                'value': 'dy_secret_123',
                'domain': '.douyin.com',
                'path': '/',
                'secure': True,
                'expires': 2_000_000_000,
            },
            {
                'name': 'web_session',
                'value': 'xhs_secret_456',
                'domain': '.xiaohongshu.com',
                'path': '/',
                'secure': True,
                'session': True,
            },
        ]
        stop_file = self.tmp / 'stop_browser'

        with FakeCdpServer(sample_cookies) as cdp_srv:
            fake_exe = _write_fake_cdp_browser(self.tmp / 'fake_cdp_chrome', cdp_srv.port, stop_file)
            # Mark profile as used so read_cookies proceeds.
            pdir = Path(mac_browser.make_profile(profile_root, 'Chrome'))
            (pdir / 'Default').mkdir()

            def _watch_close():
                if cdp_srv.closed_event.wait(timeout=5):
                    stop_file.write_text('1', encoding='utf-8')

            watcher = threading.Thread(target=_watch_close, daemon=True)
            watcher.start()

            with (
                mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', str(fake_exe))]),
                mock.patch.object(mac_browser, 'profile_processes', return_value=[]),
            ):
                cookies, browser_name = mac_browser.read_cookies(profile_root)

            watcher.join(timeout=3)
            self.assertEqual(browser_name, 'Chrome')
            self.assertEqual(cookies, sample_cookies)
            self.assertTrue(cdp_srv.closed_event.is_set())
            self.assertIn('Storage.getCookies', [m[0] for m in cdp_srv.methods])
            self.assertIn('Browser.close', [m[0] for m in cdp_srv.methods])
            self.assertFalse((pdir / 'DevToolsActivePort').exists())

    def test_read_cookies_refuses_while_interactive_browser_running(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        pdir = Path(mac_browser.make_profile(profile_root, 'Chrome'))
        (pdir / 'Default').mkdir()

        with (
            mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')]),
            mock.patch.object(mac_browser, 'profile_processes', return_value=[(54321, True)]),
            mock.patch.object(mac_browser, 'HeadlessBrowser') as headless_cls,
        ):
            with self.assertRaises(mac_browser.BrowserBusyError) as ctx:
                mac_browser.read_cookies(profile_root)
            self.assertEqual(str(ctx.exception), 'browser_running')
            headless_cls.assert_not_called()

        # Also verify unused profile returns empty list without launching headless Chrome.
        unused_root = self.tmp / 'unused' / 'browser'
        with (
            mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')]),
            mock.patch.object(mac_browser, 'profile_processes', return_value=[]),
            mock.patch.object(mac_browser, 'HeadlessBrowser') as headless_cls,
        ):
            self.assertEqual(mac_browser.read_cookies(unused_root), ([], 'Chrome'))
            headless_cls.assert_not_called()

    def test_delete_site_cookies_uses_cdp_and_spares_other_sites(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        initial_cookies = [
            {'name': 'auth_token', 'value': 'x_tok', 'domain': '.x.com', 'path': '/', 'secure': True},
            {'name': 'ct0', 'value': 'tw_ct0', 'domain': '.twitter.com', 'path': '/', 'secure': True},
            {'name': 'sessionid', 'value': 'dy_tok', 'domain': '.douyin.com', 'path': '/', 'secure': True},
            {'name': 'web_session', 'value': 'xhs_tok', 'domain': '.xiaohongshu.com', 'path': '/', 'secure': True},
        ]
        stop_file = self.tmp / 'stop_delete_browser'

        # Test with has_initial_page=False so Target.createTarget fallback is also exercised!
        with FakeCdpServer(initial_cookies, has_initial_page=False) as cdp_srv:
            fake_exe = _write_fake_cdp_browser(self.tmp / 'fake_cdp_delete', cdp_srv.port, stop_file)
            pdir = Path(mac_browser.make_profile(profile_root, 'Chrome'))
            (pdir / 'Default').mkdir()

            def _watch_close():
                if cdp_srv.closed_event.wait(timeout=5):
                    stop_file.write_text('1', encoding='utf-8')

            watcher = threading.Thread(target=_watch_close, daemon=True)
            watcher.start()

            with (
                mock.patch.object(mac_browser, 'installed', return_value=[('Chrome', str(fake_exe))]),
                mock.patch.object(mac_browser, 'profile_processes', return_value=[]),
            ):
                deleted_count = mac_browser.delete_site_cookies(profile_root, 'x')

            watcher.join(timeout=3)
            self.assertEqual(deleted_count, 2)
            self.assertIn('Target.createTarget', [m[0] for m in cdp_srv.methods])
            self.assertIn('Target.attachToTarget', [m[0] for m in cdp_srv.methods])
            deleted_names = {(d['name'], d['domain']) for d in cdp_srv.deleted}
            self.assertEqual(deleted_names, {('auth_token', '.x.com'), ('ct0', '.twitter.com')})
            remaining_names = {c['name'] for c in cdp_srv.cookies}
            self.assertEqual(remaining_names, {'sessionid', 'web_session'})

    def test_clear_profiles_preserves_redirected_or_unowned_data(self):
        other = self.tmp / 'other'
        foreign = other / 'browser'
        foreign.mkdir(parents=True)
        important = foreign / 'keep.txt'
        important.write_text('keep')
        link = self.tmp / 'library.accounts'
        link.symlink_to(other)
        with self.assertRaises(ValueError):
            mac_browser.clear_profiles(link / 'browser')
        self.assertTrue(important.is_file())
        own = self.tmp / 'owned.accounts' / 'browser'
        mac_browser.make_profile(own, 'Chrome')
        unknown = own / 'work'
        unknown.mkdir()
        with self.assertRaises(ValueError):
            mac_browser.clear_profiles(own)
        self.assertTrue(unknown.is_dir())

    def test_logout_requires_confirmed_removal(self):
        root = self.tmp / '.accounts' / 'browser'
        profile = Path(mac_browser.make_profile(root, 'Chrome'))
        (profile / 'Default').mkdir()
        with (
            mock.patch.object(mac_browser, 'profile_processes', return_value=[]),
            mock.patch.object(mac_browser, 'find_browser', return_value=('fixture', 'Chrome')),
            mock.patch.object(mac_browser, 'HeadlessBrowser') as browser,
        ):
            instance = browser.return_value.__enter__.return_value
            instance.cookies.return_value = [
                {'name': 'sessionid', 'value': 'fixture', 'domain': '.douyin.com', 'path': '/'}]
            instance.delete_cookies.return_value = 1
            with self.assertRaises(mac_browser.BrowserError):
                mac_browser.delete_site_cookies(root, 'douyin', retry_delay=0)

    def test_clear_profiles_rejects_unsafe_path_and_clears_browser_dir(self):
        # Reject wrong leaf directory name
        not_browser = self.tmp / 'not_browser'
        not_browser.mkdir()
        with self.assertRaises(ValueError):
            mac_browser.clear_profiles(not_browser)
        self.assertTrue(not_browser.exists())

        # Reject relative path
        with self.assertRaises(ValueError):
            mac_browser.clear_profiles('browser')

        # Reject symlink named browser
        real_target = self.tmp / 'real_target'
        real_target.mkdir()
        symlink_browser = self.tmp / 'link_parent' / 'browser'
        symlink_browser.parent.mkdir()
        symlink_browser.symlink_to(real_target)
        with self.assertRaises(ValueError):
            mac_browser.clear_profiles(symlink_browser)
        self.assertTrue(real_target.exists())

        # Valid browser directory gets closed and deleted cleanly.
        browser_dir = self.tmp / '.accounts' / 'browser'
        chrome_dir = Path(mac_browser.make_profile(browser_dir, 'Chrome'))
        (chrome_dir / 'Default').mkdir()
        (chrome_dir / 'Default' / 'Cookies').write_text('dummy', encoding='utf-8')
        (browser_dir / '.DS_Store').write_bytes(b'finder metadata')

        closed_dirs = []
        with mock.patch.object(mac_browser, '_close_dir_processes', side_effect=lambda d, timeout=5.0: closed_dirs.append(d) or True):
            mac_browser.clear_profiles(browser_dir)

        self.assertFalse(browser_dir.exists())
        self.assertIn(str(chrome_dir), closed_dirs)

        # If a browser refuses to stop, clear_profiles raises BrowserBusyError and run_browser_clear reports ok=False.
        chrome_dir2 = Path(mac_browser.make_profile(browser_dir, 'Chrome'))
        (chrome_dir2 / 'Default').mkdir()
        with mock.patch.object(mac_browser, '_close_dir_processes', return_value=False):
            busy = mac_auth.run_browser_clear(str(browser_dir))
        self.assertEqual(busy['ok'], False)
        self.assertEqual(busy['error'], 'browser_running')
        self.assertTrue(browser_dir.exists())

    def test_sigterm_to_mac_auth_browser_read_kills_headless_chrome_and_removes_port_file(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        chrome_dir = Path(mac_browser.make_profile(profile_root, 'Chrome'))
        (chrome_dir / 'Default').mkdir()
        child_pid_file = self.tmp / 'headless_child.pid'
        port_file = chrome_dir / 'DevToolsActivePort'

        # Fake headless browser: records its PID, writes DevToolsActivePort (pointing to a closed port
        # or waiting), and stays alive until terminated.
        fake_headless = self.tmp / 'fake_headless_chrome'
        fake_headless.write_text(
            f"#!{sys.executable}\n"
            "import os, signal, sys, time\n"
            "from pathlib import Path\n"
            f"Path({str(child_pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
            "pdir = next((a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--user-data-dir=')), '')\n"
            "if pdir:\n"
            "    Path(pdir, 'DevToolsActivePort').write_text('not-ready-yet\\n', encoding='utf-8')\n"
            "signal.signal(signal.SIGTERM, lambda *_: os._exit(0))\n"
            "time.sleep(30)\n",
            encoding='utf-8',
        )
        fake_headless.chmod(0o755)

        repo_root = Path(__file__).resolve().parents[2]
        runner_code = (
            "import sys\n"
            f"sys.path.insert(0, {str(repo_root)!r})\n"
            "from macos.engine import mac_auth, mac_browser\n"
            f"mac_browser.installed = lambda search_roots=None: [('Chrome', {str(fake_headless)!r})]\n"
            "mac_browser.profile_processes = lambda *a, **kw: []\n"
            "raise SystemExit(mac_auth.main([\n"
            "    'browser-read', '--profile-root', "
            f"{str(profile_root)!r}, '--sites', 'douyin', '--browser', 'Chrome'\n"
            "], _standalone=True))\n"
        )
        proc = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c', runner_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={
                'HOME': str(self.tmp),
                'APPDATA': str(self.tmp),
                'LD_TEST_DISABLE_HOST_BROWSER': '1',
                'NO_PROXY': '*',
            },
        )
        child_pid = None
        try:
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if child_pid_file.exists() and port_file.exists():
                    raw_pid = child_pid_file.read_text(encoding='utf-8').strip()
                    if raw_pid.isdigit():
                        child_pid = int(raw_pid)
                        break
                self.assertIsNone(proc.poll(), 'mac_auth exited prematurely before spawning headless child')
                time.sleep(0.05)
            self.assertIsNotNone(child_pid, 'headless child did not start in time')
            # Child must share mac_auth's own process group (NOT detached via start_new_session).
            self.assertEqual(os.getpgid(child_pid), proc.pid)

            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=5)

            # Give OS a brief moment to finalize child exit if needed, then verify dead + port file gone.
            dead = False
            check_deadline = time.monotonic() + 3.0
            while time.monotonic() < check_deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    dead = True
                    break
                time.sleep(0.05)
            self.assertTrue(dead, f'headless child PID {child_pid} survived SIGTERM to mac_auth')
            self.assertFalse(port_file.exists(), 'DevToolsActivePort was not removed on SIGTERM')
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

    def test_browser_logout_without_browser_cleans_all_used_profiles_and_reports_busy(self):
        profile_root = self.tmp / '.accounts' / 'browser'
        chrome_dir = Path(mac_browser.make_profile(profile_root, 'Chrome'))
        edge_dir = Path(mac_browser.make_profile(profile_root, 'Edge'))
        (chrome_dir / 'Default').mkdir()
        (edge_dir / 'Default').mkdir()

        # When ANY used browser profile is running, browser-logout without --browser must return browser_running.
        with (
            mock.patch.object(
                mac_browser,
                'installed',
                return_value=[('Chrome', '/fake/chrome'), ('Edge', '/fake/edge')],
            ),
            mock.patch.object(
                mac_browser,
                'profile_processes',
                side_effect=lambda _root, name='': [(7777, True)] if name.lower() == 'edge' else [],
            ),
            mock.patch.object(mac_browser, 'HeadlessBrowser') as headless_cls,
        ):
            busy = mac_auth.run_browser_logout(str(profile_root), 'x', '')
        self.assertEqual(busy['ok'], False)
        self.assertEqual(busy['error'], 'browser_running')
        headless_cls.assert_not_called()

        # When idle, browser-logout without --browser must clean BOTH Chrome and Edge profiles.
        chrome_cookies = [
            {'name': 'auth_token', 'value': 'x_chrome', 'domain': '.x.com', 'path': '/', 'secure': True},
            {'name': 'sessionid', 'value': 'dy_keep', 'domain': '.douyin.com', 'path': '/', 'secure': True},
        ]
        edge_cookies = [
            {'name': 'auth_token', 'value': 'x_edge', 'domain': '.x.com', 'path': '/', 'secure': True},
            {'name': 'ct0', 'value': 'ct0_edge', 'domain': '.twitter.com', 'path': '/', 'secure': True},
        ]
        stop_chrome = self.tmp / 'stop_chrome'
        stop_edge = self.tmp / 'stop_edge'

        with (
            FakeCdpServer(chrome_cookies) as cdp_chrome,
            FakeCdpServer(edge_cookies) as cdp_edge,
        ):
            fake_chrome = _write_fake_cdp_browser(self.tmp / 'fake_chrome_multi', cdp_chrome.port, stop_chrome)
            fake_edge = _write_fake_cdp_browser(self.tmp / 'fake_edge_multi', cdp_edge.port, stop_edge)

            def _watch(srv, stop_path):
                if srv.closed_event.wait(timeout=5):
                    stop_path.write_text('1', encoding='utf-8')

            t1 = threading.Thread(target=_watch, args=(cdp_chrome, stop_chrome), daemon=True)
            t2 = threading.Thread(target=_watch, args=(cdp_edge, stop_edge), daemon=True)
            t1.start()
            t2.start()

            with (
                mock.patch.object(
                    mac_browser,
                    'installed',
                    return_value=[('Chrome', str(fake_chrome)), ('Edge', str(fake_edge))],
                ),
                mock.patch.object(mac_browser, 'profile_processes', return_value=[]),
            ):
                res = mac_auth.run_browser_logout(str(profile_root), 'x', '')

            t1.join(timeout=3)
            t2.join(timeout=3)
            self.assertTrue(res['ok'])
            self.assertTrue(res['cleared'])
            self.assertEqual(res['deletedCount'], 3)
            self.assertEqual({c['name'] for c in cdp_chrome.cookies}, {'sessionid'})
            self.assertEqual(cdp_edge.cookies, [])


if __name__ == '__main__':
    unittest.main()
