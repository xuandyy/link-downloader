"""Paused tasks reopen by manifest and never write old workspaces."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from macos.engine import media_workspace as ws
from macos.engine.media_core import MediaError
from macos.engine.media_storage import Storage


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.root / 'out'
        self.out.mkdir()
        self.old = self.store()
        self.part = self.old.folder / 'stream.private-format.mp4.part'
        with os.fdopen(self.old.create(self.part), 'wb') as stream:
            stream.write(b'prefix')
        self.new = self.store()
        self.target = self.new.folder / 'stream.mp4.part'

    def store(self):
        store = Storage(self.out, self.root)
        self.addCleanup(store.close)
        return store

    def pause(self):
        data = json.dumps(ws.snapshot(self.old))
        self.old.close()
        self.assertNotIn('private-format', data)
        return json.loads(data)

    def copy(self, saved):
        return ws.copy_part(self.root, saved, ws.part_key(self.part.name), self.new, str(self.target),
                            expected=sha256(b'prefix').hexdigest())

    def test_resume_is_independent_and_cancel_removes_only_registered_files(self):
        saved = self.pause()
        with self.copy(saved) as stream:
            self.assertEqual(stream.read(), b'prefix')
            stream.write(b'-new')
        self.assertEqual(self.part.read_bytes(), b'prefix')
        self.assertTrue(ws.discard(self.root, saved))
        self.assertFalse(self.old.folder.exists())
        self.assertEqual(self.target.read_bytes(), b'prefix-new')

    def test_sparse_resume_copies_only_completed_bytes(self):
        end = 8 * 1024 * 1024
        with self.part.open('r+b') as stream:
            stream.seek(end)
            stream.write(b'tail')
        saved = self.pause()
        regions = [[0, 6, sha256(b'prefix').hexdigest()], [end, end + 4, sha256(b'tail').hexdigest()]]
        with patch.object(os, 'write', wraps=os.write) as write:
            with ws.copy_part(self.root, saved, self.part.name, self.new, self.target, regions=regions) as copy:
                self.assertEqual(copy.read(6), b'prefix')
                copy.seek(end)
                self.assertEqual(copy.read(), b'tail')
            self.assertEqual(sum(len(c.args[1]) for c in write.call_args_list), 10)

    def test_rejected_retry_keeps_the_only_copy_and_unrecognized_files(self):
        saved = self.pause()
        with self.copy(saved) as stream:
            copied = os.fstat(stream.fileno())
        retry = ws.snapshot(self.new)
        self.assertFalse(ws.discard_unchanged_retry(self.root, retry, retry, copied))
        moved = self.part.rename(self.root / 'moved')
        self.part.write_bytes(b'edited')
        self.assertFalse(ws.discard_unchanged_retry(self.root, saved, retry, copied))
        self.assertEqual(self.target.read_bytes(), b'prefix')
        self.assertEqual(self.part.read_bytes(), b'edited')
        self.assertEqual(moved.read_bytes(), b'prefix')

    def test_rejected_retry_does_not_discard_new_progress_or_replacements(self):
        saved = self.pause()
        with self.copy(saved) as stream:
            copied = os.fstat(stream.fileno())
            stream.seek(0, os.SEEK_END)
            stream.write(b'-new')
        retry = ws.snapshot(self.new)
        self.assertFalse(ws.discard_unchanged_retry(self.root, saved, retry, copied))
        self.assertEqual(self.target.read_bytes(), b'prefix-new')
        copy = self.target.stat()
        moved = self.target.rename(self.root / 'moved')
        self.target.write_bytes(b'neighbor')
        self.assertFalse(ws.discard_unchanged_retry(self.root, saved, retry, copy))
        self.assertEqual(self.target.read_bytes(), b'neighbor')
        self.assertEqual(moved.read_bytes(), b'prefix-new')
        self.assertEqual(self.part.read_bytes(), b'prefix')

    def test_same_size_edit_blocks_reuse_and_cleanup(self):
        saved = self.pause()
        before = self.part.stat()
        self.part.write_bytes(b'edited')
        os.utime(self.part, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(MediaError, 'restart_required'):
            self.copy(saved)
        self.assertFalse(ws.discard(self.root, saved))
        self.assertEqual(self.part.read_bytes(), b'edited')

    def test_replaced_directory_preserves_both_objects(self):
        saved = self.pause()
        moved = self.root / 'moved'
        self.old.folder.rename(moved)
        self.old.folder.mkdir(mode=0o700)
        self.part.write_bytes(b'other')
        with self.assertRaisesRegex(MediaError, 'restart_required'):
            self.copy(saved)
        self.assertFalse(ws.discard(self.root, saved))
        self.assertEqual(self.part.read_bytes(), b'other')
        self.assertEqual((moved / self.part.name).read_bytes(), b'prefix')

    def test_link_and_foreign_file_are_never_deleted(self):
        saved = self.pause()
        added = self.old.folder / 'added'
        added.write_bytes(b'neighbor')
        link = self.root / 'alias'
        os.link(self.part, link)
        self.assertFalse(ws.discard(self.root, saved))
        self.assertEqual(self.part.read_bytes(), b'prefix')
        self.assertEqual(added.read_bytes(), b'neighbor')

    def test_conflicting_target_and_malformed_workspace(self):
        saved = self.pause()
        self.target.write_bytes(b'neighbor')
        with self.assertRaisesRegex(MediaError, 'restart_required'):
            self.copy(saved)
        self.assertEqual(self.target.read_bytes(), b'neighbor')
        self.assertFalse(ws.discard(self.root, dict(saved, folder='../out')))
        self.assertFalse(ws.discard(self.root, {}))
        self.assertEqual(self.part.read_bytes(), b'prefix')

    def test_work_directory_symlink_cannot_redirect_cleanup(self):
        saved = self.pause()
        moved = self.old.folder.rename(self.root / 'moved')
        self.old.folder.symlink_to(moved)
        self.assertFalse(ws.discard(self.root, saved))
        self.assertEqual((moved / self.part.name).read_bytes(), b'prefix')

    def test_swap_during_copy_keeps_foreign_file(self):
        saved = self.pause()
        other = self.out / 'other'
        other.write_bytes(b'other')
        write = os.write

        def replace_after_read(fd, data):
            other.replace(self.part)
            return write(fd, data)

        with patch.object(os, 'write', replace_after_read):
            with self.assertRaisesRegex(MediaError, 'restart_required'):
                self.copy(saved)
        self.assertFalse(ws.discard(self.root, saved))
        self.assertEqual(self.part.read_bytes(), b'other')

    def test_sync_failure_or_swap_cannot_make_a_manifest(self):
        with patch.object(os, 'fsync', side_effect=OSError):
            with self.assertRaises(MediaError):
                ws.snapshot(self.old)
        other = self.out / 'other'
        other.write_bytes(b'other')
        other.replace(self.part)
        with self.assertRaises(MediaError):
            ws.snapshot(self.old)
        self.assertEqual(self.part.read_bytes(), b'other')
