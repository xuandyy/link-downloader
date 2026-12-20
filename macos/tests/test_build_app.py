"""Run the actual build entry against a small SwiftPM project and local resources."""
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BuildAppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="独立 构建 ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = self.root / "build/macos/链接解析下载器.app"
        self.command = self.root / "macos/build-app"
        (self.root / ".venv-macos").symlink_to(ROOT / ".venv-macos")
        for name in ("macos/build-app", "macos/scripts/build_app.py", "图标设计/星芒落点/图标_1024.png",
                     "app/__init__.py", "LICENSE"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, self.root / name)
        swift = self.root / "macos/Swift"
        (swift / "Sources/live-window").mkdir(parents=True)
        (swift / "Package.swift").write_text("""// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "Fixture", targets: [.executableTarget(name: "live-window")])
""")
        (swift / "Sources/live-window/main.swift").write_text('print("fixture")')
        (self.root / "macos/scripts/bundle_runtime.py").write_text("""
from pathlib import Path
import sys
tool = Path(sys.argv[1]) / '.venv-macos/bin/python'
tool.parent.mkdir(parents=True)
tool.write_text('runtime')
""")

    def run_build(self):
        return subprocess.run([self.command], cwd=self.root.parent, capture_output=True, timeout=60)

    def test_signed_bundle(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.app.is_dir())
        contents = self.app / "Contents"
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleIdentifier"], "io.github.xuandyy.LinkDownloader")
        self.assertEqual(info["CFBundleName"], "链接解析下载器")
        self.assertEqual(info["LSMinimumSystemVersion"], "13.0")
        self.assertTrue((contents / "MacOS" / info["CFBundleExecutable"]).is_file())
        resources = contents / "Resources"
        self.assertEqual((resources / info["CFBundleIconFile"]).read_bytes()[:4], b"icns")
        self.assertEqual((resources / "Runtime/.venv-macos/bin/python").read_text(), "runtime")
        self.assertIn(".venv-macos/bin/python", json.loads((resources / "RuntimeFiles.json").read_text()))
        subprocess.run(["codesign", "--verify", "--strict", "--deep", self.app], check=True)

    def test_refuse_foreign_outputs(self):
        self.app.mkdir(parents=True)
        self.assertNotEqual(self.run_build().returncode, 0)
        self.assertEqual(list(self.app.iterdir()), [])
        self.app.rmdir()
        external = self.root / "external"
        external.mkdir()
        self.app.symlink_to(external)
        self.assertNotEqual(self.run_build().returncode, 0)
        self.assertTrue(self.app.is_symlink())
        self.app.unlink()
        self.app.parent.rmdir()
        self.app.parent.symlink_to(external)
        self.assertNotEqual(self.run_build().returncode, 0)
        self.assertEqual(list(external.iterdir()), [])

    def test_rebuild_preserves_last_verified_app(self):
        self.assertEqual(self.run_build().returncode, 0)
        old = self.app.stat().st_ino
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(self.app.stat().st_ino, old)
        previous, = self.app.parent.glob("previous-*/*.app")
        self.assertEqual(previous.stat().st_ino, old)
        current = self.app.stat().st_ino
        (self.root / "macos/scripts/bundle_runtime.py").write_text("raise SystemExit(1)")
        self.assertNotEqual(self.run_build().returncode, 0)
        self.assertEqual(self.app.stat().st_ino, current)
