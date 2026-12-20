"""Protocol checks use separate interpreter lifetimes and a private test home."""
from pathlib import Path
import json
import os
import select
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.library = self.home / 'Library'
        self.dest = self.home / '收件'
        self.dest.mkdir()
        self.runtime = ROOT

    def engine(self, library=True):
        args = [self.runtime / '.venv-macos/bin/python', '-I', '-B',
                self.runtime / 'macos/engine/media_engine.py']
        if library:
            args.extend(['--library', self.library, '--allow-loopback-samples'])
        p = self.enterContext(subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=dict(HOME=str(self.home), TMPDIR=str(self.home), PATH='', VD_MEDIA_LOOPBACK_ONLY='1'),
            bufsize=0))
        self.addCleanup(p.kill)
        p.events = []
        p.buffer = bytearray()
        hello = self.call(p, 'hello', major=1)['result']
        self.assertFalse(hello['credentials'])
        self.assertEqual('jobsV1' in hello['capabilities'], library)
        return p

    def read(self, p):
        while b'\n' not in p.buffer:
            self.assertTrue(select.select([p.stdout], [], [], 20)[0], 'protocol timeout')
            data = os.read(p.stdout.fileno(), 65536)
            self.assertTrue(data, 'unexpected EOF')
            p.buffer.extend(data)
        line, _, p.buffer = p.buffer.partition(b'\n')
        return json.loads(line)

    def call(self, p, method, **params):
        p.stdin.write(json.dumps(dict(id=1, method=method, params=params)).encode() + b'\n')
        while (reply := self.read(p)).get('event'):
            p.events.append(reply)
        return reply

    def stop(self, p):
        self.assertTrue(self.call(p, 'shutdown')['result'])
        self.assertEqual(p.wait(timeout=10), 0)

    def directory(self):
        st = self.dest.stat()
        return dict(directory=str(self.dest), directoryDevice=str(st.st_dev), directoryInode=str(st.st_ino))

    def test_preferences_across_sessions(self):
        legacy = self.engine(False)
        self.assertIn('error', self.call(legacy, 'openLibrary'))
        self.stop(legacy)
        p = self.engine()
        self.assertFalse(self.library.exists())
        self.assertIn('error', self.call(p, 'settings'))
        self.assertEqual(self.call(p, 'openLibrary')['result'], dict(version=1, naming='quality'))
        rival = self.engine()
        self.assertEqual(self.call(rival, 'openLibrary')['error']['code'], 'library_busy')
        self.stop(rival)
        saved = dict(self.directory(), naming='title', version=2)
        self.assertEqual(self.call(p, 'settings', **dict(saved, version=1))['result'], saved)
        self.assertEqual(self.call(p, 'settings', version=1, naming='quality')['error']['code'], 'stale_version')
        self.stop(p)
        p = self.engine()
        self.assertEqual(self.call(p, 'openLibrary')['result'], saved)
        self.dest.rename(self.home / 'old')
        self.dest.mkdir()
        self.assertEqual(self.call(p, 'settings', **saved)['error']['code'], 'unsafe_destination')
        self.assertEqual(self.call(p, 'settings', version=2, naming='quality')['result'],
                         dict(version=3, naming='quality'))
        self.stop(p)

    def test_invalid_library_never_reset(self):
        p = self.engine()
        self.assertIn('result', self.call(p, 'openLibrary'))
        self.stop(p)
        db = self.library / 'library.sqlite'
        for version, expected in ((9, 'library_newer'), (0, 'library_invalid')):
            con = sqlite3.connect(db)
            con.execute(f'PRAGMA user_version={version}')
            con.close()
            before = db.read_bytes()
            p = self.engine()
            self.assertEqual(self.call(p, 'openLibrary')['error']['code'], expected)
            self.stop(p)
            self.assertEqual(db.read_bytes(), before)
        db.write_bytes(b'not a database')
        p = self.engine()
        self.assertIn('error', self.call(p, 'openLibrary'))
        self.stop(p)
        self.assertEqual(db.read_bytes(), b'not a database')
        old = self.library.rename(self.home / 'moved')
        self.library.symlink_to(old)
        p = self.engine()
        self.assertEqual(self.call(p, 'openLibrary')['error']['code'], 'library_invalid')
        self.stop(p)

    def test_swapped_library_and_full_disk_abort(self):
        from macos.engine.media_library import Library, MediaError
        from contextlib import closing
        with closing(Library(self.library)) as library:
            with self.assertRaises(MediaError):
                with library.transaction() as db:
                    db.execute("UPDATE preferences SET version=7")
                    raise OSError(28, 'simulated full disk')
            self.assertEqual(library.settings()['version'], 1)
            self.library.rename(self.home / 'old')
            self.library.mkdir(mode=0o700)
            with self.assertRaises(MediaError):
                library.settings(dict(version=1, naming='title'))
            self.assertEqual(list(self.library.iterdir()), [])
