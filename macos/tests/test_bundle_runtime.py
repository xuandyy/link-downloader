"""Exercise the moved engine with only its private interpreter and tools."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from macos.tests import test_media_cli

ROOT = test_media_cli.ROOT
PYTHON = Path('.venv-macos/bin/python')


class BundleRuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        stage = home / 'stage'
        subprocess.run([ROOT / PYTHON, '-I', '-B', ROOT / 'macos/scripts/bundle_runtime.py', stage],
                       cwd=home, check=True, timeout=45)
        cls.runtime = stage.rename(home / '链接解析 移动后')
        # Exercise a first launch before instrumenting any file. The client
        # enforces its own handshake deadline independently of this watchdog.
        cls.launch = subprocess.check_output(
            [test_media_cli.CLI], cwd=cls.runtime, stdin=subprocess.DEVNULL, timeout=35,
            env=dict(HOME=str(home), APPDATA=str(home), TMPDIR=str(home),
                     PATH='', NO_PROXY='*', VD_MEDIA_LOOPBACK_ONLY='1'))

    def test_moved_launch(self):
        hello, stopped = map(json.loads, self.launch.splitlines())
        self.assertEqual(hello['result']['major'], 1)
        self.assertFalse(hello['result']['credentials'])
        self.assertEqual(stopped, dict(id=23, result=True))

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def move_tool(self, name):
        tool = self.runtime / 'ffmpeg' / name
        moved = tool.rename(tool.with_suffix('.original'))
        self.addCleanup(moved.replace, tool)
        return tool

    def test_private_python(self):
        subprocess.run([self.runtime / PYTHON, '-I', '-B', '-c', '''
from pathlib import Path
import sys
prefix = Path(sys.executable).parents[1]
assert Path(sys.prefix) == Path(sys.base_prefix) == prefix
assert all(Path(p).resolve().is_relative_to(prefix) for p in sys.path)
import ssl
from importlib.util import find_spec
from yt_dlp import dependencies
from yt_dlp_ejs.yt import solver
assert solver.core() and solver.lib()
assert dependencies.brotli and dependencies.requests and dependencies.Cryptodome.AES
assert dependencies.curl_cffi and dependencies.mutagen and dependencies.websockets
ca = Path(dependencies.requests.certs.where())
assert ca.resolve().is_relative_to(prefix) and ssl.create_default_context(cafile=ca).get_ca_certs()
assert not any(find_spec(name) for name in ('pip', 'PySide6', 'PyInstaller', 'setuptools', 'unittest'))
'''], cwd=self.home, env=dict(PATH='', HOME=str(self.home)), check=True, timeout=10)

    def client(self):
        client = test_media_cli.CLITest()
        self.addCleanup(client.doCleanups)
        client.home = self.home
        client.start(self.runtime)
        return client

    def test_relocated_merge(self):
        # Capture the parent of actual merge/probe invocations, excluding
        # version checks. exec preserves the command PID and media descriptors.
        traces = []
        for name in ('ffmpeg', 'ffprobe'):
            tool = self.move_tool(name)
            traces.append(tool.with_suffix('.trace'))
            tool.write_text("""#!/bin/sh
case " $* " in
    *" -i "*" -i "*|*" -show_entries "*)
        echo "$PPID $$" > "$0.trace"
        /bin/ps -ww -p "$PPID" -o command= >> "$0.trace"
        ;;
esac
exec "$0.original" "$@"
""")
            tool.chmod(0o700)
        client = self.client()
        engine = client.engine_pid()
        client.test_merge()
        client.cli.communicate(timeout=5)
        self.assertEqual(client.cli.returncode, 0)
        client.assert_gone(engine)
        for trace in traces:
            pids, command = trace.read_text().splitlines()
            self.assertEqual(Path(command.split(' -I ', 1)[0]).resolve(), self.runtime / PYTHON)
            self.assertIn(str(self.runtime / 'macos/engine/media_process.py'), command)
            for pid in pids.split():
                client.assert_gone(int(pid))

    def test_missing_probe(self):
        self.move_tool('ffprobe')
        client = self.client()
        item, = client.parse(client.samples().dash())
        rid = client.send('download', resultId=item['resultId'],
                          formatId=item['formats'][0]['formatId'], directory=str(self.home))
        self.assertEqual(client.receive(), dict(id=rid, error=dict(code='missing_tool', tool='ffprobe')))

    def test_private_resources(self):
        # Ship the engine without test fixtures or build scripts.
        mac = self.runtime / 'macos'
        self.assertEqual({entry.name for entry in mac.iterdir()}, {'engine'})
        self.assertTrue((mac / 'engine/media_engine.py').is_file())
        for path in self.runtime.rglob('*'):
            if path.is_symlink():
                self.assertTrue(path.resolve(strict=True).is_relative_to(self.runtime))
        for rel in (PYTHON, 'ffmpeg/ffmpeg', 'ffmpeg/ffprobe'):
            subprocess.run(['/usr/bin/codesign', '--verify', '--strict', self.runtime / rel],
                           check=True, timeout=10)

    def test_relocated_library(self):
        from macos.tests.test_media_library import LibraryTest
        client = LibraryTest()
        self.addCleanup(client.doCleanups)
        client.setUp()
        client.runtime = self.runtime
        client.test_preferences_across_sessions()
