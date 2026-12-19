"""Headless media protocol entry point."""
import json
import os
from pathlib import Path
import sys
import select
import time
import threading
from uuid import uuid4
from collections import deque
from urllib.parse import urlsplit


def write_frame(fd, message):
    data = memoryview(json.dumps(message, allow_nan=False).encode() + b'\n')
    deadline = time.monotonic() + 3
    while data:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
            raise TimeoutError('reader stopped')
        try:
            data = data[os.write(fd, data):]
        except BlockingIOError:
            continue


def supported(url):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme in ('http', 'https') and bool(parts.hostname)
                and parts.username is None and parts.port != 0)
    except ValueError:
        return False


class TaskEvents:
    """Wake the protocol loop without ever writing to the client on a worker."""
    def __init__(self):
        self.reader, self.writer = os.pipe()
        os.set_blocking(self.writer, False)
        self.lock = threading.Lock()
        self.pending = deque()
        self.progress = {}
        self.overflow = False
        self.parsing = None
        self.count = 0

    def begin_parse(self, rid):
        with self.lock:
            if self.parsing is not None:
                return False
            self.parsing, self.count = rid, 0
            return True

    def update(self, data):
        with self.lock:
            if self.overflow:
                return
            if data.get('event') == 'parse_end':
                self.parsing = None
            elif data.get('event') == 'item':
                self.count += 1
            task = data.get('taskId')
            if data.get('status') == 'progress' and task in self.progress:
                self.progress[task].update(data)
                return
            if len(self.pending) >= 256:
                self.overflow = True
                return
            event = dict(data, event='task') if task else data
            if data.get('status') == 'progress':
                self.progress[task] = event
            if not self.pending:
                os.write(self.writer, b'x')
            self.pending.append(event)

    def take(self):
        with self.lock:
            if self.overflow:
                raise BufferError('terminal event backlog')
            os.read(self.reader, 1)
            batch, self.pending = self.pending, deque()
            self.progress.clear()
            return batch

    def finish(self):
        with self.lock:
            if self.overflow:
                raise BufferError('terminal event backlog')
            self.overflow = True
            if self.parsing is not None:
                self.pending.append(dict(id=self.parsing, event='parse_end', count=self.count, code='interrupted'))
            return self.pending

    def close(self):
        with self.lock:
            self.overflow = True
            os.close(self.reader)
            os.close(self.writer)


def frames(commands, replies, events):
    buffer = bytearray()
    while True:
        readable = select.select([commands, events.reader], [], [])[0]
        if events.reader in readable:
            for event in events.take():
                write_frame(replies.fileno(), event)
        if commands in readable:
            chunk = os.read(commands.fileno(), 65536)
            if not chunk:
                if buffer:
                    raise ValueError('truncated frame')
                return
            buffer.extend(chunk)
            while (end := buffer.find(b'\n')) >= 0:
                yield bytes(buffer[:end + 1])
                del buffer[:end + 1]
            if len(buffer) > 1_048_576:
                raise ValueError('oversized frame')


def parse_items(core, url, rid, events):
    from macos.media_core import MediaError
    end = dict(id=rid, event='parse_end', count=0)
    try:
        for item in core.parse(url):
            events.update(dict(item, id=rid, event='item'))
            end['count'] += 1
        if not end['count']:
            end['code'] = 'empty_result'
    except MediaError as exc:
        end['code'] = exc.code
    except Exception:
        end['code'] = 'parse_failed'
    events.update(end)


def serve(core, commands, replies, events):
    os.set_blocking(replies.fileno(), False)
    from macos.media_core import MediaError
    parser = None
    ready = False
    for line in frames(commands, replies, events):
        if len(line) > 1_048_576 or not line.endswith(b'\n'):
            raise ValueError('invalid frame')
        request = json.loads(line.decode('utf-8'))
        if not isinstance(request, dict):
            request = {}
        rid = request.get('id')
        if type(rid) is not int or not 0 <= rid < 2**53:
            rid = None
        method = request.get('method')
        params = request.get('params', {})
        reply = {'id': rid}
        error = None
        if rid is None or not isinstance(method, str) or not isinstance(params, dict):
            error = 'invalid_request'
        elif method == 'hello':
            if type(params.get('major')) is not int:
                error = 'invalid_request'
            elif params['major'] != 1:
                error = 'incompatible_version'
            else:
                ready = True
                reply['result'] = {'major': 1, 'capabilities': core.capabilities,
                                   'credentials': core.credentials_available}
        elif method == 'shutdown':
            core.stop_downloads()
            if parser:
                parser.join(timeout=.2)
            for message in events.finish():
                write_frame(replies.fileno(), message)
            reply['result'] = True
        elif not ready:
            error = 'handshake_required'
        elif method == 'cancel':
            if not isinstance(params.get('taskId'), str):
                error = 'invalid_request'
            else:
                try:
                    core.cancel(params['taskId'])
                    reply['result'] = {'accepted': True}
                except MediaError as exc:
                    error = exc.code
        elif method == 'download':
            fields = [params.get(key) for key in ('resultId', 'formatId', 'directory')]
            if not all(isinstance(value, str) and value for value in fields):
                error = 'invalid_request'
            else:
                task = uuid4().hex
                try:
                    core.download(*fields, task, events.update)
                    reply['result'] = {'taskId': task}
                except MediaError as exc:
                    reply['error'] = dict(code=exc.code, **exc.details)
        elif method == 'release':
            if not isinstance(params.get('resultId'), str):
                error = 'invalid_request'
            else:
                try:
                    core.release(params['resultId'])
                    reply['result'] = True
                except MediaError as exc:
                    error = exc.code
        elif method == 'parse':
            url = params.get('url')
            if not supported(url):
                error = 'unsupported_url'
            elif not events.begin_parse(rid):
                error = 'busy'
            else:
                reply['result'] = {'accepted': True}
                parser = threading.Thread(target=parse_items, args=(core, url, rid, events), daemon=True)
                parser.start()
        else:
            error = 'unknown_method'
        if error:
            reply['error'] = {'code': error}
        write_frame(replies.fileno(), reply)
        if method == 'shutdown' and not error:
            return


def main():
    if not os.isatty(0) and os.getpgrp() != os.getpid():
        os.setpgid(0, 0)
    # Only these non-inheritable descriptors may carry the protocol. Library
    # prints and inherited FFmpeg standard streams cannot consume commands.
    with (os.fdopen(os.dup(0), 'rb') as commands, os.fdopen(os.dup(1), 'wb') as replies,
          os.fdopen(os.dup(2), 'wb') as diagnostics, open(os.devnull, 'r+b') as null):
        for fd in range(3):
            os.dup2(null.fileno(), fd)
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from macos.media_core import MediaCore
            core = MediaCore()
            events = TaskEvents()
            try:
                serve(core, commands, replies, events)
            finally:
                try:
                    core.close()
                finally:
                    events.close()
        except Exception:
            diagnostics.write(b'Media session failed\n')
            raise SystemExit(1) from None


if __name__ == '__main__':
    main()
