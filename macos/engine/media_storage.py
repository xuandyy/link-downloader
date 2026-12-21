"""Darwin task storage. Names in the user's destination are never removed."""
from contextlib import contextmanager, ExitStack
import ctypes as c
import errno
import hashlib
import os
from pathlib import Path
import stat
import tempfile
from uuid import uuid4

from macos.engine.media_core import MediaError

_lib = c.CDLL(None, use_errno=True)
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _exclusive(src_fd, src, dst_fd, dst):
    # Darwin RENAME_EXCL. Both internal moves and final delivery are no-clobber.
    if _lib.renameatx_np(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 4):
        raise OSError(c.get_errno(), 'exclusive rename failed')


def _private_folder(path, *, parent=None):
    try:
        os.mkdir(path, 0o700, dir_fd=parent)
    except FileExistsError:
        if parent is not None:  # Every task needs a newly created workspace.
            raise
    fd = os.open(path, _DIRECTORY, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise MediaError('unsafe_destination')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _identity(s):
    return s.st_dev, s.st_ino, s.st_birthtime


def _same(path, fd):
    try:
        return os.path.samestat(os.lstat(path), os.fstat(fd))
    except OSError:
        return False


def _copy(src, dst):
    # Resume works on a new copy until the prior checkpoint can be retired.
    while block := os.read(src, 1024 * 1024):
        if os.write(dst, block) != len(block):
            raise MediaError('short_write')
    os.lseek(dst, 0, os.SEEK_SET)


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
            self.dest = self._own(os.open(directory, _DIRECTORY))
            self.root = self._own(_private_folder(root))
            if os.fstat(self.dest).st_dev != os.fstat(self.root).st_dev:
                raise OSError(errno.EXDEV, 'cross-device')
            self.work = self._own(_private_folder(self.folder.name, parent=self.root))
            self._location()
        except (OSError, MediaError) as exc:
            self.close()
            raise MediaError(_destination_error(exc)) from None

    def _own(self, fd):
        self.resources.callback(os.close, fd)
        return fd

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
        identity = _identity(st)
        if (st.st_nlink != 1 or self.files.get(name) not in (identity, identity + (st.st_size, st.st_mtime_ns))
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

    def seal(self, path):
        """Pin the completed size and modification time once the writer stops."""
        st = self.check(path)
        self.files[Path(path).name] = _identity(st) + (st.st_size, st.st_mtime_ns)

    def transfer(self, source, target):
        old, new = self._name(source), self._name(target)
        if new in self.files:
            raise MediaError('ownership_changed')
        self.seal(source)
        try:
            _exclusive(self.work, old, self.work, new)
        except FileExistsError:
            raise MediaError('ownership_changed') from None
        except OSError as exc:
            raise MediaError(_destination_error(exc)) from None
        self.files[new] = self.files.pop(old)
        self.check(target)

    def publish(self, path, name, validate, prepare=None, *, digest=None):
        if self.attempted:
            raise MediaError('unknown_outcome')
        if not name or name in ('.', '..') or Path(name).name != name:
            raise MediaError('unsafe_destination')
        try:
            self.seal(path)
            with os.fdopen(self.open(path), 'rb') as src:
                fd = src.fileno()
                validate(fd)
                st = self.check(path, fd)
                if digest is None:
                    src.seek(0)
                    digest = hashlib.file_digest(src, 'sha256').digest()
                if stat.S_IMODE(st.st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
                if prepare:
                    os.fsync(fd)
                stem, ext = os.path.splitext(name)
                for n in range(1, 10001):
                    target = name if n == 1 else f'{stem} ({n}){ext}'
                    # Check the full path length before recording the intent.
                    result = self.destination / target
                    try:
                        os.lstat(result)
                    except FileNotFoundError:
                        pass
                    else:
                        continue
                    if prepare:
                        prepare(target, fd, digest)
                    self.check(path, fd)
                    if not _same(self.destination, self.dest):
                        raise MediaError('unsafe_destination')
                    source = Path(path).name
                    try:
                        _exclusive(self.work, source, self.dest, target)
                    except FileExistsError:
                        continue
                    self.attempted = True
                    del self.files[source]
                    if prepare:
                        os.fsync(self.dest)
                    stamp = os.fstat(fd)
                    if stamp.st_size != st.st_size or stamp.st_mtime_ns != st.st_mtime_ns:
                        raise MediaError('unknown_outcome')
                    self.published = (target, self._own(os.dup(fd)), stamp)
                    self.published_digest = digest
                    self.confirm()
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
        for name in list(self.files):
            try:
                self.check(self.folder / name)
                os.unlink(name, dir_fd=self.work)
                del self.files[name]
            except (MediaError, OSError):
                continue
        if self.files:
            return False
        try:
            self._location()
            os.rmdir(self.folder.name, dir_fd=self.root)  # Refuses any unregistered contents.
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
