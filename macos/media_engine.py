"""Headless media protocol entry point."""
import json
import os
from pathlib import Path
import sys


def serve(core, commands, replies):
    for line in commands:
        request = json.loads(line.decode('utf-8'))
        method = request['method']
        if method == 'hello':
            result = {'major': 1, 'capabilities': core.capabilities,
                      'credentials': core.credentials_available}
        elif method == 'shutdown':
            result = True
        else:
            continue
        reply = {'id': request['id'], 'result': result}
        replies.write(json.dumps(reply).encode('utf-8') + b'\n')
        replies.flush()
        if method == 'shutdown':
            return


def main():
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
