"""Prepare worktree-local Python and Go dependencies before offline checks."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
VENV = ROOT / ".venv-macos"
PYTHON = VENV / "bin/python"
BUILD = ROOT / "build/macos"


def verify_environment():
    # Run inside the candidate interpreter. An executable alone might be a
    # system Python, a different venv, or an interrupted install.
    from importlib.metadata import distributions
    if (sys.version_info[:2] != (3, 13) or sys.prefix == sys.base_prefix
            or Path(sys.prefix).resolve() != VENV
            or any((VENV / name).is_symlink() for name in ("lib", "bin", "pyvenv.cfg"))
            or "include-system-site-packages = false" not in
            (VENV / "pyvenv.cfg").read_text().lower().splitlines()):
        return False
    packages = list(distributions())
    if not any(package.name == "pip" for package in packages):
        return False
    for package in packages:
        if not package.files or any(not f.locate().is_file() for f in package.files
                                    if f.suffix != ".pyc"):
            return False
    return True


def prepare_python(rebuild):
    if VENV.is_symlink() or (VENV.exists() and not VENV.is_dir()):
        raise RuntimeError("请手动检查 .venv-macos，不能使用链接或普通文件")
    existing = VENV.exists()
    backup = None
    if not existing or rebuild:
        base = os.getenv("PYTHON313") or "python3.13"
        try:
            subprocess.run([base, "-I", "-B", "-c",
                            "import sys; sys.exit(sys.version_info[:2] != (3, 13))"], check=True)
        except (OSError, subprocess.CalledProcessError):
            raise RuntimeError("请用 PYTHON313 指定可用的 Python 3.13")
        if existing:
            backup = Path(tempfile.mkdtemp(prefix="previous-", dir=BUILD)) / ".venv-macos"
            VENV.rename(backup)
            print("原环境已保留在", backup.relative_to(ROOT), flush=True)
    try:
        fresh = not existing or rebuild
        if fresh:
            subprocess.run([base, "-I", "-B", "-m", "venv", VENV], check=True)
        verify = [PYTHON, "-I", "-B", __file__, "--verify"]
        subprocess.run(verify, check=True)
        # Keep package sources configurable but never inherit an installation
        # destination. Reuse an intact environment without replacing packages.
        sources = {"PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_NO_INDEX", "PIP_FIND_LINKS",
                   "PIP_CERT", "PIP_CLIENT_CERT", "PIP_CACHE_DIR", "PIP_PROXY"}
        env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_") or k in sources}
        env["PIP_CONFIG_FILE"] = os.devnull
        install = [PYTHON, "-I", "-B", "-m", "pip", "--disable-pip-version-check",
                   "--require-virtualenv", "install", "-q",
                   "-r", "requirements.txt", "-c", "macos/scripts/constraints.txt"]
        if not fresh:
            env.pop("PIP_FIND_LINKS", None)
            install.extend(["--dry-run", "--no-index"])
        subprocess.run(install, check=True, env=env)
        if fresh:
            subprocess.run(verify, check=True)
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        if backup:
            if VENV.exists():
                VENV.rename(backup.parent / "incomplete")
            backup.rename(VENV)
            print("已恢复原环境", file=sys.stderr)
        if isinstance(error, KeyboardInterrupt):
            raise
        raise RuntimeError("Python 环境不完整或安装失败，请检查包源和依赖后运行 "
                           "./macos/bootstrap --rebuild-python")


def prepare_go():
    # go mod download may update go.sum. Run it against disposable copies.
    pan = ROOT / "pan"
    env = dict(os.environ, GOMODCACHE=str(BUILD / "go-mod"), GOWORK="off",
               GOTOOLCHAIN="local", GOFLAGS="")
    with tempfile.TemporaryDirectory() as tmp:
        files = ("go.mod", "go.sum")
        for name in files:
            shutil.copyfile(pan / name, Path(tmp) / name)
        try:
            subprocess.run(["go", "mod", "download", f"-modfile={tmp}/go.mod"],
                           cwd=pan, env=env, check=True)
        except (OSError, subprocess.CalledProcessError):
            raise RuntimeError("Go 模块准备失败，请核对 Go 版本、网络和 GOPROXY")
        if any((pan / name).read_bytes() != (Path(tmp) / name).read_bytes() for name in files):
            raise RuntimeError("Go 模块清单或校验文件需更新，请检查上游版本")


def main():
    if sys.argv[1:] not in ([], ["--rebuild-python"]):
        raise RuntimeError("用法 ./macos/bootstrap [--rebuild-python]")
    if BUILD.resolve() != BUILD or (BUILD / "go-mod").is_symlink():
        raise RuntimeError("请检查 build/macos 缓存目录，不能使用链接")
    BUILD.mkdir(parents=True, exist_ok=True)
    prepare_python(bool(sys.argv[1:]))
    prepare_go()


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify"]:
        sys.exit(0 if verify_environment() else 2)
    try:
        main()
    except (OSError, RuntimeError) as error:
        print(error if isinstance(error, RuntimeError) else error.strerror, file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
