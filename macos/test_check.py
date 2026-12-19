"""Exercise the public command with disposable stand-ins for external suites."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).parent.resolve()


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(HERE, self.root / 'macos')
        (self.root / 'pan').mkdir()
        (self.root / 'tools').mkdir()
        shutil.copy(HERE.parent / 'tools/release_check.py', self.root / 'tools')
        bin_dir = self.root / '.venv-macos/bin'
        bin_dir.mkdir(parents=True)
        for name in ('python', 'go', 'node'):
            command = bin_dir / name
            command.write_text('#!/usr/bin/env python3\n' + FAKE)
            command.chmod(0o755)

    def check(self, mode='', *args):
        path = str(self.root / ".venv-macos/bin") + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PATH=path, HTTP_PROXY='bad', https_proxy='bad', All_Proxy='bad',
                   no_proxy='localhost', NO_PROXY='localhost', SCENARIO=mode,
                   RECORD=str(self.root / 'calls'))
        return subprocess.run(['./macos/check', *args], cwd=self.root, env=env,
                              text=True, capture_output=True, timeout=20)

    def calls(self):
        return (self.root / 'calls').read_text().splitlines()

    def test_isolation_and_single_core(self):
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([line for line in self.calls() if 'core_offline' in line],
                         ['-B tools/test_core_offline.py -v'])
        self.assertFalse(any('--cases' in line for line in self.calls()))

    def test_coverage(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(any('audit_281' in line for line in self.calls()))
        self.assertFalse(any('app_update' in line for line in self.calls()))
        result = self.check('', 'full')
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

    def test_mixed_within_one_suite(self):
        for mode in ('suite-mixed', 'go-mixed'):
            result = self.check(mode, 'full')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('行为失败', result.stdout)
            self.assertIn('环境', result.stdout)
            if mode == 'suite-mixed':
                self.assertIn('通过 0，失败 2', result.stdout)

    def test_timeout_continues(self):
        (self.root / 'macos/runner.py').write_text("""
import subprocess
def run(args, **kwargs):
    if "tools/test_kernel.py" in args:
        raise subprocess.TimeoutExpired(args, 1)
    return subprocess.run(args, capture_output=True, text=True, **kwargs)
""")
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn('命令超时 1', result.stdout)
        self.assertIn('audit_281', result.stdout)

    def test_broken_node_is_an_environment_error(self):
        result = self.check('node', 'full')
        self.assertEqual(result.returncode, 2)
        self.assertIn('PATH 中的 node', result.stdout)
        self.assertIn('test_core_offline', result.stdout)
        self.assertIn('Go test', result.stdout)

    def test_interrupt(self):
        self.assertEqual(self.check('interrupt').returncode, 130)


FAKE = r"""
import os, sys
with open(os.environ['RECORD'], 'a') as f:
    print(*sys.argv[1:], file=f)
assert {k:v for k,v in os.environ.items() if k.lower().endswith('_proxy')} == {'NO_PROXY':'*', 'no_proxy':'*'}
mode = os.environ['SCENARIO']
if mode == 'node' and sys.argv[1:] == ['--version']:
    sys.exit(1)
if sys.argv[1] in ('vet', 'test'):
    if mode == 'go-mixed' and sys.argv[1] == 'test':
        print('--- FAIL: TestA (0s)\nFAIL pandl/b [build failed]')
        sys.exit(1)
    assert os.environ['GOPROXY'] == 'off'
    print('ok\tpandl/internal/example\t0.1s')
    sys.exit()
if 'pip' in sys.argv and mode == 'mixed':
    sys.exit(1)
if 'tools/test_kernel.py' in sys.argv:
    if mode == 'suite-mixed':
        print('FAIL: test_a (A.test_a) (one)\nFAIL: test_a (A.test_a) (two)\nERROR: test_b (B.test_b)\nImportError: secret\nRan 2 tests in 0.1s\n\nFAILED (failures=2, errors=1)')
        sys.exit(1)
    if mode == 'interrupt':
        import signal
        os.kill(os.getppid(), signal.SIGINT)
    if mode in ('fail', 'mixed'):
        print('FAIL: test_failure (Example.test_failure)\nsecret\nRan 1 test in 0.1s\n\nFAILED (failures=1)')
        sys.exit(1)
if mode != 'omit' or 'tools/test_core_offline.py' not in sys.argv:
    for name in os.environ.get('VD_REQUIRED', '').split():
        print('VD-OK', name)
if mode == 'skip':
    print("test_foo (Case.test_foo) ... skipped '没有 node'\nRan 1 test in 0.1s\n\nOK (skipped=1)")
elif mode != 'truncated':
    print('Ran 100 tests in 0.1s\n\nOK')
"""
