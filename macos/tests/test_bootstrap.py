"""Offline tests of the real bootstrap entry point in disposable work trees."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mac bootstrap ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        mac = self.root / "macos"
        scripts = mac / "scripts"
        scripts.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1]
        shutil.copy(source / "bootstrap", mac)
        shutil.copy(source / "scripts/environment.py", scripts)
        (scripts / "media_tools.py").write_text("open('media-ran', 'w').close()\n")
        (scripts / "constraints.txt").touch()
        (self.root / "requirements.txt").touch()
        (self.root / ".venv").mkdir()
        (self.root / ".venv" / "sentinel").touch()
        self.venv = self.root / ".venv-macos"
        pan = self.root / "pan"
        pan.mkdir()
        (pan / "go.mod").write_text("module local\n\ngo 1.27.0\n")
        (pan / "go.sum").touch()
        self.script(mac / "check", "test -f media-ran && touch checked")
        self.script(self.root / "go", '''test "$1 $2" = 'mod download'
test "$GOMODCACHE" = "$(dirname "$PWD")/build/macos/go-mod"
mkdir -p "$GOMODCACHE"
touch "$GOMODCACHE/prepared"
if test -n "${CHANGE_SUM:-}"; then
    mod=${3#-modfile=}
    echo unexpected >> "${mod%.mod}.sum"
fi''')

    def script(self, path, body):
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)

    def invoke(self, *args, code=0, **extra):
        env = dict(HOME=str(self.root), PATH=str(self.root) + ":" + os.environ["PATH"],
                   PYTHON313=sys.executable, PIP_NO_INDEX="1", **extra)
        result = subprocess.run(["./macos/bootstrap", *args], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertTrue((self.root / ".venv/sentinel").is_file())
        return result.stderr

    def test_clean_reuse_and_explicit_rebuild(self):
        self.invoke()
        self.assertTrue((self.root / "checked").is_file())
        self.assertTrue((self.root / "build/macos/go-mod/prepared").is_file())
        marker = self.venv / "keep"
        marker.touch()
        self.invoke()
        self.assertTrue(marker.exists())
        next(self.venv.glob("lib/python*/site-packages/pip/__init__.py")).unlink()
        self.assertIn("--rebuild-python", self.invoke(code=2))
        self.assertTrue(marker.exists())
        self.invoke("--rebuild-python")
        self.assertFalse(marker.exists())
        self.assertTrue(list((self.root / "build/macos").rglob("keep")))

    def test_invalid_environment_not_repaired_in_place(self):
        self.venv.mkdir()
        (self.venv / "keep").touch()
        self.assertIn("--rebuild-python", self.invoke(code=2))
        self.assertEqual(list(self.venv.iterdir()), [self.venv / "keep"])

    def test_failed_rebuild_restores_previous_environment(self):
        self.invoke()
        marker = self.venv / "keep"
        marker.touch()
        (self.root / "requirements.txt").write_text("no-such-dependency==0.0.0\n")
        self.assertIn("--rebuild-python", self.invoke("--rebuild-python", code=2))
        self.assertTrue(marker.exists())
        self.assertTrue((self.venv / "bin/python").is_file())

    def test_install_destination_and_requirements_cannot_be_inherited(self):
        self.invoke(PIP_REQUIREMENT="missing.txt", PIP_TARGET=str(self.root / ".venv"))
        self.assertEqual(len(list((self.root / ".venv").iterdir())), 1)
        self.assertTrue((self.root / "checked").exists())

    def test_reject_alias_to_upstream(self):
        self.venv.symlink_to(".venv")
        self.invoke("--rebuild-python", code=2)
        self.assertTrue(self.venv.is_symlink())
        self.assertEqual(len(list((self.root / ".venv").iterdir())), 1)

    def test_module_drift_cannot_change_source(self):
        self.invoke(code=2, CHANGE_SUM="1")
        self.assertEqual((self.root / "pan/go.sum").read_bytes(), b"")
        self.assertFalse((self.root / "checked").exists())


if __name__ == "__main__":
    unittest.main()
