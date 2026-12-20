"""Serve disposable, distinguishable videos for live-window checks on loopback."""
from pathlib import Path
import subprocess
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from macos.tests.media_samples import MediaSamples, FFMPEG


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
    (root / 'zh.vtt').write_text('WEBVTT\n\n00:00:00.150 --> 00:00:00.900\n你好\n')
    (root / 'captions.html').write_text(
        '<title>字幕示例</title><video controls><source src="/clip.mp4" type="video/mp4">'
        '<track kind="subtitles" srclang="zh" src="/zh.vtt"></video>')
    (root / 'multi.html').write_text(
        '<title>Two films</title><video poster="/poster.png" src="/clip.mp4"></video>'
        '<video src="/other.mp4"></video>')


def proxy_fixture(work, samples):
    """Two distinct loopback routes. A real 407 must never retry directly."""
    from contextlib import ExitStack
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if not self.path.startswith('http://window.invalid/'):
                self.send_error(404)
                return
            (work / self.server.route).touch()
            if self.server.route == 'denied':
                self.send_error(407)
                return
            content = (samples.root / 'clip.mp4').read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    with ExitStack() as stack:
        for route in ('denied', 'allowed'):
            server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), Endpoint))
            server.route = route
            thread = Thread(target=server.serve_forever, args=(.05,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            (work / (route + '.port')).write_text(str(server.server_port))
        return stack.pop_all()


def main():
    from contextlib import ExitStack
    with MediaSamples() as samples, ExitStack() as services:
        prepare(samples)
        peer = None
        if len(sys.argv) >= 2:
            from macos.tests.test_media_network import controlled_root
            work = Path(sys.argv[1])
            services.enter_context(proxy_fixture(work, samples))
            (work / 'settings').write_text('{}')
            controlled_root(work / 'engine', work / 'settings')
            (work / 'samples').symlink_to(samples.root)
            if sys.argv[2:] == ['--peer']:
                # A second origin gives each slow.mp4 its own probe and transfer gate.
                peer = services.enter_context(MediaSamples())
                (peer.root / 'clip.mp4').write_bytes((samples.root / 'other.mp4').read_bytes())
                peer.url('slow.mp4')
                (work / 'peer.mp4').symlink_to(peer.root / 'slow.mp4')
                (work / 'peer.port').write_text(str(peer.port))
            (work / 'port.tmp').write_text(str(samples.port))
            (work / 'port.tmp').rename(work / 'port')
        else:
            for page in ['multi.html', 'captions.html', 'manifest.mpd', 'slow.mp4', 'sample.m3u8']:
                print(samples.url(page), flush=True)
            print('输入 release 继续慢速样本，输入 quit 停止服务。', flush=True)
        for line in sys.stdin:
            if line.strip() == 'quit':
                break
            if line.strip() == 'release':
                samples.release.set()
                if peer:
                    peer.release.set()


if __name__ == '__main__':
    main()
