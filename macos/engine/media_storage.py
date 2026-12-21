"""Darwin task storage. Names in the user's destination are never removed."""
from contextlib import contextmanager, ExitStack
import ctypes as c
import fcntl
import errno
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import threading
from uuid import uuid4

from macos.engine.media_core import MediaError

# Darwin sys/{acl,fcntl,stat}. Only our own staging directories carry this ACL.
# Denying add_file/add_subdirectory closes the final check/unlink window. Moves
# out are still possible, so a missing name must always fail closed.
_lib = c.CDLL(None, use_errno=True)
_ptr = c.c_void_p
for _function in ('filesec_init', 'acl_from_text', 'acl_get_fd', 'acl_to_text'):
    getattr(_lib, _function).restype = _ptr
_GROUP = b'!#acl 1\ngroup:ABCDEFAB-CDEF-ABCD-EFAB-CDEF0000000C:::deny:'
_MARK = _GROUP + b'writeextattr\n'
_LOCK = _GROUP + b'writeextattr,write,append\n'
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_guard = threading.RLock()


def _result(value):
    if value != 0:
        raise OSError(c.get_errno(), 'Darwin file operation failed')


def _exclusive(src_fd, src, dst_fd, dst):
    # RENAME_EXCL from <stdio.h>
    _result(_lib.renameatx_np(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 4))


@contextmanager
def _acl(value):
    pointer = _ptr(value)
    if not pointer:
        raise MediaError('unsafe_destination')
    try:
        yield pointer
    finally:
        _lib.acl_free(pointer)


def _text(acl):
    with _acl(_lib.acl_to_text(acl, None)) as data:
        return c.string_at(data)


def _private_folder(path, *, reuse=False):
    # Install the marker at creation, never adopt an unmarked existing folder.
    with _acl(_lib.acl_from_text(_MARK)) as marker:
        spec = _ptr(_lib.filesec_init())
        if not spec:
            raise MediaError('unsafe_destination')
        try:
            _result(_lib.filesec_set_property(spec, 4, c.byref(c.c_uint16(0o700))))
            _result(_lib.filesec_set_property(spec, 5, c.byref(marker)))
            try:
                _result(_lib.mkdirx_np(os.fsencode(path), spec))
            except FileExistsError:
                if not reuse:
                    raise
        finally:
            _lib.filesec_free(spec)
        fd = os.open(path, _DIRECTORY)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise MediaError('unsafe_destination')
            # Serialize with other engines before inspecting the transient ACL.
            # A crash releases flock, so only the exact interrupted marker may
            # be restored. Leave any unknown directory untouched.
            fcntl.flock(fd, fcntl.LOCK_EX)
            with _acl(_lib.acl_get_fd(fd)) as actual, _acl(_lib.acl_from_text(_LOCK)) as locked:
                if reuse and _text(actual) == _text(locked):
                    _result(_lib.acl_set_fd(fd, marker))
                elif _text(actual) != _text(marker):
                    raise MediaError('unsafe_destination')
            fcntl.flock(fd, fcntl.LOCK_UN)
            return fd
        except BaseException:
            os.close(fd)
            raise


@contextmanager
def _freeze(fd):
    with _acl(_lib.acl_get_fd(fd)) as previous, _acl(_lib.acl_from_text(_LOCK)) as locked:
        with _acl(_lib.acl_from_text(_MARK)) as marker:
            if _text(previous) != _text(marker):
                raise MediaError('ownership_changed')
        _result(_lib.acl_set_fd(fd, locked))
        try:
            yield
        finally:
            _result(_lib.acl_set_fd(fd, previous))


def _identity(s):
    return s.st_dev, s.st_ino, s.st_birthtime


def _same(path, fd):
    try:
        return os.path.samestat(os.stat(path), os.fstat(fd))
    except OSError:
        return False


def _copy(src, dst, *, checksum=True):
    digest = hashlib.sha256() if checksum else None
    while block := os.read(src, 1024 * 1024):
        if os.write(dst, block) != len(block):
            raise MediaError('short_write')
        if digest is not None:
            digest.update(block)
    os.lseek(dst, 0, os.SEEK_SET)
    return digest.digest() if digest is not None else None


def _destination_error(exc):
    if isinstance(exc, OSError) and exc.errno == errno.EXDEV:
        return 'cross_device'
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return 'insufficient_space'
    return 'unsafe_destination'


