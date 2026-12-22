"""Snapshot a settled private workspace. Never resume writing to its old files."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re

from macos.engine.media_core import MediaError
from macos.engine.media_library import identity, private
from macos.engine.media_storage import Storage, _DIRECTORY, _identity


def part_key(name):
    # Format suffixes can come from site metadata. Persist no raw names.
    return hashlib.sha256(os.fsencode(name)).hexdigest()


def _stamp(st):
    return [st.st_ino, st.st_birthtime, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode]


def _locations(store, base):
    for fd, path in ((base, store.folder.parent.parent), (store.root, store.folder.parent),
                     (store.work, store.folder)):
        private(fd, directory=True)
        if not os.path.samestat(os.lstat(path), os.fstat(fd)):
            raise MediaError('ownership_changed')


def snapshot(storage):
    """Only the caller can establish writer settlement before this sync."""
    try:
        with ExitStack() as stack:
            base = os.open(storage.folder.parent.parent, _DIRECTORY)
            stack.callback(os.close, base)
            _locations(storage, base)
            files = {}
            for name in storage.files:
                path = storage.folder / name
                with os.fdopen(storage.open(path), 'rb') as src:
                    fd = src.fileno()
                    private(fd)
                    before = _stamp(os.fstat(fd))
                    os.fsync(fd)
                    if _stamp(storage.check(path, fd)) != before:
                        raise MediaError('ownership_changed')
                    files[part_key(name)] = before
            os.fsync(storage.work)
            os.fsync(storage.root)
            _locations(storage, base)
            return dict(folder=storage.folder.name, base=identity(base), root=identity(storage.root),
                        work=identity(storage.work), files=files)
    except OSError:
        raise MediaError('workspace_write') from None


class _SavedStorage(Storage):
    """Reopen only registered objects. Check identity before cleanup."""

    def __init__(self, root, manifest, stack):
        name = manifest['folder']
        if not re.fullmatch('[a-f0-9]{32}', name) or not isinstance(manifest['files'], dict):
            raise MediaError('ownership_changed')
        self.folder = Path(root) / '.vd-media' / name
        self.resources = stack
        self.base = self._own(os.open(root, _DIRECTORY))
        self.root = self._own(os.open('.vd-media', _DIRECTORY, dir_fd=self.base))
        self.work = self._own(os.open(name, _DIRECTORY, dir_fd=self.root))
        self._location()
        if any(identity(fd) != manifest[key] for fd, key in (
                (self.base, 'base'), (self.root, 'root'), (self.work, 'work'))):
            raise MediaError('ownership_changed')
        self.saved = manifest['files']
        self.files = {}
        for entry in os.listdir(self.work):
            key = part_key(entry)
            if key in self.saved:
                st = os.stat(entry, dir_fd=self.work, follow_symlinks=False)
                if _stamp(st) != self.saved[key]:
                    raise MediaError('ownership_changed')
                self.files[entry] = _identity(st)
                with os.fdopen(self.open(self.folder / entry), 'rb') as src:
                    private(src.fileno())
        if len(self.files) != len(self.saved):
            raise MediaError('ownership_changed')

    def _location(self):
        _locations(self, self.base)

    def check(self, path, fd=None):
        st = super().check(path, fd)
        if _stamp(st) != self.saved[part_key(Path(path).name)]:
            raise MediaError('ownership_changed')
        return st


_INVALID = (OSError, MediaError, KeyError, ValueError, TypeError)


def discard(root, manifest):
    try:
        with ExitStack() as stack:
            return _SavedStorage(root, manifest, stack).cleanup()
    except _INVALID:
        return False


def discard_unchanged_retry(root, previous, retry, copied):
    """Only retire an untouched duplicate if the registered checkpoint still exists."""
    try:
        with ExitStack() as stack:
            attempt = _SavedStorage(root, retry, stack)
            if not attempt.files:
                return attempt.cleanup()
            if copied is None or list(attempt.saved.values()) != [_stamp(copied)]:
                return False
            source = _SavedStorage(root, previous, stack)
            if not source.files or os.path.samestat(os.fstat(source.work), os.fstat(attempt.work)):
                return False
            for name in source.files:
                source.check(source.folder / name)
            return attempt.cleanup()
    except _INVALID:
        return False


def digest(fd, start=0, end=None, *, copy_to=None):
    """One read for a finished file, or the saved bytes of a paused transfer."""
    end = os.fstat(fd).st_size if end is None else end
    checksum = hashlib.sha256()
    while start < end:
        data = os.pread(fd, min(end - start, 1024 * 1024), start)
        if not data:
            raise MediaError('short_read')
        if copy_to is not None and os.write(copy_to, data) != len(data):
            raise MediaError('short_write')
        checksum.update(data)
        start += len(data)
    return checksum.digest()


def copy_verified(src, dst, regions):
    """Keep holes sparse and verify the saved bytes during the only read."""
    if os.fstat(src).st_size != regions[-1][1]:
        raise MediaError('restart_required')
    for lo, end, expected in regions:
        os.lseek(dst, lo, os.SEEK_SET)
        actual = digest(src, lo, end, copy_to=dst).hex()
        if actual != expected:
            raise MediaError('restart_required')
    os.lseek(dst, 0, os.SEEK_SET)


def copy_part(root, manifest, name, storage, tmp, *, regions=None, expected=None):
    """The prior workspace remains intact until a new checkpoint is committed."""
    try:
        with ExitStack() as stack:
            old = _SavedStorage(root, manifest, stack)
            if regions is None:
                name = next((entry for entry in old.files if part_key(entry) == name), None)
            if name not in old.files or os.path.samestat(os.fstat(old.work), os.fstat(storage.work)):
                raise MediaError('ownership_changed')
            path = old.folder / name
            src = stack.enter_context(os.fdopen(old.open(path), 'rb'))
            with ExitStack() as output:
                stream = output.enter_context(os.fdopen(storage.create(tmp), 'w+b'))
                if regions is None:
                    regions = [(0, os.fstat(src.fileno()).st_size, expected)]
                copy_verified(src.fileno(), stream.fileno(), regions)
                old.check(path, src.fileno())
                storage.check(tmp, stream.fileno())
                output.pop_all()
                return stream
    except _INVALID:
        raise MediaError('restart_required') from None
