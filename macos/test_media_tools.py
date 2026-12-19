"""Exercise the real media tool entry point with disposable offline assets."""
import hashlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile


class MediaToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mac media ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.target = self.root / "ffmpeg"
        mac = self.root / "macos"
        mac.mkdir()
        self.script = mac / "media_tools.py"
        self.script.write_bytes(Path(__file__).with_name(self.script.name).read_bytes())
        spec = importlib.util.spec_from_file_location("media_tools", self.script)
        self.media = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.media)
        self.enterContext(mock.patch("sys.stderr", new=io.StringIO()))
        self.enterContext(mock.patch("sys.stdout", new=io.StringIO()))

    def check_failure(self):
        result = subprocess.run([sys.executable, "-I", "-B", self.script, "--check"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2, result)
        self.assertNotIn(str(self.root), result.stderr)
        return result.stderr

    def test_check_does_not_install(self):
        self.assertIn("bootstrap", self.check_failure())
        self.assertFalse(self.target.exists())

    def test_preserve_user_tools_and_broken_alias(self):
        self.target.mkdir()
        user = self.target / "ffmpeg"
        user.write_bytes(b"original")
        alias = self.target / "ffmpeg.exe"
        alias.symlink_to("missing")
        with mock.patch.object(self.media, "download", side_effect=AssertionError):
            self.assertEqual(self.media.main([]), 2)
        self.assertEqual(user.read_bytes(), b"original")
        self.assertEqual(str(alias.readlink()), "missing")

    def test_bad_archive_does_not_install(self):
        with mock.patch.object(self.media, "download", lambda name, path: path.write_bytes(b"bad")):
            self.assertEqual(self.media.main([]), 2)
            self.assertIn("SHA-256", sys.stderr.getvalue())
        self.assertFalse(self.target.exists())

    def test_reject_missing_filter_wrong_architecture_and_mismatched_pair(self):
        arm = b"Mach-O 64-bit executable arm64"
        pair = [arm, b"ffmpeg version 9.1", arm, b"ffprobe version 9.1"]
        for probe, reason in (([b"x86_64"], "arm64"),
                              (pair[:3] + [b"ffprobe version 8.1"], "版本"),
                              (pair + [b".. ass V->V"], "subtitles")):
            with self.subTest(reason=reason), mock.patch.object(subprocess, "run") as run:
                run.side_effect = [mock.Mock(stdout=data) for data in probe]
                with self.assertRaisesRegex(ValueError, reason):
                    self.media.validate(self.target, False)

    def test_install_reuse_verify_and_preserve_on_failure(self):
        for name in self.media.PINS:
            path = self.root / (name + ".zip")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(name, name)
            self.media.PINS[name] = (hashlib.sha256(path.read_bytes()).hexdigest(),
                                     hashlib.sha256(name.encode()).hexdigest())

        def fake_download(name, path):
            shutil.copyfile(self.root / (name + ".zip"), path)

        with mock.patch.object(self.media, "validate", return_value="9.1") as validate:
            with mock.patch.object(self.media, "download", side_effect=fake_download) as download:
                self.assertEqual(self.media.main([]), 0)
                self.assertEqual(self.media.main([]), 0)
                self.assertEqual(self.media.main(["--check"]), 0)
                self.assertEqual(download.call_count, 2)
                self.assertEqual(validate.call_count, 3)
            for name in ("ffmpeg", "ffprobe"):
                path = self.target / name
                self.assertTrue(path.samefile(self.target / (name + ".exe")))
            path.write_bytes(b"modified")
            with mock.patch.object(self.media, "download", side_effect=AssertionError):
                self.assertEqual(self.media.main([]), 2)
                self.assertEqual(validate.call_count, 3)
                self.assertEqual(path.read_bytes(), b"modified")
                self.assertEqual((self.target / "ffmpeg").read_bytes(), b"ffmpeg")
