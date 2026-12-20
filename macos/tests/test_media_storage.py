"""Verify actual disk state while changing names at the operation boundary."""
import errno
import mmap
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from macos.engine import media_storage
from macos.engine.media_core import MediaError


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / 'out'
        self.out.mkdir()
        self.store = s = media_storage.Storage(self.out, self.root)
        self.addCleanup(s.close)
        self.part = s.folder / 'task.part'
        with os.fdopen(s.create(self.part), 'wb') as stream:
            stream.write(b'original')
        self.foreign = self.root / 'neighbor'
        self.foreign.write_bytes(b'personal')
        self.link = self.root / 'other'
        os.link(self.foreign, self.link)

    def verify_neighbor(self):
        self.assertEqual(self.foreign.read_bytes(), b'personal')
        self.assertTrue(self.link.samefile(self.foreign))
        self.assertEqual(self.link.stat().st_nlink, 2)

    def test_cleanup_last_replacement(self):
        unlink = os.unlink
        attempts = []
        def race(name, *, dir_fd):
            attempts.append(name)
            with self.assertRaises(PermissionError):
                os.replace(self.foreign, name, dst_dir_fd=dir_fd)
            unlink(name, dir_fd=dir_fd)
        with patch.object(os, 'unlink', race):
            self.assertTrue(self.store.cleanup())
        self.assertEqual(attempts, [self.part.name])
        self.verify_neighbor()
        self.assertFalse(self.store.folder.exists())

    def test_replacement_before_cleanup(self):
        self.foreign.replace(self.part)
        self.assertFalse(self.store.cleanup())
        self.assertEqual(self.part.read_bytes(), b'personal')
        self.assertTrue(self.link.samefile(self.part))
        self.assertEqual(self.link.stat().st_nlink, 2)

    def test_first_publication(self):
        old = self.out / 'file.mp4'
        old.write_bytes(b'unrelated')
        with self.part.open('r+b') as source, mmap.mmap(source.fileno(), 0) as mapping:
            def validate(fd):
                self.assertEqual(os.pread(fd, 8, 0), b'original')
                mapping[:] = b'modified'
                mapping.flush()
            rename = media_storage._exclusive
            observed = []
            def publish(parent, name, dest, target):
                with self.assertRaises(PermissionError):
                    os.replace(self.foreign, name, dst_dir_fd=parent)
                rename(parent, name, dest, target)
                observed.append((self.out / target).read_bytes())
            with patch.object(media_storage, '_exclusive', publish):
                result = self.store.publish(self.part, 'file.mp4', validate)
        self.assertEqual(observed, [b'original'])
        self.assertEqual(old.read_bytes(), b'unrelated')
        self.assertEqual(result.read_bytes(), b'original')
        self.verify_neighbor()
        self.assertTrue(self.store.cleanup())

    def test_directory_changed_after_commit(self):
        rename = media_storage._exclusive
        moved = self.root / 'moved'
        def publish(*args):
            rename(*args)
            self.out.rename(moved)
            self.out.mkdir()
        with patch.object(media_storage, '_exclusive', publish):
            with self.assertRaisesRegex(MediaError, 'unknown_outcome'):
                self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual((moved / 'file.mp4').read_bytes(), b'original')
        self.assertTrue(self.part.exists())

    def test_cross_device_init(self):
        fstat = os.fstat
        dest = self.out.stat()

        def other_volume(fd):
            st = fstat(fd)
            if os.path.samestat(st, dest):
                return os.stat_result((*st[:2], st.st_dev + 1, *st[3:]))
            return st

        with patch.object(os, 'fstat', other_volume):
            with self.assertRaisesRegex(MediaError, 'cross_device'):
                media_storage.Storage(self.out, self.root)
        self.assertEqual(list(self.store.folder.parent.iterdir()), [self.store.folder])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cross_device_failure(self):
        with patch.object(media_storage, '_exclusive', side_effect=OSError(errno.EXDEV, 'cross-device')):
            with self.assertRaisesRegex(MediaError, 'cross_device'):
                self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.part.read_bytes(), b'original')

    def test_numbered_path_too_long_before_publication(self):
        # The original path fits including the trailing NUL, the numbered copy does not.
        name = '示例 视频.mp4'
        folder = self.out.resolve() / '中文 目录'
        limit = os.pathconf(self.out, 'PC_PATH_MAX')
        while limit - len(os.fsencode(folder / name)) > 220:
            folder /= 'a' * 180
        folder /= 'b' * (limit - len(os.fsencode(folder / name)) - 2)
        folder.mkdir(parents=True)
        original = folder / name
        self.assertEqual(len(os.fsencode(original)), limit - 1)
        original.write_bytes(b'personal')
        store = media_storage.Storage(folder, self.root)
        self.addCleanup(store.close)
        source = store.folder / 'download'
        with os.fdopen(store.create(source), 'wb') as stream:
            stream.write(b'new')
        with self.assertRaisesRegex(MediaError, 'unsafe_destination'):
            store.publish(source, name, lambda fd: None)
        self.assertEqual(os.listdir(folder), [name])
        self.assertEqual(original.read_bytes(), b'personal')
        self.assertEqual(source.read_bytes(), b'new')

    def test_change_after_cleanup_is_unknown(self):
        result = self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertTrue(self.store.cleanup())
        self.foreign.replace(result)
        with self.assertRaisesRegex(MediaError, 'unknown_outcome'):
            self.store.confirm()
        self.assertTrue(result.samefile(self.link))
        self.assertEqual(result.read_bytes(), b'personal')

    def test_transfer_rejects_occupied_target(self):
        target = self.part.with_suffix('')
        self.foreign.replace(target)
        with self.assertRaisesRegex(MediaError, 'ownership_changed'):
            self.store.transfer(self.part, target)
        self.assertEqual(self.part.read_bytes(), b'original')
        self.assertTrue(target.samefile(self.link))

    def test_unrelated_root(self):
        other = self.root / 'scratch'
        other.mkdir()
        occupied = other / '.vd-media'
        occupied.mkdir(mode=0o700)
        with self.assertRaisesRegex(MediaError, 'unsafe_destination'):
            media_storage.Storage(self.out, other)
        self.assertEqual(list(occupied.iterdir()), [])

    def test_interrupted_cleanup_root_reopens(self):
        # A killed client cannot run the ACL restoration in its finally.
        import subprocess
        import sys
        subprocess.run([sys.executable, '-B', '-c', '''
import os, sys
from macos.engine import media_storage as st
fd = os.open(sys.argv[1], st._DIRECTORY)
with st._freeze(fd):
    os._exit(0)
''', self.store.folder.parent], check=True, timeout=5)
        try:
            from contextlib import closing
            with closing(media_storage.Storage(self.out, self.root)) as new:
                self.assertTrue(new.cleanup())
            self.assertEqual(self.part.read_bytes(), b'original')
        finally:
            with media_storage._acl(media_storage._lib.acl_from_text(media_storage._MARK)) as marker:
                media_storage._result(media_storage._lib.acl_set_fd(self.store.root, marker))

    def test_same_inode_edit_before_confirmation(self):
        chmod = os.fchmod
        result = self.out / 'file.mp4'
        original_time = []
        def edit(fd, mode):
            chmod(fd, mode)
            self.assertTrue(os.path.samestat(os.fstat(fd), result.stat()))
            original_time.append(result.stat().st_mtime_ns)
            result.write_bytes(b'modified')
            os.utime(result, ns=(original_time[0], original_time[0]))
        with patch.object(os, 'fchmod', edit):
            with self.assertRaisesRegex(MediaError, 'unknown_outcome'):
                self.store.publish(self.part, result.name, lambda fd: None)
                self.store.confirm()
        self.assertEqual(self.part.read_bytes(), b'original')
        self.assertEqual(result.read_bytes(), b'modified')
        with self.assertRaisesRegex(MediaError, 'unknown_outcome'):
            self.store.publish(self.part, result.name, lambda fd: None)
        self.assertEqual(list(self.out.iterdir()), [result])

    def test_validation_only_inherits_read_access(self):
        import fcntl
        def validate(fd):
            self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
        self.store.publish(self.part, 'file.mp4', validate)
        self.store.confirm()
        self.assertTrue(self.store.cleanup())

    def test_no_space_before_publication(self):
        with patch.object(media_storage, '_copy', side_effect=OSError(errno.ENOSPC, 'no space')):
            with self.assertRaisesRegex(MediaError, 'insufficient_space'):
                self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.part.read_bytes(), b'original')
