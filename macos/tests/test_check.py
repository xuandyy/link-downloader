"""Exercise the public command with disposable stand-ins for external suites."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from macos.scripts import check

MAC = Path(__file__).resolve().parents[1]
MODULES = {**check.MAC_REQUIRED, 'test_extra': ('Example.test_new',)}
TOTAL = sum(map(len, MODULES.values()))


def swift_log(names, count=None):
    lines = ["Test Suite 'All tests' started at noon"]
    for name in names:
        lines.extend([f"Test Case '-[{name}]' started.", f"Test Case '-[{name}]' passed (0.1 seconds)."])
    lines.extend(["Test Suite 'All tests' passed at noon",
                  f"    Executed {len(names) if count is None else count} tests, "
                  "with 0 failures (0 unexpected) in 1.000 (1.000) seconds"])
    return '\n'.join(lines) + '\n'


def result(output, code=0):
    return subprocess.CompletedProcess([], code, output)


class ReportTest(unittest.TestCase):
    def run_report(self, status, action):
        report = check.Report(None)
        with redirect_stdout(StringIO()) as log:
            action(report)
        output = log.getvalue()
        self.assertEqual(report.status, status, output)
        self.assertNotIn('secret', output)
        return output

    def test_missing_modules(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(check, 'ROOT', Path(tmp)):
            output = self.run_report(2, lambda report: report.mac_suites({}, quick=False))
            for name in check.MAC_REQUIRED:
                self.assertIn(f'Mac {name} 缺少测试模块', output)

    def test_missing_methods(self):
        for name, required in check.MAC_REQUIRED.items():
            for missing in required:
                with self.subTest(missing=missing):
                    cases = [case for case in required if case != missing] + ['Example.test_other']
                    log = ''.join(f"{case.split('.')[-1]} ({name}.{case}) ... ok\n" for case in cases)
                    run = result(log + f'Ran {len(cases)} tests in 0.1s\n\nOK')
                    output = self.run_report(2, lambda report: report.unittest_result(name, run, required, mac=True))
                    self.assertIn('缺少成功标记 ' + missing + '\n', output)

    def test_python_results(self):
        for run, status, reason in (
            (result("FAIL: test_new (extra.Example.test_new)\nsecret\nRan 1 test in 0.1s\nFAILED (failures=1)", 1),
             1, 'Example.test_new'),
            (result("ERROR: test_new (extra.Example.test_new)\nImportError: secret\n"
                    "Ran 1 test in 0.1s\nFAILED (errors=1)", 1), 2, 'ImportError'),
            (result("... skipped 'Windows 文件权限'\nRan 1 test in 0.1s\nOK (skipped=1)"), 2, '非预期跳过'),
            (result("Ran 0 tests in 0.1s\nOK"), 2, '无有效测试汇总'),
        ):
            follow = result('Ran 1 test in 0.1s\nOK')
            with patch.object(check.Report, 'command', side_effect=[run, follow]) as command, \
                    patch.object(check, 'MAC_REQUIRED', {}):
                output = self.run_report(status, lambda report: report.mac_suites(
                    {}, modules={'test_media_engine', 'test_runner'}))
                self.assertEqual(command.call_args.args[0], 'Mac test_runner')
            self.assertIn(reason, output)
            if status == 2:
                self.assertNotIn('行为失败', output)

    def test_upstream_skip_and_truncation(self):
        for run, message in (
            (result("... skipped '没有 node'\nRan 1 test in 0.1s\nOK (skipped=1)"), 'test_kernel 非预期跳过'),
            (result("Ran 1 test in 0.1s"), '无有效测试汇总'),
        ):
            output = self.run_report(2, lambda report: report.unittest_result('test_kernel', run, ()))
            self.assertIn(message, output)

    def swift(self, run, status=2):
        with patch.object(check.Report, 'command', side_effect=[result(''), run]):
            return self.run_report(status, lambda report: report.swift({}))

    def test_swift_evidence(self):
        names = sorted(check.SWIFT_REQUIRED)
        for missing in names:
            with self.subTest(missing=missing):
                output = self.swift(result(swift_log(check.SWIFT_REQUIRED - {missing})))
                self.assertIn('Swift 构建失败或缺少关键用例成功证据', output)
        log = swift_log(names)
        for invalid in ('', log.replace(names[0], 'Other.Test testOther'), log.rsplit('Test Suite', 1)[0],
                        swift_log(names, len(names)+1), swift_log(names + names[:1]),
                        log.replace('passed ', 'skipped ', 1), log.replace('started.', 'missing.', 1)):
            self.assertIn('Swift', self.swift(result(invalid)))

    def test_swift_failures(self):
        names = sorted(check.SWIFT_REQUIRED)[:2]
        log = ''.join(f"Test Case '-[{name}]' failed (0.1 seconds).\n/secret https://secret\n" for name in names)
        output = self.swift(result(log, 1), 1)
        for name in names:
            self.assertIn(f'行为失败 Swift {name}\n', output)

    def test_go_mixed(self):
        failed = result('--- FAIL: TestA/private-case (0s)\nFAIL pandl/b [build failed]', 1)
        with patch.object(check.Report, 'command', side_effect=[result(''), failed]):
            output = self.run_report(2, lambda report: report.go({'TMPDIR': '.'}))
        self.assertIn('行为失败 Go test TestA', output)
        self.assertIn('环境', output)
        self.assertNotIn('private-case', output)

    def test_go_rate_limit_reports_only_the_measured_duration(self):
        failed = result('--- FAIL: TestRateLimit (1.08s)\n'
                        '    download_test.go:524: 限速不准确：用时 1.056725958s\n'
                        '    download_test.go:524: 限速不准确：用时 1.1s secret\n'
                        '    download_test.go:525: secret\nFAIL pandl/internal/engine\n', 1)
        with patch.object(check.Report, 'command', side_effect=[result(''), failed]):
            output = self.run_report(1, lambda report: report.go({'TMPDIR': '.'}))
        self.assertIn('行为失败 Go test TestRateLimit', output)
        self.assertIn('1.056725958s', output)
        self.assertNotIn('1.1s', output)


class CheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commands = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        shutil.copy(MAC / 'check', cls.commands)
        fake = cls.commands / 'fake'
        fake.write_text(FAKE)
        fake.chmod(0o755)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Never discover the real checker tests recursively in a nested run.
        mac = self.root / 'macos'
        (mac / 'tests').mkdir(parents=True)
        (mac / 'scripts').mkdir()
        (mac / 'check').hardlink_to(self.commands / 'check')
        shutil.copy(MAC / 'scripts/runner.py', mac / 'scripts')
        shutil.copy(MAC / 'scripts/check.py', mac / 'scripts')
        (self.root / 'swift.log').write_text(swift_log(check.SWIFT_REQUIRED))
        for module, cases in MODULES.items():
            classes = {}
            for case in cases:
                cls, method = case.split('.')
                classes.setdefault(cls, []).append(method)
            with (mac / 'tests' / (module + '.py')).open('w') as fixture:
                fixture.write('import unittest\n')
                for cls, methods in classes.items():
                    fixture.write(f'class {cls}(unittest.TestCase):\n')
                    for method in methods:
                        fixture.write(f'    def {method}(self): pass\n')
        (self.root / 'pan').mkdir()
        (self.root / 'tools').mkdir()
        (self.root / 'tools/test_kernel.py').write_text(KERNEL)
        shutil.copy(MAC.parent / 'tools/release_check.py', self.root / 'tools')
        bin_dir = self.root / '.venv-macos/bin'
        bin_dir.mkdir(parents=True)
        for name in ('python', 'go', 'node', 'swift'):
            (bin_dir / name).hardlink_to(self.commands / 'fake')

    def environment(self, mode):
        path = str(self.root / ".venv-macos/bin") + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PATH=path, PYTHONPATH='bad', HTTP_PROXY='bad', https_proxy='bad', All_Proxy='bad',
                   no_proxy='localhost', NO_PROXY='localhost', SCENARIO=mode,
                   REAL_PYTHON=sys.executable, RECORD=str(self.root / 'calls'))
        return env

    def check(self, mode='', *args):
        return subprocess.run(['./macos/check', *args], cwd=self.root, env=self.environment(mode),
                              text=True, capture_output=True, timeout=20)

    def calls(self):
        return (self.root / 'calls').read_text().splitlines()

    def test_quick_check_with_unrelated_macos_package(self):
        external = self.root / 'external'
        (external / 'macos').mkdir(parents=True)
        (external / 'macos/__init__.py').touch()
        env = dict(self.environment(''), PYTHONPATH=str(external))
        result = subprocess.run(['./macos/check'], cwd=self.root, env=env,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('test_media_tools', result.stdout)

    def test_mac_discovers_new_modules_without_upstream_suites(self):
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f'Mac 通过 {TOTAL}，', result.stdout)
        self.assertIn('test_extra', result.stdout)
        self.assertNotIn('test_consistency', result.stdout)
        self.assertNotIn('Go test', result.stdout)

    def test_missing_environment(self):
        (self.root / '.venv-macos').rename(self.root / 'disabled')
        run = self.check()
        self.assertEqual(run.returncode, 2)
        self.assertIn('环境或检查器异常 请先运行 ./macos/bootstrap', run.stdout + run.stderr)

    def test_minimal_path(self):
        run = subprocess.run(['./macos/check', 'test_check'], cwd=self.root,
                             env=dict(self.environment(''), PATH='/usr/bin:/bin'),
                             capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('Mac test_check', run.stdout)
        self.assertIn('关键用例成功', run.stdout)
        self.assertNotIn('test_kernel', run.stdout)
        self.assertNotIn('Swift', run.stdout)

    def test_modules(self):
        path = self.root / 'macos/tests/test_check.py'
        method = check.MAC_REQUIRED['test_check'][0].split('.')[-1]
        path.write_text(path.read_text().replace(method, 'test_other'))
        run = self.check('', 'test_check', 'test_extra')
        self.assertEqual(run.returncode, 2)
        self.assertIn(check.MAC_REQUIRED['test_check'][0], run.stdout)
        self.assertIn('Mac test_extra', run.stdout)
        self.assertNotIn('test_runner', run.stdout)
        for args in [('unknown',), ('test_missing',), ('test_*',), ('test_check', 'mac')]:
            run = self.check('', *args)
            self.assertEqual(run.returncode, 2)
            self.assertIn('用法', run.stdout)

    def test_selected_cli_modules_share_a_fresh_build(self):
        run = self.check('', 'test_media_cli', 'test_window_protocol')
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertEqual(run.stdout.count('== Swift CLI =='), 1)
        self.assertLess(run.stdout.index('== Swift CLI =='), run.stdout.index('== Mac test_media_cli =='))
        self.assertIn('== Mac test_window_protocol ==', run.stdout)
        self.assertNotIn('== Swift ==', run.stdout)

    def test_missing_delivery_evidence(self):
        # Keep these examples independent of the list used to generate the fixtures.
        missing = {
            'test_media_cli': 'CLITest.test_delivered_despite_empty_output_list',
            'test_media_validation': 'MediaValidationTest.test_strict_decode_includes_second_audio',
        }
        for module, case in missing.items():
            path = self.root / 'macos/tests' / (module + '.py')
            path.write_text(path.read_text().replace(case.split('.')[1], 'test_other'))
        run = self.check('', *missing)
        self.assertEqual(run.returncode, 2)
        for case in missing.values():
            self.assertIn('缺少成功标记 ' + case, run.stdout)

    def test_failed_build_never_runs_tests_with_an_old_cli(self):
        run = self.check('build-fail', 'test_media_network', 'test_media_transfer', 'test_runner')
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout.count('== Swift CLI =='), 1)
        self.assertNotIn('== Mac test_media_network ==', run.stdout)
        self.assertNotIn('== Mac test_media_transfer ==', run.stdout)
        self.assertIn('== Mac test_runner ==', run.stdout)

    def test_swift_and_go(self):
        for mode, expected, other in [('swift', 'Swift CLI', 'Go test'), ('go', 'Go test', 'Swift')]:
            run = self.check('', mode)
            self.assertEqual(run.returncode, 0, run.stdout)
            self.assertIn(expected, run.stdout)
            self.assertNotIn(other, run.stdout)
            self.assertNotIn('test_kernel', run.stdout)
            self.assertNotIn('Mac test_', run.stdout)
        self.assertEqual(sum(line.startswith('swift test ') for line in self.calls()), 1)
        self.assertTrue(any('build --product media-cli' in line for line in self.calls()))
        name = min(check.SWIFT_REQUIRED)
        (self.root / 'swift.log').write_text(f"Test Case '-[{name}]' failed (0.1 seconds).\nsecret")
        run = self.check('', 'swift')
        self.assertEqual(run.returncode, 1)
        self.assertIn(f'行为失败 Swift {name}', run.stdout)
        self.assertNotIn('secret', run.stdout + run.stderr)

    def test_language_groups_report_broken_dependencies(self):
        for group in ('swift', 'go'):
            with self.subTest(group=group):
                run = self.check('mixed', group)
                self.assertEqual(run.returncode, 2, run.stdout)
                self.assertIn('== Python 3.13 ==', run.stdout)
                self.assertIn('环境或检查器异常 pip', run.stdout)

    def test_handshake_from_another_class_cannot_replace_the_required_test(self):
        path = self.root / 'swift.log'
        path.write_text(path.read_text().replace('MediaClientTests.MediaClientTests testRealHandshake',
                                                 'MediaClientTests.Other testRealHandshake'))
        run = self.check('', 'swift')
        self.assertEqual(run.returncode, 2)
        self.assertIn('Swift 构建失败或缺少关键用例成功证据', run.stdout)

    def test_suite_and_total_elapsed_time(self):
        result = self.check('fail')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r'test_kernel 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'Mac test_media_tools 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'总耗时 [0-9]+[.][0-9]+ 秒')

    def test_coverage(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f"Mac 通过 {len(MODULES['test_media_tools'])}，", result.stdout)
        self.assertIn('Mac test_media_tools', result.stdout)
        self.assertTrue(any('audit_281' in line for line in self.calls()))
        self.assertFalse(any('app_update' in line for line in self.calls()))
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f'Mac 通过 {TOTAL}，', result.stdout)
        for name in MODULES:
            self.assertEqual(result.stdout.count('== Mac ' + name + ' =='), 1)
        self.assertEqual([line for line in self.calls() if 'core_offline' in line],
                         ['-B tools/test_core_offline.py -v'])
        self.assertFalse(any('--cases' in line for line in self.calls()))
        self.assertTrue(any('app_update' in line for line in self.calls()))
        tags = check.TAGS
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

    def test_mixed_within_one_suite(self):
        result = self.check('suite-mixed')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('行为失败', result.stdout)
        self.assertIn('环境', result.stdout)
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

    def test_missing_core_success_still_runs_go(self):
        run = self.check('omit-core', 'full')
        self.assertEqual(run.returncode, 2)
        self.assertIn('缺少成功标记 FragFixTest.test_lost_network_is_not_missing', run.stdout)
        self.assertIn('Go 通过 1 个包', run.stdout)

    def test_outer_interrupt_waits_for_nested_process(self):
        (self.root / 'macos/tests/test_extra.py').write_text("""