class Storage:
    def __init__(self, directory, scratch_parent=None):
        self.destination = Path(directory)
        root = Path(scratch_parent or tempfile.gettempdir()) / '.vd-media'
        self.folder = root / uuid4().hex
        self.files = {}
        self.resources = ExitStack()
        self.attempted = False
        self.published = None
        self.published_digest = None
        try:
            self.dest = self._own(os.open(directory, os.O_DIRECTORY | os.O_RDONLY))
            with _guard:
                self.root = self._own(_private_folder(root, reuse=True))
                if os.fstat(self.dest).st_dev != os.fstat(self.root).st_dev:
                    raise OSError(errno.EXDEV, 'cross-device')
                with self._serialized():
                    self.work = self._own(_private_folder(self.folder))
                    self._location()
        except (OSError, MediaError) as exc:
            self.close()
            raise MediaError(_destination_error(exc)) from None

    def _own(self, fd):
        self.resources.callback(os.close, fd)
        return fd

    @contextmanager
    def _serialized(self):
        with _guard:
            fcntl.flock(self.root, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(self.root, fcntl.LOCK_UN)

    def _location(self):
        if not _same(self.folder.parent, self.root) or not _same(self.folder, self.work):
            raise MediaError('ownership_changed')

    def _name(self, path):
        self._location()
        if Path(path).parent != self.folder or Path(path).name in ('', '..', '.'):
            raise MediaError('ownership_changed')
        return Path(path).name

    def create(self, path, mode=0o600):
        name = self._name(path)
        if name in self.files:
            raise MediaError('ownership_changed')
        try:
            fd = os.open(name, os.O_EXCL | os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                         mode, dir_fd=self.work)
        except FileExistsError:
            raise MediaError('ownership_changed') from None
        self.files[name] = _identity(os.fstat(fd))
        return fd

    def check(self, path, fd=None):
        name = self._name(path)
        try:
            st = os.stat(name, dir_fd=self.work, follow_symlinks=False)
        except OSError:
            raise MediaError('ownership_changed') from None
        if (st.st_nlink != 1 or self.files.get(name) != _identity(st)
                or (fd is not None and not os.path.samestat(st, os.fstat(fd)))):
            raise MediaError('ownership_changed')
        return st

    def open(self, path):
        name = self._name(path)
        self.check(path)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.work)
        try:
            self.check(path, fd)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def transfer(self, source, target):
        # Keep the original for recovery until the task settles. Never unlink
        # an unchecked source in order to turn a .part into a stream.
        with os.fdopen(self.open(source), 'rb') as src, os.fdopen(self.create(target), 'wb') as dst:
            digest = _copy(src.fileno(), dst.fileno())
            self.check(source, src.fileno())
            self.check(target, dst.fileno())
            return digest

    def publish(self, path, name, validate, prepare=None):
        if self.attempted:
            raise MediaError('unknown_outcome')
        if not name or name in ('.', '..') or Path(name).name != name:
            raise MediaError('unsafe_destination')
        candidate = self.folder / (uuid4().hex + '.ready')
        try:
            with os.fdopen(self.create(candidate, 0o400), 'w+b') as copy:
                fd = copy.fileno()
                with os.fdopen(self.open(path), 'rb') as src:
                    expected = _copy(src.fileno(), fd)
                # A decoder and its descendants never inherit a write-capable
                # descriptor for the independent publication copy.
                with os.fdopen(self.open(candidate), 'rb') as reader:
                    validate(reader.fileno())
                if prepare:
                    os.fsync(fd)
                with _freeze(self.work):
                    stem, ext = os.path.splitext(name)
                    for n in range(1, 10001):
                        target = name if n == 1 else f'{stem} ({n}){ext}'
                        # A dir_fd rename can succeed even when the full path
                        # (including a collision suffix) is too long to open.
                        result = self.destination / target
                        try:
                            os.lstat(result)
                        except FileNotFoundError:
                            pass
                        else:
                            continue
                        if prepare:
                            prepare(target, fd, expected)
                        self.check(candidate, fd)
                        self.check(path)
                        if not _same(self.destination, self.dest):
                            raise MediaError('unsafe_destination')
                        try:
                            _exclusive(self.work, candidate.name, self.dest, target)
                        except FileExistsError:
                            continue
                        self.attempted = True
                        del self.files[candidate.name]
                        os.fchmod(fd, 0o600)
                        if prepare:
                            os.fsync(fd)
                            os.fsync(self.dest)
                        if (not _same(self.destination, self.dest)
                                or not os.path.samestat(os.stat(target, dir_fd=self.dest,
                                                              follow_symlinks=False), os.fstat(fd))):
                            raise MediaError('unknown_outcome')
                        stamp = os.fstat(fd)
                        # chmod makes the published object writable. Do not
                        # adopt a concurrent edit as the confirmation baseline.
                        os.lseek(fd, 0, os.SEEK_SET)
                        if hashlib.file_digest(copy, 'sha256').digest() != expected:
                            raise MediaError('unknown_outcome')
                        self.published = (target, self._own(os.dup(fd)), stamp)
                        self.confirm()
                        self.published_digest = expected
                        return result
                    raise MediaError('unsafe_destination')
        except OSError as exc:
            code = 'unknown_outcome' if self.attempted else _destination_error(exc)
            raise MediaError(code) from exc

    def confirm(self, *, for_delivery=False):
        if self.published:
            name, fd, expected = self.published
            try:
                st = os.stat(name, dir_fd=self.dest, follow_symlinks=False)
                if for_delivery:
                    # The client reopens by full path, not by directory handle.
                    actual = os.lstat(self.destination / name)
                    if not os.path.samestat(st, actual) or self.published_digest is None:
                        raise MediaError('unknown_outcome')
                    st = actual
                if (_same(self.destination, self.dest) and os.path.samestat(st, os.fstat(fd))
                        and st.st_size == expected.st_size and st.st_mtime_ns == expected.st_mtime_ns
                        and st.st_ctime_ns == expected.st_ctime_ns and st.st_nlink == 1):
                    return
            except OSError:
                pass
        raise MediaError('unknown_outcome')

    def receipt(self):
        import base64
        self.confirm(for_delivery=True)
        name, _, stamp = self.published
        identity = dict(device=stamp.st_dev, inode=stamp.st_ino, size=stamp.st_size,
                        modified=stamp.st_mtime_ns, changed=stamp.st_ctime_ns)
        return dict(status='delivered', path=str(self.destination / name), identity=identity,
                    sha256=base64.b64encode(self.published_digest).decode('ascii'))

    def cleanup(self):
        try:
            self._location()
            with _freeze(self.work):
                for name in list(self.files):
                    try:
                        self.check(self.folder / name)
                        os.unlink(name, dir_fd=self.work)
                        del self.files[name]
                    except (MediaError, OSError):
                        continue
                if self.files or os.listdir(self.work):
                    return False
            with self._serialized(), _freeze(self.root):
                self._location()
                os.rmdir(self.folder.name, dir_fd=self.root)
            return True
        except (MediaError, OSError):
            return False

    def close(self):
        self.resources.close()


