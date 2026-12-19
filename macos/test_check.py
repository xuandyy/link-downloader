"""Exercise the public command with disposable stand-ins for external suites."""
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).parent.resolve()


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Never discover the real checker tests recursively in a nested run.
        (self.root / 'macos').mkdir()
        for filename in ('check', 'runner.py'):
            shutil.copy(HERE / filename, self.root / 'macos')
        for module, case in (
            ('bootstrap', 'BootstrapTest.test_failed_rebuild_restores_previous_environment'),
            ('check', 'CheckTest.test_failure_and_mixed'),
            ('runner', 'RunnerTests.test_timeout_kills_stubborn_descendant_but_spares_sibling'),
            ('media_tools', 'MediaToolsTest.test_check_does_not_install'),
            ('media_engine', 'MediaEngineTest.test_shutdown_without_eof'),
            ('anonymous', 'AnonymousTest.test_no_legacy_access'),
            ('media_cli', 'CLITest.test_kill_client test_single_file test_merge test_cancel_replaced_part '
                          'test_parallel_same_name test_disconnect_while_merging test_replaced_merge_input '
                          'test_resident_session'),
            ('extra', 'Example.test_new'),
        ):
            cls, method = case.split('.')
            (self.root / f'macos/test_{module}.py').write_text(
                f'import unittest\nclass {cls}(unittest.TestCase):\n' +
                ''.join(f'    def {name}(self): pass\n' for name in method.split()))
        (self.root / 'pan').mkdir()
        (self.root / 'tools').mkdir()
        (self.root / 'tools/test_kernel.py').write_text(KERNEL)
        shutil.copy(HERE.parent / 'tools/release_check.py', self.root / 'tools')
        bin_dir = self.root / '.venv-macos/bin'
        bin_dir.mkdir(parents=True)
        for name in ('python', 'go', 'node', 'swift'):
            command = bin_dir / name
            command.write_text('#!/usr/bin/env python3\n' + FAKE)
            command.chmod(0o755)

    def environment(self, mode):
        path = str(self.root / ".venv-macos/bin") + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PATH=path, HTTP_PROXY='bad', https_proxy='bad', All_Proxy='bad',
                   no_proxy='localhost', NO_PROXY='localhost', SCENARIO=mode,
                   REAL_PYTHON=sys.executable, RECORD=str(self.root / 'calls'))
        return env

    def check(self, mode='', *args):
        return subprocess.run(['./macos/check', *args], cwd=self.root, env=self.environment(mode),
                              text=True, capture_output=True, timeout=20)

    def calls(self):
        return (self.root / 'calls').read_text().splitlines()

    def test_mac_discovers_new_modules_without_upstream_suites(self):
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Mac 通过 15', result.stdout)
        self.assertIn('test_extra', result.stdout)
        self.assertNotIn('test_consistency', result.stdout)
        self.assertNotIn('Go test', result.stdout)

    def test_mac_failure_skip_and_empty_module_are_visible(self):
        path = self.root / 'macos/test_extra.py'
        for body, status, message in (
                ("self.fail('secret')", 1, "Example.test_new"),
                ("self.skipTest('Windows 文件权限')", 2, "非预期跳过"),
                (None, 2, "无有效测试汇总")):
            with self.subTest(body=body):
                path.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                                f"    def test_new(self): {body}\n" if body else "")
                result = self.check('', 'mac')
                self.assertEqual(result.returncode, status, result.stdout)
                self.assertIn(message, result.stdout)
                self.assertIn('Mac test_runner', result.stdout)
                self.assertNotIn('secret', result.stdout + result.stderr)

    def test_mac_import_error_is_not_a_behavior_failure(self):
        (self.root / 'macos/test_extra.py').write_text("raise ImportError('secret')\n")
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('ImportError', result.stdout)
        self.assertNotIn('secret', result.stdout + result.stderr)

    def test_missing_media_protocol_suite(self):
        (self.root / "macos/test_media_engine.py").unlink()
        result = self.check("", "mac")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("test_media_engine", result.stdout)

    def test_missing_mac_module_or_critical_method(self):
        path = self.root / 'macos/test_runner.py'
        path.rename(path.with_suffix('.disabled'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('test_runner', result.stdout)
        path.write_text('import unittest\nclass RunnerTests(unittest.TestCase):\n    def test_other(self): pass\n')
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('test_timeout_kills_stubborn_descendant_but_spares_sibling', result.stdout)

    def test_isolation_and_single_core(self):
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([line for line in self.calls() if 'core_offline' in line],
                         ['-B tools/test_core_offline.py -v'])
        self.assertFalse(any('--cases' in line for line in self.calls()))

    def test_suite_and_total_elapsed_time(self):
        result = self.check('fail')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r'test_kernel 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'Mac test_media_tools 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'总耗时 [0-9]+[.][0-9]+ 秒')

    def test_swift_suite_runs_once_and_reports_failure(self):
        result = self.check('swift-fail', 'mac')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(sum(line.startswith('swift test ') for line in self.calls()), 1)
        self.assertIn('Swift', result.stdout)
        self.assertNotIn('secret', result.stdout)

    def test_swift_missing_evidence(self):
        self.assertEqual(self.check('swift-empty', 'mac').returncode, 2)

    def test_swift_requires_complete_summary_and_critical_class(self):
        for mode in ('swift-other-class', 'swift-truncated', 'swift-count', 'swift-omit'):
            with self.subTest(mode=mode):
                result = self.check(mode, 'mac')
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn('Swift', result.stdout)

    def test_missing_delivery_evidence(self):
        path = self.root / 'macos/test_media_cli.py'
        path.write_text(path.read_text().replace('test_single_file', 'test_other'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('CLITest.test_single_file', result.stdout)

    def test_missing_resident_session_evidence(self):
        path = self.root / 'macos/test_media_cli.py'
        path.write_text(path.read_text().replace('test_resident_session', 'test_other'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('CLITest.test_resident_session', result.stdout)

    def test_coverage(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Mac 通过 1', result.stdout)
        self.assertIn('Mac test_media_tools', result.stdout)
        self.assertTrue(any('audit_281' in line for line in self.calls()))
        self.assertFalse(any('app_update' in line for line in self.calls()))
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Mac 通过 15', result.stdout)
        for name in ('bootstrap', 'check', 'media_engine', 'media_tools', 'runner', 'anonymous', 'media_cli', 'extra'):
            self.assertEqual(result.stdout.count('== Mac test_' + name + ' =='), 1)
        self.assertTrue(any('app_update' in line for line in self.calls()))
        tags = runpy.run_path(str(self.root / 'tools/release_check.py'))['TAGS']
        for verb in ('vet', 'test'):
            args, = [line for line in self.calls() if line.startswith(verb + ' ')]
            flags = args.split()
            self.assertEqual(flags[1:1 + len(tags)], tags)
            self.assertEqual(flags.count('-tags'), 1)
            self.assertIn('-mod=readonly', args)
            self.assertIn('./...', args)

    def test_failure_and_mixed(self):
        for mode, code in [('fail', 1), ('mixed', 2)]:
            result = self.check(mode)
            self.assertEqual(result.returncode, code, result.stdout)
            self.assertIn('Example.test_failure', result.stdout)
            self.assertNotIn('secret', result.stdout + result.stderr)
            self.assertIn('audit_281', result.stdout)
            if mode == 'mixed':
                self.assertIn('环境', result.stdout)
                self.assertIn('行为', result.stdout)

    def test_missing_success_or_unexpected_skip(self):
        for mode in ('omit', 'skip', 'truncated'):
            result = self.check(mode, 'full')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('Go test', result.stdout)
            if mode == 'skip':
                self.assertIn('test_kernel 非预期跳过', result.stdout)

    def test_mixed_within_one_suite(self):
        for mode in ('suite-mixed', 'go-mixed'):
            result = self.check(mode, 'full')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('行为失败', result.stdout)
            self.assertIn('环境', result.stdout)
            if mode == 'go-mixed':
                self.assertIn('Go test TestA', result.stdout)
                self.assertNotIn('private-case', result.stdout)
            if mode == 'suite-mixed':
                self.assertIn('通过 0，失败 2', result.stdout)

    def test_timeout_continues(self):
        (self.root / 'tools/test_kernel.py').write_text("import time; time.sleep(4)\n")
        env = dict(self.environment(''), MAC_CHECK_TIMEOUT='2')
        result = subprocess.run(['./macos/check'], cwd=self.root, env=env, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn('test_kernel 超时', result.stdout)
        self.assertIn('命令超时 1', result.stdout)
        self.assertIn('audit_281', result.stdout)

    def test_broken_node_is_an_environment_error(self):
        result = self.check('node', 'full')
        self.assertEqual(result.returncode, 2)
        self.assertIn('PATH 中的 node', result.stdout)
        self.assertIn('test_core_offline', result.stdout)
        self.assertIn('Go test', result.stdout)

    def test_outer_interrupt_waits_for_nested_process(self):
        (self.root / 'macos/test_extra.py').write_text("""
import os, sys, unittest
from runner import run

class Nested(unittest.TestCase):
    def test_worker(self):
        code = ("import os, signal, time, pathlib; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "pathlib.Path('ready').write_text(str(os.getpid())); time.sleep(6)")
        run([sys.executable, '-c', code], cwd='.', env=os.environ, timeout=10)
""")
        with subprocess.Popen(['./macos/check', 'mac'], cwd=self.root, env=self.environment(''),
                              stdout=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + 8
                ready = self.root / 'ready'
                while not ready.exists() or not ready.read_text():
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                pid = int(ready.read_text())
                proc.send_signal(signal.SIGINT)
                self.assertEqual(proc.wait(timeout=5), 130)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_interrupt(self):
        self.assertEqual(self.check('interrupt').returncode, 130)


# A real unittest process supplies the format, counts, stack traces and exit code.
KERNEL = """
import os, unittest

class Example(unittest.TestCase):
    def test_failure(self):
        mode = os.environ['SCENARIO']
        if mode == 'skip':
            self.skipTest('没有 node')
        if mode == 'suite-mixed':
            for n in (1, 2):
                with self.subTest(n=n):
                    self.fail('secret')
        if mode in ('fail', 'mixed'):
            self.fail('secret')

    def test_import(self):
        if os.environ['SCENARIO'] == 'suite-mixed':
            raise ImportError('secret')

unittest.main()
"""


FAKE = r"""
import os, sys
with open(os.environ['RECORD'], 'a') as f:
    print(*(['swift'] if '--package-path' in sys.argv else []), *sys.argv[1:], file=f)
assert {k:v for k,v in os.environ.items() if k.lower().endswith('_proxy')} == {'NO_PROXY':'*', 'no_proxy':'*'}
if sys.argv[1:3] == ['-B', '-m'] and sys.argv[3] == 'unittest':
    os.execv(os.environ['REAL_PYTHON'], [os.environ['REAL_PYTHON'], *sys.argv[1:]])
mode = os.environ['SCENARIO']
if mode == 'node' and sys.argv[1:] == ['--version']:
    sys.exit(1)
if '--package-path' in sys.argv:
    if 'build' in sys.argv:
        sys.exit()
    if mode == 'swift-empty':
        sys.exit()
    if mode == 'swift-fail':
        print("Test Case '-[MediaClientTests.MediaClientTests testRealHandshake]' failed (0.082 seconds).")
        print("secret")
        sys.exit(1)
    names = ['testRealHandshake', 'testFragmentAndMultipleLines', 'testKilledEngineAndExplicitRestart',
             'testInvalidShutdownIsRejectedAndSessionContinues', 'testFrameLimitAlsoAppliesToTerminatedLines',
             'testMissingToolDetails', 'testIncompleteDelivery']
    if mode == 'swift-omit':
        names.pop()
    print("Test Suite 'All tests' started at 2026-01-01 01:02:03.000.")
    for name in names:
        cls = 'Other' if mode == 'swift-other-class' else 'MediaClientTests'
        print(f"Test Case '-[MediaClientTests.{cls} {name}]' started.")
        print(f"Test Case '-[MediaClientTests.{cls} {name}]' passed (0.082 seconds).")
    if mode != 'swift-truncated':
        count = len(names) + (mode == 'swift-count')
        print("Test Suite 'All tests' passed at 2026-01-01 01:02:04.000.")
        print(f"    Executed {count} tests, with 0 failures (0 unexpected) in 1.000 (1.000) seconds")
    sys.exit()
if sys.argv[1] in ('vet', 'test'):
    if mode == 'go-mixed' and sys.argv[1] == 'test':
        print('--- FAIL: TestA/private-case (0s)\nFAIL pandl/b [build failed]')
        sys.exit(1)
    assert os.environ['GOPROXY'] == 'off'
    print('ok\tpandl/internal/example\t0.1s')
    sys.exit()
if 'pip' in sys.argv and mode == 'mixed':
    sys.exit(1)
if 'tools/test_kernel.py' in sys.argv:
    if mode == 'interrupt':
        import signal
        os.kill(os.getppid(), signal.SIGINT)
    if mode != 'truncated':
        os.execv(os.environ['REAL_PYTHON'], [os.environ['REAL_PYTHON'], *sys.argv[1:]])
if mode != 'omit' or 'tools/test_core_offline.py' not in sys.argv:
    for name in os.environ.get('VD_REQUIRED', '').split():
        print('VD-OK', name)
if mode != 'truncated':
    print('Ran 100 tests in 0.1s\n\nOK')
"""
