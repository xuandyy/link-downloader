"""Prepare or check a local Apple Silicon FFmpeg pair for development only."""
import argparse
import hashlib
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

TARGET = Path(__file__).resolve().parents[1] / "ffmpeg"
SOURCE = "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1"
VERSION = "9.1-https://www.martin-riedl.de"
# Publisher's <tool>.zip.sha256 and SHA-256 of its extracted executable.
PINS = {
    "ffmpeg": ("1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1",
               "bc18dd239c4e699e080f0d92d3707004a160da54e12f8d4946e4145080143d40"),
    "ffprobe": ("6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd",
                "9f0f5582b5d59c26279309b71fa8d7e2cec23910a2dfb0212e6724f2e18a521d"),
}
MARKER = ".macos-managed"


def verify(path, digest):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"{path.name} SHA-256 校验失败")


def download(name, path):
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--silent", "--location",
                    "--proto", "=https", "--max-time", "180", "--retry", "2",
                    "--output", path, f"{SOURCE}/{name}.zip"], check=True, timeout=600)


def validate(folder, managed):
    def run(*args, cwd=None):
        return subprocess.run(args, cwd=cwd, capture_output=True, timeout=20,
                              check=True, stdin=subprocess.DEVNULL).stdout

    versions = set()
    for name in PINS:
        path = folder / name
        if b"arm64" not in run("/usr/bin/file", "-Lb", path):
            raise ValueError(f"{name} 缺少 arm64 架构")
        header = run(path, "-version").split()
        if len(header) < 3 or header[:2] != [name.encode(), b"version"]:
            raise ValueError(f"{name} 无法识别版本")
        versions.add(header[2].decode())
    if len(versions) != 1 or (managed and versions != {VERSION}):
        raise ValueError("ffmpeg 和 ffprobe 版本不配套或与固定版本不符")

    ffmpeg = folder / "ffmpeg"
    filters = run(ffmpeg, "-hide_banner", "-filters").splitlines()
    if not {b"ass", b"subtitles"} <= {row.split()[1] for row in filters if len(row.split()) > 1}:
        raise ValueError("ffmpeg 需要 ass 和 subtitles 滤镜")

    # A listed filter may still produce blank frames, e.g. without usable fonts.
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "sample.ass").write_text("""[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,TEST
""")
        run(ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=1",
            "-vf", "ass=sample.ass", "-frames:v", "1", "-c:v", "libx264", "sample.mp4", cwd=tmp)
        codec = run(folder / "ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                    "-of", "csv=p=0", "sample.mp4", cwd=tmp)
        frame = run(ffmpeg, "-v", "error", "-i", "sample.mp4", "-f", "rawvideo",
                    "-pix_fmt", "gray", "-", cwd=tmp)
        if codec.strip() != b"h264" or len(frame) != 320 * 180 or max(frame) < 128:
            raise ValueError("ASS 字幕画面或 H.264 编码验证失败")
    return versions.pop()


def check(folder):
    managed = (folder / MARKER).exists()
    for name, (_, digest) in PINS.items():
        path = folder / name
        alias = folder / (name + ".exe")
        if not path.is_file() or not alias.is_file() or not alias.samefile(path):
            raise ValueError(f"{name} 或对应 .exe 兼容链接不完整")
        if managed:
            verify(path, digest)
    version = validate(folder, managed)
    print("FFmpeg / ffprobe arm64", version, SOURCE if managed else "用户管理")


def install():
    # Stage beside the destination. Rename only after both programs pass,
    # never replacing a populated directory, a file, or a dangling symlink.
    with tempfile.TemporaryDirectory(dir=TARGET.parent, prefix=".media-") as tmp:
        stage = Path(tmp) / "ffmpeg"
        stage.mkdir()
        for name, (digest, _) in PINS.items():
            archive = Path(tmp) / (name + ".zip")
            download(name, archive)
            verify(archive, digest)
            path = stage / name
            with zipfile.ZipFile(archive) as package, package.open(name) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            path.chmod(0o755)
            (stage / (name + ".exe")).symlink_to(name)
        (stage / MARKER).write_text(SOURCE + "\n")
        check(stage)
        stage.rename(TARGET)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="offline verification only")
    args = parser.parse_args(argv)
    try:
        if sys.platform != "darwin" or platform.machine() != "arm64":
            raise ValueError("受管媒体工具需要原生 Apple Silicon Python")
        if TARGET.is_symlink() or (TARGET.exists() and (not TARGET.is_dir() or any(TARGET.iterdir()))):
            check(TARGET)
        elif args.check:
            raise ValueError("缺少媒体工具")
        else:
            install()
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.SubprocessError):
            detail = f"{Path(exc.cmd[0]).name} 下载或能力验证失败 ({type(exc).__name__})"
        else:
            detail = str(exc) if type(exc) is ValueError else type(exc).__name__
        print(f"媒体工具异常：{detail}。保留已有内容，请检查或备份并移走 ffmpeg/ 后运行 ./macos/bootstrap",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