def publication(directory, target, fd, digest, summary):
    """Evidence applicable both before and after the exclusive rename."""
    from macos.engine.media_library import identity
    st = os.fstat(fd)
    return dict(name=target, directory=identity(directory), file=identity(fd), size=st.st_size,
                modified=st.st_mtime_ns, digest=digest.hex(), summary=summary)


def reconcile(job, stopped):
    """Hold verified files open until the entire set has finished hashing."""
    intent = job['intent']
    plan = intent.get('subtitlePlan', [])
    with ExitStack() as handles:
        def inspect(candidate):
            try:
                return handles.enter_context(_verify(job, candidate, stopped))
            except (MediaError, OSError):
                if not plan or stopped.is_set():
                    raise
                return None

        def confirm(check, fallback):
            try:
                return check() if check else fallback
            except (MediaError, OSError):
                if not plan:
                    raise
                return fallback

        video = inspect(intent)
        tracks = [inspect(t['intent']) if 'intent' in t else None for t in plan]

        # Hashing a later file gives the user time to move or edit an earlier
        # one. Recheck every name against its pinned descriptor before reporting.
        results = []
        for track, check in zip(plan, tracks):
            fallback = {key: value for key, value in track.items() if key != 'intent'}
            results.append(confirm(check, fallback))
        # A missing video blocks history, not sidecar inspection.
        receipt = confirm(video, dict(status='failed', code='unknown_outcome'))
        if stopped.is_set():
            raise MediaError('unknown_outcome')
        if results:
            receipt['subtitleResults'] = results
        return receipt


@contextmanager
def _verify(job, intent, stopped):
    from macos.engine.media_library import identity
    import base64
    name = intent['name']
    path = Path(job['directory']) / name
    if Path(name).name != name or name in ('', '.', '..'):
        raise MediaError('unknown_outcome')
    with ExitStack() as stack:
        folder = os.open(job['directory'], _DIRECTORY)
        stack.callback(os.close, folder)
        if identity(folder) != intent['directory'] or intent['directory'] != job['owner']:
            raise MediaError('unknown_outcome')
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        stack.callback(os.close, fd)
        initial = os.fstat(fd)

        def check():
            st = os.lstat(path)
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid()
                    or stat.S_IMODE(st.st_mode) not in (0o400, 0o600)
                    or not os.path.samestat(st, initial) or st.st_ctime_ns != initial.st_ctime_ns
                    or identity(fd) != intent['file'] or st.st_size != intent['size']
                    or st.st_mtime_ns != intent['modified']
                    or not os.path.samestat(os.lstat(path.parent), os.fstat(folder))):
                raise MediaError('unknown_outcome')
            return st

        check()
        digest = hashlib.sha256()
        while chunk := os.read(fd, 1024 * 1024):
            if stopped.is_set():
                raise MediaError('unknown_outcome')
            digest.update(chunk)
        if digest.hexdigest() != intent['digest'] or stopped.is_set():
            raise MediaError('unknown_outcome')

        def confirm():
            st = check()
            return dict(status='delivered', path=str(path), sha256=base64.b64encode(digest.digest()).decode(),
                        identity=dict(device=st.st_dev, inode=st.st_ino, size=st.st_size,
                                      modified=st.st_mtime_ns, changed=st.st_ctime_ns), **intent['summary'])

        yield confirm
