"""Build the private media runtime for a local Apple Silicon application."""
from importlib.metadata import distribution, PackageNotFoundError
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
# Headless app.core imports, including the lazily loaded format handlers.
APP_MODULES = (
    '__init__', 'bili_lists', 'bilibili', 'browser', 'clip', 'collection', 'config', 'core_update',
    'danmaku', 'explain', 'extractors', 'fastdl', 'fastfd', 'ffdl', 'ffmpeg_runner',
    'ffprog', 'fragfix', 'fsutil', 'help_guide', 'login_check', 'proc_job', 'runtime_update',
    'secure_store', 'site_login', 'task_files',
)
MEDIA_MODULES = ('access', 'bili', 'core', 'download', 'engine', 'fragments', 'process', 'proxy', 'requests',
                 'storage', 'subtitles', 'transfer', 'validation', 'library', 'selection', 'jobs', 'workspace')
HELPER_MODULES = ('mac_browser', 'mac_auth', 'video_lists')
# Match yt-dlp[default,curl-cffi] and requests from the pinned development wheels.
PACKAGES = ('yt-dlp', 'yt-dlp-ejs', 'requests', 'certifi', 'urllib3', 'charset-normalizer',
            'idna', 'brotli', 'pycryptodomex', 'mutagen', 'websockets', 'curl-cffi', 'cffi', 'pycparser')


def copy_packages(site):
    omit = {'..', '__pycache__', '__pyinstaller', 'SelfTest', 'test', 'tests', 'direct_url.json'}
    for name in PACKAGES:
        # Use wheel inventories to collect dynamic imports, TLS roots, JS data
        # and extension modules. Never copy scripts installed outside site-packages.
        files = distribution(name).files
        if not files:
            raise ValueError(f'{name} 缺少安装清单，请重新初始化开发环境')
        for entry in files:
            if (entry.is_absolute() or omit.intersection(entry.parts)
                    or entry.suffix in ('.pyc', '.pth', '.pyi')):
                continue
            target = site / entry
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(entry.locate(), target)


def check_binaries(binaries):
    # This layout uses a standalone interpreter, not an externally linked
    # Python.framework. Reject Homebrew dylibs and incompatible wheels too.
    commands = subprocess.check_output(
        ['/usr/bin/otool', '-arch', 'arm64', '-l', *binaries], text=True,
        stderr=subprocess.PIPE, timeout=20)
    libraries = re.findall(r'^\s+name (.+) \(offset \d+\)$', commands, re.MULTILINE)
    if any(not name.startswith(('/usr/lib/', '/System/Library/')) for name in libraries):
        raise ValueError('运行资源依赖外部库，请使用独立版 Python 3.13 和独立媒体工具重新初始化')
    versions = re.findall(r'^\s+minos ([\d.]+)', commands, re.MULTILINE)
    if len(versions) != len(binaries) or any(tuple(map(int, v.split('.'))) > (13, 0, 0) for v in versions):
        raise ValueError('运行资源需要兼容 macOS 13 的 arm64 版本')
    subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '--arch', 'arm64', *binaries],
                   capture_output=True, check=True, timeout=20)


def build(root):
    if (platform.machine() != 'arm64' or sys.version_info[:2] != (3, 13)
            or Path(sys.prefix).resolve() != ROOT / '.venv-macos'):
        raise ValueError('请用本工作树的 .venv-macos/bin/python（arm64 3.13）运行')
    subprocess.run([sys.executable, '-I', '-B', ROOT / 'macos/scripts/media_tools.py', '--check'],
                   check=True, timeout=60)
    root.mkdir(parents=True)
    root = root.resolve()
    prefix = root / '.venv-macos'
    python = prefix / 'bin/python'
    python.parent.mkdir(parents=True)
    # Dereference the venv launcher. Its pyvenv.cfg would point back to
    # the build machine, so give this interpreter its own adjacent stdlib.
    shutil.copy(sys.executable, python)
    lib = Path('lib/python3.13')
    shutil.copytree(Path(sys.base_prefix) / lib, prefix / lib,
                    copy_function=shutil.copy, ignore=shutil.ignore_patterns(
                        '__pycache__', '*.pyc', 'site-packages', 'config-*', 'ensurepip', 'venv',
                        'test', 'tests', 'unittest', 'idlelib', 'tkinter', '_tkinter.*', 'turtle*',
                        '*.bat', 'mypy.ini'))
    copy_packages(prefix / lib / 'site-packages')
    for folder in ('macos/engine', 'app/core', 'ffmpeg'):
        (root / folder).mkdir(parents=True)
    for name in MEDIA_MODULES:
        shutil.copy(ROOT / 'macos/engine' / f'media_{name}.py', root / 'macos/engine')
    for name in HELPER_MODULES:
        shutil.copy(ROOT / 'macos/engine' / f'{name}.py', root / 'macos/engine')
    for name in APP_MODULES:
        shutil.copy(ROOT / 'app' / f'{name}.py', root / 'app')
    for source in (ROOT / 'app/core').glob('*.py'):
        shutil.copy(source, root / 'app/core')
    for name in ('ffmpeg', 'ffprobe'):
        shutil.copy(ROOT / 'ffmpeg' / name, root / 'ffmpeg')
        (root / 'ffmpeg' / (name + '.exe')).symlink_to(name)

    check_binaries([python, root / 'ffmpeg/ffmpeg', root / 'ffmpeg/ffprobe', *prefix.rglob('*.so')])
    # Load the actual engine and the bundled CA store before sealing the app.
    with tempfile.TemporaryDirectory() as home:
        subprocess.run([python, '-I', '-B', '-c', '''
import os, sys, ssl
sys.path.insert(0, os.getcwd())
from macos.engine.media_core import MediaCore
home = os.environ["HOME"]
MediaCore().close()
from macos.engine.media_library import Library
from contextlib import closing
from pathlib import Path
root = Path(home).resolve() / 'library'
with closing(Library(root)) as store:
    store.settings(dict(version=1, naming='title'))
with closing(Library(root)) as store:
    assert store.settings() == dict(version=2, naming='title')
import app.browser, app.site_login, app.bilibili
from macos.engine import mac_browser, mac_auth
os.environ['LD_TEST_DISABLE_HOST_BROWSER'] = '1'
assert mac_browser.installed() == []
import certifi
ssl.create_default_context(cafile=certifi.where())
'''], cwd=root, env=dict(HOME=home, APPDATA=home, TMPDIR=home, PATH='',
                         VD_MEDIA_LOOPBACK_ONLY='1', LD_TEST_DISABLE_HOST_BROWSER='1'),
                       capture_output=True, check=True, timeout=30)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('用法 .venv-macos/bin/python -I -B macos/scripts/bundle_runtime.py DEST')
    try:
        build(Path(sys.argv[1]))
    except ValueError as exc:
        sys.exit(str(exc))
    except (OSError, PackageNotFoundError, subprocess.SubprocessError) as exc:
        sys.exit(f'运行资源构建或自检失败（{type(exc).__name__}），请检查开发环境与输出目录')
