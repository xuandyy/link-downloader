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
        self.script = self.root / "macos/scripts/media_tools.py"
        self.script.parent.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / "scripts/media_tools.py"
        self.script.write_bytes(source.read_bytes())
        spec = importlib.util.spec_from_file_location("media_tools", self.script)
        self.media = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.media)
        self.arch = b"Mach-O 64-bit executable arm64"
        self.probe_version = self.media.VERSION
        self.filters = b".. ass V->V\n.. subtitles V->V"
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
        with mock.patch.object(subprocess, "run", side_effect=AssertionError):
            self.assertEqual(self.media.main([]), 2)
        self.assertEqual(user.read_bytes(), b"original")
        self.assertEqual(str(alias.readlink()), "missing")

    def test_bad_archive_does_not_install(self):
        def corrupt(args, **kwargs):
            self.assertEqual(Path(args[0]).name, "curl")
            Path(args[args.index("--output") + 1]).write_bytes(b"bad")

        with mock.patch.object(subprocess, "run", corrupt):
            self.assertEqual(self.media.main([]), 2)
            self.assertIn("SHA-256", sys.stderr.getvalue())
        self.assertFalse(self.target.exists())

    def tools(self, args, **kwargs):
        # Only the external programs are simulated. Exercise real installation,
        # checksum verification and media capability checks through main().
        name = Path(args[0]).name
        if name == "file":
            data = self.arch
        elif "-version" in args:
            version = self.probe_version if name == "ffprobe" else self.media.VERSION
            data = f"{name} version {version}".encode()
        elif "-filters" in args:
            data = self.filters
        elif name == "ffprobe":
            data = b"h264"
        elif "libx264" in args:
            data = b""
        elif "rawvideo" in args:
            data = bytes([255]) * (320 * 180)
        else:
            self.fail("Unexpected external command " + name)
        return subprocess.CompletedProcess(args, 0, stdout=data)

    def test_reject_missing_filter_wrong_architecture_and_mismatched_pair(self):
        self.target.mkdir()
        for name in ("ffmpeg", "ffprobe"):
            (self.target / name).touch()
            (self.target / (name + ".exe")).symlink_to(name)
        for attr, value, reason in (("arch", b"x86_64", "arm64"),
                                    ("probe_version", "8.1", "版本"),
                                    ("filters", b".. ass V->V", "subtitles")):
            with self.subTest(reason=reason), mock.patch.object(self, attr, value), \
                    mock.patch.object(subprocess, "run", self.tools):
                sys.stderr.seek(0)
                sys.stderr.truncate()
                self.assertEqual(self.media.main(["--check"]), 2)
                self.assertIn(reason, sys.stderr.getvalue())

    def test_install_reuse_verify_and_preserve_on_failure(self):
        for name in self.media.PINS:
            path = self.root / (name + ".zip")
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(name, name)
            self.media.PINS[name] = (hashlib.sha256(path.read_bytes()).hexdigest(),
                                     hashlib.sha256(name.encode()).hexdigest())

        def online(args, **kwargs):
            if Path(args[0]).name != "curl":
                return self.tools(args, **kwargs)
            target = Path(args[args.index("--output") + 1])
            shutil.copyfile(self.root / Path(args[-1]).name, target)

        with mock.patch.object(subprocess, "run", online):
            self.assertEqual(self.media.main([]), 0)
        # Reuse and check must work offline, without replacing installed files.
        paths = [self.target / name for name in ("ffmpeg", "ffprobe")]
        before = [p.stat().st_ino for p in paths]
        with mock.patch.object(subprocess, "run", self.tools):
            self.assertEqual(self.media.main([]), 0)
            self.assertEqual(self.media.main(["--check"]), 0)
        self.assertEqual([p.stat().st_ino for p in paths], before)
        for path in paths:
            self.assertTrue(path.samefile(path.with_suffix(".exe")))
        paths[1].write_bytes(b"modified")
        with mock.patch.object(subprocess, "run", side_effect=AssertionError):
            self.assertEqual(self.media.main([]), 2)
        self.assertEqual(paths[1].read_bytes(), b"modified")
        self.assertEqual(paths[0].read_bytes(), b"ffmpeg")
