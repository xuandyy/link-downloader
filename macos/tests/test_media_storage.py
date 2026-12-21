"""Verify actual disk state while changing names at the operation boundary."""
import errno
import hashlib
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

    def test_transfer_releases_old_name(self):
        target = self.part.with_suffix('')
        before = self.part.stat()
        self.store.transfer(self.part, target)
        self.assertTrue(os.path.samestat(before, target.stat()))
        self.assertFalse(self.part.exists())
        self.part.write_bytes(b'personal')
        self.assertFalse(self.store.cleanup())
        self.assertFalse(target.exists())
        self.assertEqual(self.part.read_bytes(), b'personal')

    def test_replacement_before_cleanup(self):
        self.foreign.replace(self.part)
        self.assertFalse(self.store.cleanup())
        self.assertEqual(self.part.read_bytes(), b'personal')
        self.assertTrue(self.link.samefile(self.part))
        self.assertEqual(self.link.stat().st_nlink, 2)

    def test_first_publication(self):
        old = self.out / 'file.mp4'
        old.write_bytes(b'unrelated')
        before = self.part.stat()
        result = self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertTrue(os.path.samestat(before, result.stat()))
        self.assertFalse(self.part.exists())
        self.assertEqual(self.store.published_digest, hashlib.sha256(b'original').digest())
        self.assertEqual(old.read_bytes(), b'unrelated')
        self.assertEqual(result.read_bytes(), b'original')
        self.verify_neighbor()
        self.assertTrue(self.store.cleanup())

    def test_collision_after_preparing_intent(self):
        intents = []
        def prepare(name, fd, digest):
            intents.append(name)
            if len(intents) == 1:
                (self.out / name).write_bytes(b'personal')
        target = self.store.publish(self.part, 'file.mp4', lambda fd: None, prepare)
        self.assertEqual(intents, ['file.mp4', 'file (2).mp4'])
        self.assertEqual(target.name, intents[-1])
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual((self.out / 'file.mp4').read_bytes(), b'personal')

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
        self.assertFalse(self.part.exists())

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

    def test_private_root_keeps_unrelated_files(self):
        from contextlib import closing
        neighbor = self.store.folder.parent / 'neighbor'
        neighbor.write_bytes(b'original')
        with closing(media_storage.Storage(self.out, self.root)) as store:
            self.assertTrue(store.cleanup())
        self.assertEqual(neighbor.read_bytes(), b'original')
        self.assertTrue(self.part.exists())

    def test_reject_non_private_or_redirected_root(self):
        other = self.root / 'scratch'
        other.mkdir()
        occupied = other / '.vd-media'
        occupied.mkdir()
        occupied.chmod(0o755)
        with self.assertRaisesRegex(MediaError, 'unsafe_destination'):
            media_storage.Storage(self.out, other)
        occupied.rmdir()
        occupied.symlink_to(self.store.folder.parent)
        with self.assertRaisesRegex(MediaError, 'unsafe_destination'):
            media_storage.Storage(self.out, other)
        self.assertTrue(self.part.exists())

    def test_same_inode_edit_before_confirmation(self):
        def edit(fd):
            self.part.write_bytes(b'edited during validation')
        with self.assertRaisesRegex(MediaError, 'ownership_changed'):
            self.store.publish(self.part, 'file.mp4', edit)
        self.assertFalse(self.store.cleanup())
        self.assertEqual(self.part.read_bytes(), b'edited during validation')
        self.assertEqual(list(self.out.iterdir()), [])

    def test_replacement_after_validation_preserves_both_files(self):
        moved = self.root / 'moved'
        def prepare(*args):
            self.part.rename(moved)
            self.foreign.replace(self.part)
        with self.assertRaisesRegex(MediaError, 'ownership_changed'):
            self.store.publish(self.part, 'file.mp4', lambda fd: None, prepare)
        self.assertFalse(self.store.cleanup())
        self.assertEqual(moved.read_bytes(), b'original')
        self.assertTrue(self.part.samefile(self.link))
        self.assertEqual(list(self.out.iterdir()), [])

    def test_validation_only_inherits_read_access(self):
        import fcntl
        def validate(fd):
            self.assertEqual(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
        self.store.publish(self.part, 'file.mp4', validate)
        self.store.confirm()
        self.assertTrue(self.store.cleanup())

    def test_no_space_before_publication(self):
        with patch.object(media_storage, '_exclusive', side_effect=OSError(errno.ENOSPC, 'no space')):
            with self.assertRaisesRegex(MediaError, 'insufficient_space'):
                self.store.publish(self.part, 'file.mp4', lambda fd: None)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.part.read_bytes(), b'original')