import os, sys, unittest
from macos.scripts.runner import run

class Nested(unittest.TestCase):
    def test_worker(self):
        code = ("import os, signal, time, pathlib; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "pathlib.Path('ready').write_text(str(os.getpid())); time.sleep(6)")
        run([sys.executable, '-c', code], cwd='.', env=os.environ, timeout=10)
""")
        with subprocess.Popen(['./macos/check', 'test_extra'], cwd=self.root, env=self.environment(''),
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


FAKE = r"""#!/bin/sh
set -eu
if [ "${2:-}" = macos/scripts/check.py ]; then
    exec "$REAL_PYTHON" "$@"
fi
case "$0" in
    */swift) echo "swift $*" >> "$RECORD" ;;
    *) echo "$*" >> "$RECORD" ;;
esac
[ -z "${PYTHONPATH+x}" ] && [ "$NO_PROXY" = '*' ] && [ "$no_proxy" = '*' ] || exit 2
if env | grep -i '_proxy=' | grep -vE '^(NO_PROXY|no_proxy)='; then exit 2; fi
case "$1" in
    build) [ "$SCENARIO" != build-fail ]; exit ;;
    test|vet)
        if [ "$2" = --package-path ]; then cat swift.log; exit 0; fi
        [ "$GOPROXY" = off ] || exit 2
        echo "ok pandl/internal/example 0.1s"
        exit 0 ;;
    --version) [ "$SCENARIO" != node ]; exit ;;
esac
case "$2" in
    -m)
        if [ "$3" = unittest ]; then exec "$REAL_PYTHON" "$@"; fi
        if [ "$3" = pip ] && [ "$SCENARIO" = mixed ]; then exit 1; fi ;;
    tools/test_kernel.py)
        if [ "$SCENARIO" = interrupt ]; then kill -INT "$PPID"; fi
        exec "$REAL_PYTHON" "$@" ;;
esac
for name in ${VD_REQUIRED:-}; do
    if [ "$SCENARIO" = omit-core ] && [ "$name" = FragFixTest.test_lost_network_is_not_missing ]; then continue; fi
    echo "VD-OK $name"
done
echo 'Ran 100 tests in 0.1s

OK'
"""
