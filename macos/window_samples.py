"""Serve disposable, distinguishable videos for live-window checks on loopback."""
from pathlib import Path
import subprocess
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from macos.media_samples import MediaSamples, FFMPEG


def prepare(samples):
    root = samples.root
    subprocess.run([
        FFMPEG, '-nostdin', '-v', 'error', '-y',
        '-f', 'lavfi', '-i', 'color=c=teal:size=320x180:duration=3',
        '-f', 'lavfi', '-i', 'sine=frequency=880:duration=3',
        '-c:v', 'libx264', '-c:a', 'aac', '-movflags', '+faststart', 'other.mp4',
    ], check=True, cwd=root, timeout=15)
    samples.dash()
    samples.url('slow.mp4')
    subprocess.run([
        FFMPEG, '-nostdin', '-v', 'error', '-i', 'clip.mp4', '-frames:v', '1', 'poster.png',
    ], check=True, cwd=root, timeout=15)
    subprocess.run([
        FFMPEG, '-nostdin', '-v', 'error',
        '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10:duration=6',
        '-f', 'lavfi', '-i', 'sine=duration=6', '-c:v', 'libx264', '-g', '10',
        '-c:a', 'aac', '-f', 'hls', '-hls_time', '1', '-hls_playlist_type', 'vod', 'sample.m3u8',
    ], cwd=root, check=True, timeout=15)
    (root / 'sample2.ts').rename(root / 'withheld.ts')
    (root / 'multi.html').write_text(
        '<title>Two films</title><video poster="/poster.png" src="/clip.mp4"></video>'
        '<video src="/other.mp4"></video>')


def main():
    with MediaSamples() as samples:
        prepare(samples)
        if len(sys.argv) == 2:
            from macos.test_media_network import controlled_root
            work = Path(sys.argv[1])
            (work / 'settings').write_text('{}')
            controlled_root(work / 'engine', work / 'settings')
            (work / 'samples').symlink_to(samples.root)
            (work / 'port.tmp').write_text(str(samples.port))
            (work / 'port.tmp').rename(work / 'port')
        else:
            for page in ['multi.html', 'manifest.mpd', 'slow.mp4', 'sample.m3u8']:
                print(samples.url(page), flush=True)
            print('输入 release 继续慢速样本，输入 quit 停止服务。', flush=True)
        for line in sys.stdin:
            if line.strip() == 'quit':
                break
            if line.strip() == 'release':
                samples.release.set()


if __name__ == '__main__':
    main()
