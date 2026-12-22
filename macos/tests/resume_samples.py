"""Keep one synthetic direct HTTP entity alive across app restarts."""
from contextlib import ExitStack
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from macos.tests.media_samples import FFMPEG


def _movie():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'sample.mp4'
        subprocess.run([
            FFMPEG, '-nostdin', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=24:duration=5',
            '-f', 'lavfi', '-i', 'sine=frequency=440:duration=5',
            '-c:v', 'libx264', '-threads', '1', '-c:a', 'aac', '-movflags', '+faststart', path,
        ], check=True, timeout=15)
        # A valid MP4 free box provides several progress ticks per connection.
        data = path.read_bytes()
        padding = max(8, 4 * 1024 * 1024 - len(data))
        return data + padding.to_bytes(4, 'big') + b'free' + bytes(padding - 8)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        if self.server.sample.head_error:
            self.send_error(self.server.sample.head_error)
            return
        self.do_GET()

    def do_GET(self):
        sample = self.server.sample
        if self.path != '/sample.mp4':
            self.send_error(404)
            return
        if sample.member and self.headers.get('Cookie') != sample.member:
            sample.requests.append(dict(method=self.command, status=403))
            self.send_error(403)
            return
        if sample.range_error and self.command == 'GET' and self.headers.get('If-Range'):
            sample.requests.append(dict(method='GET', status=sample.range_error, ifRange=True))
            self.send_error(sample.range_error)
            return
        total = len(sample.payload)
        lo, hi = 0, total
        tag = sample.tag
        requested = self.headers.get('Range')
        matches = self.headers.get('If-Range', tag) == tag
        partial = requested is not None and matches
        if partial:
            match = re.fullmatch(r'bytes=([0-9]{1,12})-([0-9]{0,12})', requested)
            if not match:
                self.send_error(416)
                return
            lo = int(match[1])
            hi = min(total, int(match[2]) + 1) if match[2] else total
            if not 0 <= lo < hi:
                self.send_error(416)
                return
        status = 206 if partial else 200
        record = dict(method=self.command, status=status, start=lo, end=hi, sent=0,
                      ifRange=matches if 'If-Range' in self.headers else None)
        sample.requests.append(record)
        try:
            self.send_response(status)
            self.send_header('ETag', tag)
            self.send_header('Content-Type', 'video/mp4')
            if sample.parallel:
                self.send_header('Accept-Ranges', 'bytes')
            if partial:
                self.send_header('Content-Range', f'bytes {lo}-{hi-1}/{total}')
            self.send_header('Content-Length', str(hi - lo))
            self.end_headers()
            if self.command == 'GET':
                while lo < hi:
                    block = sample.payload[lo:min(hi, lo + 16384)]
                    if sample.delay(len(block)):
                        break
                    self.wfile.write(block)
                    lo += len(block)
                    record['sent'] += len(block)
                    if sample.gate_bytes is not None and sample.wait_gate(record, self.wfile.flush):
                        break
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if sample.trace:
                print(json.dumps(record), flush=True)


class ResumeSamples:
    """Request end offsets are exclusive. Sent bytes may exceed saved bytes."""

    def __init__(self, *, parallel=True, seconds=40, trace=False, gate_bytes=None):
        self.parallel = parallel
        self.seconds = seconds
        self.trace = trace
        self.gate_bytes = gate_bytes
        self.member = None
        self.range_error = None
        self.head_error = None
        self.requests = []
        self.payload = _movie()
        self.tag = '"' + hashlib.sha256(self.payload).hexdigest() + '"'
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.gated = threading.Event()
        self.release = threading.Event()
        self.next_send = 0

    def delay(self, size):
        if self.seconds <= 0:
            return self.stop.is_set()
        # All connections share one bandwidth budget, even after a pause.
        with self.lock:
            current = time.monotonic()
            deadline = max(current, self.next_send)
            self.next_send = deadline + self.seconds * size / len(self.payload)
        return self.stop.wait(deadline - current)

    def wait_gate(self, record, flush=None):
        if self.gate_bytes is None or self.release.is_set():
            return False
        if (record['status'] == 206) != self.parallel:
            return False
        if record['sent'] < self.gate_bytes:
            return False
        if flush is not None:
            flush()
        self.gated.set()
        self.release.wait()
        return self.stop.is_set()

    def __enter__(self):
        with ExitStack() as stack:
            server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), _Handler))
            server.sample = self
            self.url = f'http://127.0.0.1:{server.server_port}/sample.mp4'
            thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            stack.callback(self.release.set)
            stack.callback(self.stop.set)
            self.stack = stack.pop_all()
            return self

    def __exit__(self, *args):
        self.stack.close()


if __name__ == '__main__':
    with ResumeSamples(trace=True) as sample:
        signal.signal(signal.SIGTERM, lambda *_: sample.stop.set())
        print(sample.url, flush=True)
        print('约 40 秒下载完毕。重开应用时请保持服务运行，按 Ctrl+C 停止。', flush=True)
        try:
            sample.stop.wait()
        except KeyboardInterrupt:
            pass
