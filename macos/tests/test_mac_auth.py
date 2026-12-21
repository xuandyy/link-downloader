"""Offline unit tests for macos/engine/mac_auth.py."""
from __future__ import annotations

import hashlib
import http.cookiejar
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import urlencode, urlsplit

import requests

from macos.engine import mac_auth, mac_browser


class _FakeResponse:
    def __init__(self, json_data=None, text='', status_code=200):
        self._json_data = json_data
        self.text = text
        self.status_code = status_code

    def json(self):
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data


class _FakeCookieAdapter:
    """Mimics curl_cffi / requests CookieJar interface for offline tests."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()

    def set(self, name, value, domain='.bilibili.com', path='/', secure=False, expires=None):
        c = http.cookiejar.Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=domain.startswith('.'),
            domain_initial_dot=domain.startswith('.'),
            path=path,
            path_specified=True,
            secure=secure,
            expires=expires,
            discard=expires is None,
            comment=None,
            comment_url=None,
            rest={},
        )
        self.jar.set_cookie(c)

    def set_cookie(self, cookie):
        self.jar.set_cookie(cookie)

    def __iter__(self):
        return iter(self.jar)


class MacAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self._env = mock.patch.dict(
            os.environ,
            {
                'LD_TEST_DISABLE_HOST_BROWSER': '1',
                'VD_MEDIA_LOOPBACK_ONLY': '1',
                'NO_PROXY': '*',
                'HOME': str(self.tmp),
                'APPDATA': str(self.tmp),
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)

    def _assert_zero_files_written(self):
        entries = list(self.tmp.rglob('*'))
        self.assertEqual(entries, [], f'Unexpected disk writes in {self.tmp}: {entries}')

    def test_bili_web_qr_fetches_fingerprint_saves_refresh_token_and_filters_domains(self):
        future = int(time.time()) + 86400
        key = 'abcdef1234567890'
        scan_url = f'https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key={key}&from=main-fe-header'
        seen_urls = []
        poll_steps = iter([
            {'code': 0, 'data': {'code': 86101, 'message': '未扫码'}},
            {'code': 0, 'data': {'code': 86090, 'message': '已扫码'}},
            {'code': 0, 'data': {'code': 0, 'message': '', 'refresh_token': 'rt_web_secret_999'}},
        ])

        test_case = self

        class FakeWebSession:
            def __init__(self):
                self.cookies = _FakeCookieAdapter()
                self.proxies = {}
                self.headers = {}

            def get(self, url, params=None, headers=None, timeout=10):
                seen_urls.append(url)
                if url == 'https://www.bilibili.com/':
                    self.cookies.set('b_nut', '1700000000', domain='.bilibili.com', expires=future)
                    return _FakeResponse(text='<html></html>')
                if url == 'https://api.bilibili.com/x/frontend/finger/spi':
                    return _FakeResponse({'code': 0, 'data': {'b_3': 'BUVID3-ABC', 'b_4': 'BUVID4-XYZ'}})
                if url == 'https://passport.bilibili.com/x/passport-login/web/qrcode/generate':
                    return _FakeResponse({'code': 0, 'data': {'url': scan_url, 'qrcode_key': key}})
                if url == 'https://passport.bilibili.com/x/passport-login/web/qrcode/poll':
                    test_case.assertEqual(params['qrcode_key'], key)
                    step = next(poll_steps)
                    if step['data']['code'] == 0:
                        self.cookies.set('SESSDATA', 'sess_web_123', domain='.bilibili.com', secure=True, expires=future)
                        self.cookies.set('bili_jct', 'csrf_web_456', domain='.bilibili.com', expires=future)
                        self.cookies.set('DedeUserID', '424242', domain='.bilibili.com', expires=future)
                        # Must be filtered out by normalize_cookies!
                        self.cookies.set('game_sid', 'should_drop', domain='.biligame.com', expires=future)
                    return _FakeResponse(step)
                raise AssertionError(f'Unexpected URL: {url}')

        fake_session = FakeWebSession()

        def fake_qr_init(self_qr):
            self_qr.session = fake_session
            self_qr.headers = dict(mac_auth.bilibili.QrLogin._H)
            self_qr.key = None

        commands = '\n'.join([
            json.dumps({'cmd': 'generate'}),
            json.dumps({'cmd': 'poll'}),
            json.dumps({'cmd': 'poll'}),
            json.dumps({'cmd': 'poll'}),
            json.dumps({'cmd': 'cancel'}),
        ]) + '\n'
        stdout = io.StringIO()

        with mock.patch.object(mac_auth.bilibili.QrLogin, '__init__', fake_qr_init):
            mac_auth.run_bili_qr('web', stdin=io.StringIO(commands), stdout=stdout)

        lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0], {'ok': True, 'key': key, 'payload': scan_url, 'mode': 'web'})
        self.assertEqual(lines[1]['status'], 'waiting')
        self.assertEqual(lines[2]['status'], 'scanned')

        confirmed = lines[3]
        self.assertTrue(confirmed['ok'])
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['meta']['loginType'], 'web')
        self.assertEqual(confirmed['meta']['refreshToken'], 'rt_web_secret_999')

        by_name = {c['name']: c for c in confirmed['cookies']}
        self.assertEqual(by_name['SESSDATA']['value'], 'sess_web_123')
        self.assertEqual(by_name['bili_jct']['value'], 'csrf_web_456')
        self.assertEqual(by_name['buvid3']['value'], 'BUVID3-ABC')
        self.assertEqual(by_name['buvid4']['value'], 'BUVID4-XYZ')
        self.assertEqual(by_name['b_nut']['value'], '1700000000')
        self.assertNotIn('game_sid', by_name)
        self.assertTrue(all(c['domain'] == 'bilibili.com' or c['domain'].endswith('.bilibili.com') for c in confirmed['cookies']))
        self.assertIn('https://api.bilibili.com/x/frontend/finger/spi', seen_urls)
        self._assert_zero_files_written()

    def test_bili_tv_qr_signs_requests_preserves_buvid_and_returns_cookies(self):
        future = int(time.time()) + 86400 * 30
        auth_code = 'tv_auth_code_987654321'
        tv_url = f'https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code={auth_code}'
        signed_posts = []

        def _verify_sign(data):
            self.assertEqual(data['appkey'], mac_auth.bilibili.TvQrLogin._APPKEY)
            self.assertEqual(data['local_id'], '0')
            self.assertIn('ts', data)
            got_sign = data['sign']
            unsigned = {k: v for k, v in data.items() if k != 'sign'}
            expected = hashlib.md5(
                (urlencode(sorted(unsigned.items())) + mac_auth.bilibili.TvQrLogin._APPSEC).encode()
            ).hexdigest()
            self.assertEqual(got_sign, expected)

        test_case = self

        class FakeTvSession:
            def __init__(self):
                self.headers = {}
                self.proxies = {}

            def post(self, url, data=None, timeout=10):
                _verify_sign(data)
                signed_posts.append((url, dict(data)))
                if url.endswith('/qrcode/auth_code'):
                    return _FakeResponse({'code': 0, 'data': {'url': tv_url, 'auth_code': auth_code}})
                if url.endswith('/qrcode/poll'):
                    test_case.assertEqual(data['auth_code'], auth_code)
                    return _FakeResponse({
                        'code': 0,
                        'message': '',
                        'data': {
                            'refresh_token': 'tv_rt_secret_777',
                            'expires_in': 15552000,
                            'cookie_info': {
                                'cookies': [
                                    {'name': 'SESSDATA', 'value': 'tv_sess_abc', 'expires': future},
                                    {'name': 'bili_jct', 'value': 'tv_csrf_def', 'expires': future},
                                    {'name': 'DedeUserID', 'value': '888999', 'expires': future},
                                ],
                            },
                        },
                    })
                raise AssertionError(f'Unexpected TV URL: {url}')

        seed = [
            {'name': 'buvid3', 'value': 'KEEP-BUVID3', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': None},
            {'name': 'buvid4', 'value': 'KEEP-BUVID4', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': None},
        ]
        commands = '\n'.join([
            json.dumps({'cmd': 'generate', 'cookies': seed}),
            json.dumps({'cmd': 'poll'}),
            json.dumps({'cmd': 'cancel'}),
        ]) + '\n'
        stdout = io.StringIO()

        with mock.patch.object(requests, 'Session', FakeTvSession):
            mac_auth.run_bili_qr('tv', stdin=io.StringIO(commands), stdout=stdout)

        lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], {'ok': True, 'key': auth_code, 'payload': tv_url, 'mode': 'tv'})
        confirmed = lines[1]
        self.assertTrue(confirmed['ok'])
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertEqual(confirmed['meta']['loginType'], 'tv')
        self.assertEqual(confirmed['meta']['tvRefreshToken'], 'tv_rt_secret_777')
        self.assertIsNotNone(confirmed['meta']['tvExpiresAt'])
        by_name = {c['name']: c['value'] for c in confirmed['cookies']}
        self.assertEqual(by_name['SESSDATA'], 'tv_sess_abc')
        self.assertEqual(by_name['bili_jct'], 'tv_csrf_def')
        self.assertEqual(by_name['buvid3'], 'KEEP-BUVID3')
        self.assertEqual(by_name['buvid4'], 'KEEP-BUVID4')
        self.assertEqual(len(signed_posts), 2)
        self._assert_zero_files_written()

    def test_bili_qr_rejects_untrusted_payload_url(self):
        key = 'valid_key_123456'
        self.assertTrue(mac_auth.validate_qr_payload(
            f'https://passport.bilibili.com/h5-app/passport/login/scan?qrcode_key={key}', key, 'web'
        ))
        self.assertTrue(mac_auth.validate_qr_payload(
            f'https://account.bilibili.com/h5/account-h5/auth/scan-web?navhide=1&qrcode_key={key}', key, 'web'
        ))
        self.assertTrue(mac_auth.validate_qr_payload(
            f'https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code={key}', key, 'tv'
        ))
        self.assertTrue(mac_auth.validate_qr_payload(
            f'https://passport.snm0516.aisee.tv/x/passport-tv-login/h5/qrcode/auth?auth_code={key}', key, 'tv'
        ))
        self.assertTrue(mac_auth.validate_qr_payload(
            f'https://account.bilibili.com/h5/account-h5/auth/scan-tv?auth_code={key}', key, 'tv'
        ))

        bad_cases = [
            (f'http://passport.bilibili.com/scan?qrcode_key={key}', key, 'web'),
            (f'https://evil.example.com/scan?qrcode_key={key}', key, 'web'),
            (f'https://passport.bilibili.com:8443/scan?qrcode_key={key}', key, 'web'),
            (f'https://user:pass@passport.bilibili.com/scan?qrcode_key={key}', key, 'web'),
            (f'https://passport.bilibili.com/scan?qrcode_key={key}#frag', key, 'web'),
            (f'https://passport.bilibili.com/scan?qrcode_key=other_key_99999', key, 'web'),
            (f'https://passport.bilibili.com/scan?qrcode_key={key}&qrcode_key={key}', key, 'web'),
            (f'https://account.bilibili.com/other/path?qrcode_key={key}', key, 'web'),
            (f'https://passport.bilibili.com/scan?qrcode_key={key}&pad=' + 'a' * 2100, key, 'web'),
            (f'https://passport.bilibili.com/scan?qrcode_key=short', 'short', 'web'),
            (f'https://evil.bilibili.com/auth?auth_code={key}', key, 'tv'),
            (f'http://passport.snm0516.aisee.tv/x/passport-tv-login/h5/qrcode/auth?auth_code={key}', key, 'tv'),
            (f'https://account.bilibili.com/other?auth_code={key}', key, 'tv'),
            (f'https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?qrcode_key={key}', key, 'tv'),
            (f'https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code={key}&qrcode_key={key}', key, 'tv'),
        ]
        for url, k, mode in bad_cases:
            self.assertFalse(mac_auth.validate_qr_payload(url, k, mode), f'Should reject: {url}')

        # Also verify run_bili_qr refuses untrusted URL from server.
        class EvilLogin:
            def __init__(self):
                self.session = mock.Mock(proxies={})
                self.key = key

            def generate(self):
                return f'https://evil.example.com/phish?qrcode_key={key}'

        stdout = io.StringIO()
        with mock.patch.object(mac_auth.bilibili, 'QrLogin', EvilLogin):
            mac_auth.run_bili_qr('web', stdin=io.StringIO('{"cmd":"generate"}\n{"cmd":"cancel"}\n'), stdout=stdout)
        reply = json.loads(stdout.getvalue().strip())
        self.assertFalse(reply['ok'])
        self.assertEqual(reply['error'], 'invalid_payload')

    def test_bili_refresh_rotates_cookies_and_token_in_memory(self):
        future = int(time.time()) + 86400 * 7
        calls = []

        test_case = self

        class FakeRefreshSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def _cookie_val(self, name):
                return next((c.value for c in self.cookies.jar if c.name == name), '')

            def get(self, url, params=None, timeout=12):
                calls.append(('GET', url, params, self._cookie_val('SESSDATA')))
                if url == 'https://passport.bilibili.com/x/passport-login/web/cookie/info':
                    test_case.assertEqual(params, {'csrf': 'old_csrf'})
                    return _FakeResponse({'code': 0, 'data': {'refresh': True, 'timestamp': 1700000000000}})
                if url.startswith('https://www.bilibili.com/correspond/1/'):
                    hex_path = url.rsplit('/', 1)[-1]
                    # RSA-1024 OAEP ciphertext is 128 bytes = 256 hex chars.
                    test_case.assertRegex(hex_path, r'^[0-9a-f]{256}$')
                    return _FakeResponse(text='<html><body><div id="1-name">fresh_csrf_token_xyz</div></body></html>')
                if url == 'https://api.bilibili.com/x/web-interface/nav':
                    test_case.assertEqual(self._cookie_val('SESSDATA'), 'new_sess_rotated')
                    return _FakeResponse({
                        'code': 0,
                        'data': {
                            'isLogin': True,
                            'mid': 12345678,
                            'uname': '测试用户',
                            'vipStatus': 1,
                            'vip_label': {'text': '年度大会员'},
                        },
                    })
                raise AssertionError(f'Unexpected GET: {url}')

            def post(self, url, data=None, timeout=12):
                calls.append(('POST', url, dict(data or {}), self._cookie_val('SESSDATA')))
                if url == 'https://passport.bilibili.com/x/passport-login/web/cookie/refresh':
                    test_case.assertEqual(data['csrf'], 'old_csrf')
                    test_case.assertEqual(data['refresh_csrf'], 'fresh_csrf_token_xyz')
                    test_case.assertEqual(data['refresh_token'], 'old_rt_token')
                    self.cookies.set('SESSDATA', 'new_sess_rotated', domain='.bilibili.com', secure=True, expires=future)
                    self.cookies.set('bili_jct', 'new_csrf_rotated', domain='.bilibili.com', expires=future)
                    return _FakeResponse({'code': 0, 'data': {'refresh_token': 'new_rt_token'}})
                if url == 'https://passport.bilibili.com/x/passport-login/web/confirm/refresh':
                    test_case.assertEqual(data['csrf'], 'new_csrf_rotated')
                    test_case.assertEqual(data['refresh_token'], 'old_rt_token')
                    return _FakeResponse({'code': 0, 'data': {}})
                raise AssertionError(f'Unexpected POST: {url}')

        payload = {
            'cookies': [
                {'name': 'SESSDATA', 'value': 'old_sess', 'domain': 'bilibili.com', 'path': '/', 'secure': True, 'hostOnly': False, 'expires': future},
                {'name': 'bili_jct', 'value': 'old_csrf', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': future},
            ],
            'meta': {'loginType': 'web', 'refreshToken': 'old_rt_token'},
            'force': False,
        }

        with mock.patch.object(requests, 'Session', FakeRefreshSession):
            result = mac_auth.run_bili_refresh(payload)

        self.assertEqual(result['state'], 'valid')
        self.assertTrue(result['refreshed'])
        self.assertEqual(result['refreshStatus'], 'ok')
        self.assertEqual(result['identity'], '12345678')
        self.assertEqual(result['name'], '测试用户')
        self.assertTrue(result['vip'])
        self.assertEqual(result['vipLabel'], '年度大会员')
        self.assertEqual(result['meta']['refreshToken'], 'new_rt_token')
        by_name = {c['name']: c['value'] for c in result['cookies']}
        self.assertEqual(by_name['SESSDATA'], 'new_sess_rotated')
        self.assertEqual(by_name['bili_jct'], 'new_csrf_rotated')
        self.assertTrue(any(u.endswith('/confirm/refresh') for _, u, _, _ in calls))
        self._assert_zero_files_written()

    def test_bili_recheck_matches_initial_login(self):
        payload = {'cookies': [dict(name='SESSDATA', value='sample', domain='.bilibili.com')]}
        cases = json.loads(Path(__file__).with_name('bili_nav.json').read_text())
        for case in cases:
            with self.subTest(body=case['body']), mock.patch.object(requests, 'Session') as session:
                session.return_value.get.return_value = _FakeResponse(case['body'])
                result = mac_auth.run_bili_refresh(payload)
                self.assertEqual((result['state'], result['identity']), (case['state'], case.get('identity')))
                self.assertFalse(result['refreshed'])
        self._assert_zero_files_written()

    def test_bili_refresh_proxy_matches_media_for_each_host(self):
        from macos.engine import media_requests

        payload = {'cookies': [dict(name=name, value='sample', domain='.bilibili.com')
                               for name in ('SESSDATA', 'bili_jct')], 'meta': {'refreshToken': 'example'}}
        settings = dict(HTTPSEnable=1, HTTPSProxy='proxy.invalid', HTTPSPort=8800,
                        ExceptionsList=['api.bilibili.com'])
        calls = []

        def send(_session, request, **kwargs):
            self.assertFalse(kwargs['allow_redirects'])
            calls.append((urlsplit(request.url).hostname, kwargs.get('proxies')))
            return _FakeResponse({'code': 0, 'data': {'refresh': False, 'isLogin': True, 'mid': 123}})

        with mock.patch.object(requests.Session, 'send', return_value=_FakeResponse({})) as blocked, \
                mock.patch('requests.sessions.get_environ_proxies', return_value={}):
            self.assertEqual(mac_auth.run_bili_refresh(payload)['state'], 'offline')
            blocked.assert_not_called()

        with mock.patch.dict(os.environ, {'VD_MEDIA_LOOPBACK_ONLY': '0', 'NO_PROXY': ''}), \
                mock.patch.object(media_requests, 'system_settings', return_value=settings), \
                mock.patch.object(requests.Session, 'send', send):
            result = mac_auth.run_bili_refresh(payload)
            self.assertEqual(result['state'], 'valid')
            self.assertEqual(calls, [('passport.bilibili.com', {'https': 'http://proxy.invalid:8800'}),
                                     ('api.bilibili.com', {})])
            calls.clear()
            for unsupported in (dict(ProxyAutoConfigEnable=1), dict(SOCKSEnable=1), dict(HTTPSEnable=1)):
                with self.subTest(settings=unsupported):
                    settings.clear()
                    settings.update(unsupported)
                    self.assertEqual(mac_auth.run_bili_refresh(payload)['state'], 'offline')
                    self.assertFalse(calls)

    def test_bili_refresh_distinguishes_offline_from_expired(self):
        future = int(time.time()) + 86400
        payload = {
            'cookies': [
                {'name': 'SESSDATA', 'value': 'sess_1', 'domain': 'bilibili.com', 'path': '/', 'secure': True, 'hostOnly': False, 'expires': future},
                {'name': 'bili_jct', 'value': 'csrf_1', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': future},
            ],
            'meta': {'loginType': 'tv'},
            'force': False,
        }

        class OfflineSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def get(self, url, **kwargs):
                raise requests.ConnectionError('network down')

        with mock.patch.object(requests, 'Session', OfflineSession):
            offline_res = mac_auth.run_bili_refresh(payload)
        self.assertEqual(offline_res['state'], 'offline')
        self.assertFalse(offline_res['refreshed'])
        self.assertEqual(offline_res['refreshStatus'], 'no_token')

        class ExpiredSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def get(self, url, **kwargs):
                return _FakeResponse({'code': -101, 'data': {'isLogin': False}})

        with mock.patch.object(requests, 'Session', ExpiredSession):
            expired_res = mac_auth.run_bili_refresh(payload)
        self.assertEqual(expired_res['state'], 'expired')
        self.assertFalse(expired_res['refreshed'])
        self.assertEqual(expired_res['refreshStatus'], 'no_token')
        self._assert_zero_files_written()

    def test_bili_refresh_treats_rate_limit_and_server_errors_as_offline(self):
        future = int(time.time()) + 86400
        payload = {
            'cookies': [
                {'name': 'SESSDATA', 'value': 'sess_1', 'domain': 'bilibili.com', 'path': '/', 'secure': True, 'hostOnly': False, 'expires': future},
                {'name': 'bili_jct', 'value': 'csrf_1', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': future},
            ],
            'meta': {'loginType': 'tv'},
            'force': False,
        }

        for label, resp in (
            ('rate-limit -412', _FakeResponse({'code': -412, 'message': '请求被拦截'})),
            ('server -500', _FakeResponse({'code': -500, 'message': '服务器错误'})),
            ('http 502', _FakeResponse({'code': 0, 'data': {'isLogin': False}}, status_code=502)),
        ):
            class TransientSession:
                def __init__(self, reply=resp):
                    self.headers = {}
                    self.cookies = _FakeCookieAdapter()
                    self._reply = reply

                def get(self, url, **kwargs):
                    return self._reply

            with mock.patch.object(requests, 'Session', TransientSession):
                res = mac_auth.run_bili_refresh(payload)
            self.assertEqual(res['state'], 'offline', f'{label} must map to offline, not expired')

        # Explicit isLogin=False with code=0 must still map to expired.
        class ExplicitLogoutSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def get(self, url, **kwargs):
                return _FakeResponse({'code': 0, 'data': {'isLogin': False}})

        with mock.patch.object(requests, 'Session', ExplicitLogoutSession):
            expired = mac_auth.run_bili_refresh(payload)
        self.assertEqual(expired['state'], 'expired')
        self._assert_zero_files_written()

    def test_bili_refresh_returns_rotated_credentials_when_post_refresh_nav_is_offline(self):
        future = int(time.time()) + 86400 * 7

        class RotatedThenOfflineSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def get(self, url, params=None, timeout=12):
                if url == 'https://passport.bilibili.com/x/passport-login/web/cookie/info':
                    return _FakeResponse({'code': 0, 'data': {'refresh': True, 'timestamp': 1700000000000}})
                if url.startswith('https://www.bilibili.com/correspond/1/'):
                    return _FakeResponse(text='<div id="1-name">fresh_csrf_xyz</div>')
                if url == 'https://api.bilibili.com/x/web-interface/nav':
                    raise requests.ConnectionError('nav offline after refresh')
                raise AssertionError(f'Unexpected GET: {url}')

            def post(self, url, data=None, timeout=12):
                if url == 'https://passport.bilibili.com/x/passport-login/web/cookie/refresh':
                    self.cookies.set('SESSDATA', 'rotated_sess_offline', domain='.bilibili.com', secure=True, expires=future)
                    self.cookies.set('bili_jct', 'rotated_csrf_offline', domain='.bilibili.com', expires=future)
                    return _FakeResponse({'code': 0, 'data': {'refresh_token': 'rotated_rt_offline'}})
                if url == 'https://passport.bilibili.com/x/passport-login/web/confirm/refresh':
                    return _FakeResponse({'code': 0, 'data': {}})
                raise AssertionError(f'Unexpected POST: {url}')

        payload = {
            'cookies': [
                {'name': 'SESSDATA', 'value': 'old_sess', 'domain': 'bilibili.com', 'path': '/', 'secure': True, 'hostOnly': False, 'expires': future},
                {'name': 'bili_jct', 'value': 'old_csrf', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': future},
            ],
            'meta': {'loginType': 'web', 'refreshToken': 'old_rt'},
            'force': False,
        }

        with mock.patch.object(requests, 'Session', RotatedThenOfflineSession):
            result = mac_auth.run_bili_refresh(payload)

        self.assertEqual(result['state'], 'offline')
        self.assertTrue(result['refreshed'])
        self.assertEqual(result['refreshStatus'], 'ok')
        self.assertEqual(result['meta']['refreshToken'], 'rotated_rt_offline')
        by_name = {c['name']: c['value'] for c in result['cookies']}
        self.assertEqual(by_name['SESSDATA'], 'rotated_sess_offline')
        self.assertEqual(by_name['bili_jct'], 'rotated_csrf_offline')
        self._assert_zero_files_written()

    def test_bili_logout_calls_exit_endpoint_in_memory(self):
        future = int(time.time()) + 86400
        posted = []

        class LogoutSession:
            def __init__(self):
                self.headers = {}
                self.cookies = _FakeCookieAdapter()

            def post(self, url, data=None, timeout=8):
                cookies = {c.name: c.value for c in self.cookies.jar}
                posted.append((url, dict(data or {}), cookies))
                return _FakeResponse({'code': 0})

        payload = {
            'cookies': [
                {'name': 'SESSDATA', 'value': 'sess_to_exit', 'domain': 'bilibili.com', 'path': '/', 'secure': True, 'hostOnly': False, 'expires': future},
                {'name': 'bili_jct', 'value': 'csrf_to_exit', 'domain': 'bilibili.com', 'path': '/', 'secure': False, 'hostOnly': False, 'expires': future},
            ]
        }

        with mock.patch.object(requests, 'Session', LogoutSession):
            res = mac_auth.run_bili_logout(payload)

        self.assertEqual(res, {'ok': True})
        self.assertEqual(len(posted), 1)
        url, data, cookies = posted[0]
        self.assertEqual(url, 'https://passport.bilibili.com/login/exit/v2')
        self.assertEqual(data, {'biliCSRF': 'csrf_to_exit'})
        self.assertEqual(cookies['SESSDATA'], 'sess_to_exit')
        self._assert_zero_files_written()

    def test_cli_browser_read_normalizes_and_deduplicates_cookies(self):
        now = time.time()
        future = now + 7200
        past = now - 60
        raw_cdp_cookies = [
            # Valid douyin login cookie (duplicate; second non-empty wins)
            {'name': 'sessionid', 'value': 'old_dy', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': future},
            {'name': 'sessionid', 'value': 'fresh_dy', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': future},
            # Empty duplicate after non-empty must NOT overwrite non-empty value
            {'name': 'sessionid', 'value': '', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': future},
            # Expired cookie must be dropped
            {'name': 'old_tok', 'value': 'dead', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': past},
            # Invalid __Secure- without secure=True must be dropped
            {'name': '__Secure-bad', 'value': 'v', 'domain': '.douyin.com', 'path': '/', 'secure': False, 'expires': future},
            # Invalid __Host- with leading dot (hostOnly=False) must be dropped
            {'name': '__Host-bad', 'value': 'v', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': future},
            # Valid __Host- with hostOnly=True, secure=True, path='/'
            {'name': '__Host-good', 'value': 'ok', 'domain': 'www.douyin.com', 'path': '/', 'secure': True, 'session': True},
            # Invalid value with semicolon must be dropped
            {'name': 'bad_val', 'value': 'a;b', 'domain': '.douyin.com', 'path': '/', 'secure': True, 'expires': future},
            # X cookies across both x.com and twitter.com
            {'name': 'auth_token', 'value': 'x_auth_val', 'domain': '.x.com', 'path': '/', 'secure': True, 'expires': future},
            {'name': 'ct0', 'value': 'tw_ct0_val', 'domain': '.twitter.com', 'path': '/', 'secure': True, 'expires': future},
            # Unrelated domain must be excluded
            {'name': 'other', 'value': 'ignore', 'domain': '.example.com', 'path': '/', 'secure': True, 'expires': future},
        ]

        profile_root = str(self.tmp / 'browser')
        with mock.patch.object(mac_browser, 'read_cookies', return_value=(raw_cdp_cookies, 'Chrome')):
            res = mac_auth.run_browser_read(profile_root, 'douyin,xiaohongshu,x')

        self.assertTrue(res['ok'])
        self.assertEqual(res['browser'], 'Chrome')
        self.assertEqual(res['hasLogin'], {'douyin': True, 'xiaohongshu': False, 'x': True})

        dy_by_name = {c['name']: c for c in res['sites']['douyin']}
        self.assertEqual(set(dy_by_name), {'sessionid', '__Host-good'})
        self.assertEqual(dy_by_name['sessionid']['value'], 'fresh_dy')
        self.assertEqual(dy_by_name['sessionid']['domain'], 'douyin.com')
        self.assertFalse(dy_by_name['sessionid']['hostOnly'])
        self.assertTrue(dy_by_name['__Host-good']['hostOnly'])
        self.assertIsNone(dy_by_name['__Host-good']['expires'])

        x_by_name = {c['name']: c for c in res['sites']['x']}
        self.assertEqual(set(x_by_name), {'auth_token', 'ct0'})
        self.assertEqual(x_by_name['ct0']['domain'], 'twitter.com')
        self.assertEqual(res['sites']['xiaohongshu'], [])

        # Cap at 256 cookies while keeping required + priority cookies.
        many = [{'name': f'extra_{i}', 'value': f'v{i}', 'domain': '.bilibili.com', 'path': '/', 'secure': False} for i in range(300)]
        many.append({'name': 'SESSDATA', 'value': 'must_keep', 'domain': '.bilibili.com', 'path': '/', 'secure': True})
        many.append({'name': 'buvid3', 'value': 'must_keep_b3', 'domain': '.bilibili.com', 'path': '/', 'secure': False})
        capped = mac_auth.normalize_cookies('bilibili', many, now=now)
        self.assertEqual(len(capped), 256)
        capped_names = {c['name'] for c in capped}
        self.assertIn('SESSDATA', capped_names)
        self.assertIn('buvid3', capped_names)

        # Busy browser returns structured browser_running error.
        with mock.patch.object(mac_browser, 'read_cookies', side_effect=mac_browser.BrowserBusyError('browser_running')):
            busy = mac_auth.run_browser_read(profile_root, 'douyin')
        self.assertEqual(busy['ok'], False)
        self.assertEqual(busy['error'], 'browser_running')

        # Subprocess smoke test of CLI entrypoint (-I -B).
        cli_script = Path(__file__).resolve().parents[1] / 'engine' / 'mac_auth.py'
        proc = subprocess.run(
            [sys.executable, '-I', '-B', str(cli_script), 'browser-info', '--profile-root', profile_root],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
            env={
                'HOME': str(self.tmp),
                'APPDATA': str(self.tmp),
                'LD_TEST_DISABLE_HOST_BROWSER': '1',
                'VD_MEDIA_LOOPBACK_ONLY': '1',
                'NO_PROXY': '*',
            },
        )
        self.assertEqual(proc.stderr, '')
        info = json.loads(proc.stdout.strip())
        self.assertEqual(info, {'available': False, 'browsers': [], 'selected': None, 'used': False, 'profileDir': None})
        self._assert_zero_files_written()


if __name__ == '__main__':
    unittest.main()
