"""Assemble a local ad-hoc signed macOS application."""
import json
from pathlib import Path
import plistlib
import runpy
import shutil
import subprocess
import sys
import tempfile


APP_ID = "io.github.xuandyy.LinkDownloader"
EXECUTABLE = "LinkDownloader"
OUTPUT = Path("build/macos")


def make_icon(staging, icon):
    source = Path("图标设计/星芒落点/图标_1024.png")
    images = staging / "AppIcon.iconset"
    images.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            pixels = str(size * scale)
            target = images / f"icon_{size}x{size}{suffix}.png"
            subprocess.run(["sips", "-z", pixels, pixels, source, "--out", target],
                           stdout=subprocess.DEVNULL, check=True)
    subprocess.run(["iconutil", "-c", "icns", images, "-o", icon], check=True)


def assemble(staging, app, launcher, metadata):
    contents = app / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)
    (contents / "MacOS").mkdir()
    shutil.copy(launcher, contents / "MacOS" / EXECUTABLE)
    icon = resources / "AppIcon.icns"
    make_icon(staging, icon)
    shutil.copy("LICENSE", resources)
    info = {
        "CFBundleIdentifier": APP_ID,
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": EXECUTABLE,
        "CFBundleName": metadata["APP_NAME"],
        "CFBundleDisplayName": metadata["APP_NAME"],
        "CFBundleShortVersionString": metadata["APP_VERSION"],
        "CFBundleVersion": "1",
        "CFBundleIconFile": icon.name,
        "CFBundleDevelopmentRegion": "zh-Hans",
        "CFBundleLocalizations": ["zh-Hans"],
        "LSMinimumSystemVersion": "13.0",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    runtime = resources / "Runtime"
    subprocess.run([sys.executable, "-I", "-B", "macos/scripts/bundle_runtime.py", runtime], check=True)
    paths = sorted(str(path.relative_to(runtime)) for path in runtime.rglob("*") if path.is_file())
    (resources / "RuntimeFiles.json").write_text(json.dumps(paths), encoding="utf-8")
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", app], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)


def check_destination(destination):
    if any(path.is_symlink() for path in (OUTPUT.parent, OUTPUT, destination)):
        raise SystemExit("构建位置有符号链接。请先检查 build/macos 和应用路径。")
    if destination.exists():
        verified = destination.is_dir() and subprocess.run(
            ["codesign", "--verify", "--strict", f'-R=identifier "{APP_ID}"', destination],
            stderr=subprocess.DEVNULL).returncode == 0
        if not verified:
            raise SystemExit("构建位置已被占用，无法确认是本应用的旧版本。请先移走原有文件。")


def main():
    metadata = runpy.run_path("app/__init__.py")
    destination = OUTPUT / (metadata["APP_NAME"] + ".app")
    check_destination(destination)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    swift = ["swift", "build", "--package-path", "macos/Swift", "-c", "release"]
    subprocess.run([*swift, "--product", "live-window"], check=True)
    binaries = Path(subprocess.check_output([*swift, "--show-bin-path"], text=True).strip())
    with tempfile.TemporaryDirectory(dir=OUTPUT, prefix="assemble-") as staging:
        folder = Path(staging).relative_to(Path.cwd())
        app = folder / destination.name
        assemble(folder, app, binaries / "live-window", metadata)
        check_destination(destination)
        if destination.exists():
            previous = Path(tempfile.mkdtemp(dir=OUTPUT, prefix="previous-")) / destination.name
            destination.rename(previous)
            print("已保留旧应用", previous.relative_to(Path.cwd()))
        app.rename(destination)
    print("已构建", destination)


if __name__ == "__main__":
    main()
