"""Headless media protocol entry point."""
import json
import sys


def main():
    for line in sys.stdin.buffer:
        request = json.loads(line.decode('utf-8'))
        method = request['method']
        if method == 'hello':
            result = {'major': 1, 'capabilities': []}
        elif method == 'shutdown':
            result = True
        else:
            continue
        reply = {'id': request['id'], 'result': result}
        sys.stdout.buffer.write(json.dumps(reply).encode('utf-8') + b'\n')
        sys.stdout.buffer.flush()
        if method == 'shutdown':
            return


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, RecursionError):
        sys.exit("Invalid media request")
