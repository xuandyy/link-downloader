"""Disposable loopback fixtures for the real media CLI."""
from contextlib import ExitStack
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

FFMPEG = Path(__file__).resolve().parents[2] / 'ffmpeg/ffmpeg'


class _Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, samples, **kwargs):
        self.samples = samples
        super().__init__(*args, **kwargs)

    def copyfile(self, source, outputfile):
        if self.path == '/slow.mp4':
            if self.samples.probed.is_set():
                outputfile.write(source.read(512 * 1024))
                outputfile.flush()
                self.samples.started.set()
                if not self.samples.release.wait(45):
                    return
                if self.samples.short.is_set():
                    self.samples.short.clear()
                    return
            else:
                self.samples.probed.set()
        super().copyfile(source, outputfile)

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/member.html':
            member = self.headers.get('Cookie', '').startswith('fixture=syntheticGrant_')
            name, clip, quality = ('Member', 'other', 180) if member else ('Public', 'clip', 90)
            data = (f'<title>{name}</title><video controls><source src="/{clip}.mp4" '
                    f'type="video/mp4" label="{quality}p"></video>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == '/range.mp4' and self.headers.get('Range') == 'bytes=0-0':
            self.samples.blocked.set()
            self.samples.release.wait(15)
        if self.path == '/blocked':
            self.samples.blocked.set()
            self.samples.release.wait(30)
        try:
            super().do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass  # Probing clients may close after reading a prefix.


class MediaSamples:
    def __enter__(self):
        with ExitStack() as stack:
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            subprocess.run([
                str(FFMPEG), '-nostdin', '-v', 'error',
                '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=12:duration=2',
                '-f', 'lavfi', '-i', 'sine=duration=2',
                '-c:v', 'libx264', '-c:a', 'aac', '-movflags', '+faststart', 'clip.mp4',
            ], cwd=self.root, check=True, timeout=15)
            shutil.copyfile(self.root / 'clip.mp4', self.root / 'other.mp4')
            (self.root / 'multi.html').write_text(
                '<title>Clips</title><video src="/clip.mp4"></video>'
                '<video src="/other.mp4"></video>', encoding='utf-8')
            self.short = threading.Event()
            self.blocked = threading.Event()
            self.probed = threading.Event()
            self.started = threading.Event()
            self.release = threading.Event()
            handler = partial(_Handler, samples=self, directory=str(self.root))
            server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), handler))
            self.port = server.server_port
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            stack.callback(self.release.set)
            self.resources = stack.pop_all()
        return self

    def url(self, name):
        if name == 'slow.mp4' and not (self.root / name).exists():
            # A valid MP4 free box leaves enough data for several progress callbacks.
            size = 1024 * 1024
            with (self.root / name).open('wb') as out:
                out.write((self.root / 'clip.mp4').read_bytes())
                out.write(size.to_bytes(4, 'big') + b'free' + bytes(size - 8))
        return f'http://127.0.0.1:{self.port}/{name}'

    def dash(self):
        if not (self.root / 'manifest.mpd').exists():
            subprocess.run([
                str(FFMPEG), '-nostdin', '-v', 'error', '-i', 'clip.mp4',
                '-map', '0:v:0', '-map', '0:a:0', '-c', 'copy',
                '-f', 'dash', '-adaptation_sets', 'id=0,streams=v id=1,streams=a',
                'manifest.mpd',
            ], cwd=self.root, check=True, timeout=15)
        return self.url('manifest.mpd')

    def __exit__(self, *args):
        self.resources.close()
