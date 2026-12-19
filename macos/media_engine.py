"""Headless media protocol entry point."""
import json
import os
from pathlib import Path
import sys
import select
import time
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


def serve(core, commands, replies):
    os.set_blocking(replies.fileno(), False)
    from macos.media_core import MediaError
    ready = False
    while line := commands.readline(1_048_577):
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
            reply['result'] = True
        elif not ready:
            error = 'handshake_required'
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
            else:
                write_frame(replies.fileno(), {'id': rid, 'result': {'accepted': True}})
                reply.update(event='parse_end', count=0)
                try:
                    for item in core.parse(url):
                        write_frame(replies.fileno(), dict(item, id=rid, event='item'))
                        reply['count'] += 1
                    if not reply['count']:
                        reply['code'] = 'empty_result'
                except MediaError as exc:
                    reply['code'] = exc.code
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
            try:
                serve(core, commands, replies)
            finally:
                core.close()
        except Exception:
            diagnostics.write(b'Media session failed\n')
            raise SystemExit(1) from None


if __name__ == '__main__':
    main()
