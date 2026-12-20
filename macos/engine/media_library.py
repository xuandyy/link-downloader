"""The engine owns the only writer. A session lock also covers idle periods."""
from contextlib import contextmanager, ExitStack
import ctypes
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import threading

from macos.engine.media_core import MediaError


def volume(fd):
    # Darwin fgetattrlist(2), ATTR_VOL_INFO | ATTR_VOL_UUID. Device numbers
    # alone can be reassigned when a different volume mounts.
    attrs = struct.pack('HHIIIII', 5, 0, 0, 0x80040000, 0, 0, 0)
    buf = ctypes.create_string_buffer(20)
    if (ctypes.CDLL(None).fgetattrlist(fd, attrs, buf, len(buf), 0)
            or struct.unpack_from('I', buf)[0] != 20 or not any(buf.raw[4:])):
        raise MediaError('unsafe_destination')
    return buf.raw[4:].hex()


def identity(fd):
    info = os.fstat(fd)
    return [volume(fd), info.st_ino, info.st_birthtime]


def destination(params, root):
    path = params.get('directory')
    if not isinstance(path, str) or not os.path.isabs(path):
        raise MediaError('unsafe_destination')
    try:
        folder = Path(path)
        fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            st = os.fstat(fd)
            if (params.get('directoryDevice') != str(st.st_dev) or params.get('directoryInode') != str(st.st_ino)
                    or not os.access(path, os.W_OK | os.X_OK)
                    or not os.path.samestat(os.lstat(folder), st)
                    or any(part.samefile(root) for part in (folder, *folder.resolve().parents))):
                raise MediaError('unsafe_destination')
            if st.st_dev != root.stat().st_dev:
                raise MediaError('cross_device')
            return identity(fd)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        raise MediaError('unsafe_destination') from None


def private(fd, directory=False):
    st = os.fstat(fd)
    if (st.st_uid != os.getuid() or st.st_mode & 0o077 or
            not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
        raise MediaError('library_invalid')


class Library:
    def __init__(self, path, samples=False):
        self.root = Path(path)
        self.samples = samples
        self.lock = threading.RLock()
        self.handles = ExitStack()
        try:
            self._open()
        except BaseException as exc:
            self.close()
            if isinstance(exc, (OSError, sqlite3.Error, ValueError)):
                raise MediaError('library_invalid') from None
            raise

    def _open(self):
        if not self.root.is_absolute() or self.root.resolve() != self.root:
            raise MediaError('library_invalid')
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.folder = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        self.handles.callback(os.close, self.folder)
        private(self.folder, True)
        try:
            fcntl.flock(self.folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MediaError('library_busy') from None
        self.path = self.root / 'library.sqlite'
        new = not os.listdir(self.folder)
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if new:
            flags |= os.O_CREAT | os.O_EXCL
        self.file = os.open(self.path.name, flags, 0o600, dir_fd=self.folder)
        self.handles.callback(os.close, self.file)
        self.check()
        self.db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, isolation_level=None,
                                  check_same_thread=False, timeout=1)
        self.handles.callback(self.db.close)
        self.db.execute('PRAGMA trusted_schema=OFF')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA secure_delete=ON')
        self.db.execute('PRAGMA temp_store=MEMORY')
        with self.transaction() as db:
            key = json.dumps([identity(self.folder), identity(self.file)])
            if new:
                db.execute('CREATE TABLE preferences(owner TEXT PRIMARY KEY, version INTEGER, value TEXT)')
                db.execute('INSERT INTO preferences VALUES (?,1,?)', (key, '{"naming":"quality"}'))
                db.execute('PRAGMA user_version=1')
            else:
                version, = db.execute('PRAGMA user_version').fetchone()
                if version > 1:
                    raise MediaError('library_newer')
                if (version != 1 or db.execute('PRAGMA quick_check').fetchall() != [('ok',)]
                        or db.execute('SELECT owner FROM preferences').fetchall() != [(key,)]):
                    raise MediaError('library_invalid')

    def close(self):
        self.handles.close()

    def check(self):
        private(self.folder, True)
        private(self.file)
        for path, fd in ((self.root, self.folder), (self.path, self.file)):
            if not os.path.samestat(os.lstat(path), os.fstat(fd)):
                raise MediaError('library_invalid')
        for suffix in ('-journal', '-wal', '-shm'):
            try:
                st = os.stat(self.path.name + suffix, dir_fd=self.folder, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise MediaError('library_invalid')

    @contextmanager
    def transaction(self):
        with self.lock:
            try:
                self.check()
                self.db.execute('BEGIN IMMEDIATE')
                try:
                    yield self.db
                    self.check()
                    self.db.commit()
                except BaseException:
                    self.db.rollback()
                    raise
            except (OSError, sqlite3.Error, ValueError, TypeError):
                raise MediaError('library_write') from None

    def settings(self, params=None):
        with self.transaction() as db:
            version, raw = db.execute('SELECT version,value FROM preferences').fetchone()
            data = json.loads(raw)
            if params:
                if type(params.get('version')) is not int or params['version'] != version:
                    raise MediaError('stale_version')
                if params.get('naming') not in ('title', 'quality'):
                    raise MediaError('invalid_request')
                data = dict(naming=params['naming'])
                keys = ('directory', 'directoryDevice', 'directoryInode')
                if any(k in params for k in keys):
                    data['owner'] = destination(params, self.root)
                    data.update({k: params[k] for k in keys})
                version += 1
                db.execute('UPDATE preferences SET version=?,value=?', (version, json.dumps(data)))
            data.pop('owner', None)
            return dict(data, version=version)
