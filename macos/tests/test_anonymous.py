"""Probe the real anonymous process with fake legacy data and no GUI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ENGINE = Path(__file__).resolve().parents[1] / 'engine/media_engine.py'
PROBE = r"""
import os, runpy, sys
from pathlib import Path
old = os.environ['APPDATA']
root = Path(sys.argv[1]).parents[2]
blocked = [old] + [os.path.join(folder, name)
                   for folder in (root, os.path.join(root,'dist','链接解析下载器'),
                                  os.path.join(root,'dist','视频解析下载器'))
                   for name in ('config.json','history.db','cookies','avatar')]
def private(path):
    return isinstance(path, (str, bytes)) and os.path.abspath(os.fsdecode(path)).startswith(tuple(blocked))
# Python does not emit audit events for os.stat (including isfile).
def monitor(fn):
    def checked(path, *args, **kwargs):
        if private(path):
            os._exit(84)
        return fn(path, *args, **kwargs)
    return checked
os.stat, os.lstat = monitor(os.stat), monitor(os.lstat)
def guard(event, args):
    if event == 'import' and args[0].startswith(('PySide', 'PyQt', 'qtpy')):
        os._exit(81)
    if event in ('socket.connect', 'subprocess.Popen'):
        os._exit(82)
    if event in ('open', 'os.listdir', 'os.scandir', 'os.remove', 'os.rename') :
        if private(args[0]):
            os._exit(83)
sys.addaudithook(guard)
runpy.run_path(sys.argv[1], run_name='__main__')
assert 'app.core' in sys.modules
store = sys.modules['app.secure_store']
assert not store.available()
for action, args in [(store.read, (os.path.join(old, "cookies"),)),
                     (store.write, (os.path.join(old, "cookies"), b"fake"))]:
    try:
        action(*args)
    except OSError:
        continue
    raise AssertionError("credential access enabled")
for call, data in [(store.protect,b'fake'), (store.unprotect,b'VDS0fake')]:
    try:
        call(data)
    except OSError:
        continue
    raise AssertionError('plaintext fallback')
"""


class AnonymousTest(unittest.TestCase):
    def test_no_legacy_access(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp, 'old')
            pending = home / 'VideoDownloader/import_pending/config.json'
            pending.parent.mkdir(parents=True)
            pending.write_text('{"proxy":"fake-secret"}')
            result = subprocess.run(
                [sys.executable, '-I', '-B', '-c', PROBE, str(ENGINE)],
                cwd=temp, env=dict(APPDATA=str(home), HOME=str(home), TMPDIR=temp, NO_PROXY='*'),
                input=b'{"id":1,"method":"hello","params":{"major":1}}\n',
                capture_output=True, timeout=12)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(b'fake-secret', result.stdout + result.stderr)
            self.assertEqual(pending.read_text(), '{"proxy":"fake-secret"}')
            hello = json.loads(result.stdout)['result']
            self.assertIn('anonymous', hello['capabilities'])
            self.assertIs(hello['credentials'], False)
