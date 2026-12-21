"""Headless media protocol entry point."""
import base64
import json
import queue
import math
import os
from pathlib import Path
import sys
import select
import time
import threading
from uuid import uuid4
from collections import deque
from contextlib import closing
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


def decode_request(line):
    # JSON decoders can disagree about which duplicate key wins. Never let
    # an ambiguous method or identifier dispatch a side effect.
    def unique(fields):
        value = dict(fields)
        if len(value) != len(fields):
            raise ValueError('Duplicate field')
        return value

    def reject_number(_):
        raise ValueError('Non-finite number')

    def finite(raw):
        number = float(raw)
        if not math.isfinite(number):
            reject_number(raw)
        return number

    def compatible(value, depth=0):
        if depth > 512:
            raise ValueError('JSON nesting limit')
        if isinstance(value, dict):
            for key, item in value.items():
                key.encode('utf-8')
                compatible(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                compatible(item, depth + 1)
        elif isinstance(value, str):
            value.encode('utf-8')  # Reject unpaired surrogate escapes.

    text = line.decode('utf-8')
    try:
        request = json.loads(text, object_pairs_hook=unique, parse_constant=reject_number, parse_float=finite)
        compatible(request)
    except json.JSONDecodeError:
        raise  # Damaged protocol, not a request-level field error.
    except (ValueError, RecursionError):
        return {}  # Includes integers above the Python conversion limit.
    return request if isinstance(request, dict) else {}


def supported(url):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme in ('http', 'https') and bool(parts.hostname)
                and parts.username is None and parts.port != 0)
    except ValueError:
        return False


def resolve(text):
    from app.core.links import extract_urls
    from macos.engine.media_core import MediaError

    if not isinstance(text, str) or len(text) > 16384:
        raise MediaError('invalid_request')
    # Check the original authority before upstream's ASCII link extractor can
    # truncate a Unicode password and mistake the user name for the host.
    import re
    from urllib.parse import quote
    for authority in re.findall(r'(?i)https?://([^/?#\s]*)', text):
        if '@' in authority or '\\' in authority:
            raise MediaError('unsupported_url')

    def ascii_url(match):
        try:
            parts = urlsplit(match.group())
            host = parts.netloc.encode('idna').decode('ascii')
            return quote(parts._replace(netloc=host).geturl(), safe=":/?#[]@!$&'()*+,;=%~")
        except (ValueError, UnicodeError):
            raise MediaError('unsupported_url') from None

    # Separate adjacent share links before quoting their Unicode paths. Keep
    # nested values (?next=https://...) inside the original query. Upstream
    # still handles trailing punctuation, balanced parentheses, BVs and dedup.
    text = re.sub(r'(?i)(?<!=)(?=https?://)', ' ', text)
    text = re.sub(r'(?i)https?://[^\s，。！？、；“”‘’〈〉《》【】（）<>"]+', ascii_url, text)
    urls = extract_urls(text)
    if not urls:
        raise MediaError('unsupported_url' if ':' in text else 'no_link')
    if len(urls) != 1:
        raise MediaError('multiple_links')
    if not supported(urls[0]):
        raise MediaError('unsupported_url')
    return urls[0]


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
            if data.get('event') == 'item':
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
            # The protocol loop emits this entire batch before taking new
            # commands. Enqueuing a terminal alone is too early to accept one.
            if any(item.get('event') == 'parse_end' for item in batch):
                self.parsing = None
            self.progress.clear()
            return batch

    def finish(self):
        with self.lock:
            if self.overflow:
                raise BufferError('terminal event backlog')
            self.overflow = True
            if self.parsing is not None and not any(
                    item.get('event') == 'parse_end' for item in self.pending):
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


PARSE_TIMEOUT = 90


def parse_items(core, url, rid, events, slots, *, timer_factory=threading.Timer, access_revision=None, list_limit=None):
    from macos.engine.media_core import MediaError
    # A timed-out extractor can return after the next request. Never let
    # its old items consume a result slot or reach the new session.
    lock = threading.Lock()
    finished = False
    count = 0

    def finish(code=None):
        nonlocal finished
        with lock:
            if finished:
                return
            finished = True
            end = dict(id=rid, event='parse_end', count=count)
            if code or not count:
                end['code'] = code or 'empty_result'
            events.update(end)

    timer = timer_factory(PARSE_TIMEOUT, finish, args=('timeout',))
    timer.start()
    try:
        items = core.parse(url) if access_revision is None else core.parse(url, access_revision=access_revision)
        if list_limit is not None:
            # The upstream extractor already limits a parse to 64 items. Publish
            # all of a selection or none, never evict an earlier preview.
            items = list(items)
            if len(items) > list_limit or len(core.results) + len(items) > 64:
                finish('list_capacity')
                return
        for item, video, formats in items:
            with lock:
                if finished:
                    return
                core.retain(item['resultId'], video, formats)
                events.update(dict(item, id=rid, event='item'))
                count += 1
        finish()
    except MediaError as exc:
        finish(exc.code)
    except Exception:
        finish('parse_failed')
    finally:
        timer.cancel()
        slots.release()


class Covers:
    """Bound both slow hosts and the amount of artwork queued for a session."""
    def __init__(self, core, events):
        self.core = core
        self.jobs = queue.Queue(maxsize=64)
        self.events = events
        self.workers = 0

    def request(self, rid, result_id):
        try:
            self.jobs.put_nowait((rid, result_id))
        except queue.Full:
            from macos.engine.media_core import MediaError
            raise MediaError('busy') from None
        if self.workers < 4:
            threading.Thread(target=self.run, daemon=True).start()
            self.workers += 1

    def run(self):
        while True:
            rid, result_id = self.jobs.get()
            data = None
            try:
                image = self.core.fetch_cover(result_id)
                if image and len(image) <= 512 * 1024:
                    data = base64.b64encode(image).decode('ascii')
            except Exception:
                pass  # An expired result or unavailable thumbnail needs only a placeholder.
            self.events.update(dict(id=rid, event='cover', resultId=result_id, data=data))


def receive_grants(store, channel):
    """No command protocol, diagnostics or reusable data on the return path."""
    from macos.engine.media_core import MediaError
    try:
        with channel, channel.makefile('rb') as messages:
            while True:
                line = messages.readline(262145)
                if len(line) > 262144 or not line.endswith(b'\n'):
                    return
                payload = decode_request(line)
                try:
                    if set(payload) == {'revoke'} and isinstance(payload['revoke'], str):
                        store.revoke(payload['revoke'])
                    elif set(payload) == {'site', 'revision', 'identity', 'cookies'}:
                        store.install(**payload)
                    else:
                        return
                except MediaError:
                    channel.sendall(b'\0')
                else:
                    channel.sendall(b'\1')
                del payload, line
    except (OSError, ValueError, TypeError):
        pass
    finally:
        store.revoke_all()


def serve(core, commands, replies, events, tools, library_path=None, samples=False, private=False):
    os.set_blocking(replies.fileno(), False)
    from macos.engine.media_core import MediaError
    ready = False
    from macos.engine.media_lists import VideoLists
    lists = VideoLists(core, events)
    covers = Covers(core, events)
    # One active parser plus at most one still unwinding after timeout.
    slots = threading.BoundedSemaphore(2)
    for line in frames(commands, replies, events):
        if len(line) > 1_048_576 or not line.endswith(b'\n'):
            raise ValueError('invalid frame')
        request = decode_request(line)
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
                extra = ['jobsV1', 'subtitlesV1'] if library_path else []
                if private:
                    extra.append('sessionGrantsV1')
                reply['result'] = {'major': 1, 'capabilities': core.capabilities + extra,
                                   'credentials': core.credentials_available}
        elif method == 'shutdown':
            try:
                core.stop_downloads()
            except (MediaError, TimeoutError):
                if not core.jobs:
                    raise
                reply['error'] = dict(code='library_write', jobIds=core.jobs.unsaved())
                write_frame(replies.fileno(), reply)
                continue
            lists.stop(release=True)
            pending = events.finish()
            tools.close()
            for message in pending:
                write_frame(replies.fileno(), message)
            reply['result'] = True
        elif not ready:
            error = 'handshake_required'
        elif method == 'openLibrary' and library_path:
            from macos.engine.media_library import Library
            from macos.engine.media_jobs import Jobs
            try:
                if core.library is None:
                    core.library = Library(library_path, samples)
                if not core.jobs:
                    core.jobs = Jobs(core.library)
                reply['result'] = core.library.settings()
                core.downloads.extended = True
            except MediaError as exc:
                error = exc.code
        elif method == 'settings' and core.library:
            try:
                reply['result'] = core.library.settings(params)
            except MediaError as exc:
                error = exc.code
        elif method in ('continue', 'retry') and core.jobs:
            try:
                reply['result'] = core.jobs.resume(core, params, method, events.update)
            except MediaError as exc:
                error = exc.code
        elif method == 'reconcile' and core.jobs:
            try:
                reply['result'] = core.jobs.reconcile(params, events.update)
            except MediaError as exc:
                error = exc.code
        elif method in ('removeHistory', 'clearHistory') and core.jobs:
            try:
                reply['result'] = core.jobs.remove_history(params, clear=method == 'clearHistory')
            except MediaError as exc:
                error = exc.code
        elif method in ('jobs', 'history') and core.jobs:
            try:
                reply['result'] = core.jobs.page(params, history=method == 'history')
            except MediaError as exc:
                error = exc.code
        elif method in ('pause', 'cancel') and core.jobs:
            try:
                reply['result'] = core.jobs.control(core.downloads, params, method)
            except MediaError as exc:
                error = exc.code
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
            if (not all(isinstance(value, str) and value for value in fields)
                    or type(params.get('subtitles', False)) is not bool
                    or (params.get('subtitles') and not core.jobs)):
                error = 'invalid_request'
            else:
                task = uuid4().hex
                try:
                    expected = None
                    if 'directoryDevice' in params or 'directoryInode' in params:
                        expected = (params.get('directoryDevice'), params.get('directoryInode'))
                    reply['result'] = core.download(*fields, task, events.update, expected, params)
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
        elif method == 'cover':
            result_id = params.get('resultId')
            if not isinstance(result_id, str):
                error = 'invalid_request'
            else:
                try:
                    core.cover_url(result_id)
                    covers.request(rid, result_id)
                    reply['result'] = {'accepted': True}
                except MediaError as exc:
                    error = exc.code
        elif method == 'videoList':
            try:
                lists.start(rid, params)
                reply['result'] = dict(accepted=True)
            except MediaError as exc:
                error = exc.code
        elif method == 'confirmList':
            try:
                lists.confirm(params.get('request'))
                reply['result'] = True
            except MediaError as exc:
                error = exc.code
        elif method == 'stopList':
            lists.stop(release=params.get('release') is True)
            reply['result'] = True
        elif method == 'resolve':
            try:
                url = resolve(params.get('text'))
                reply['result'] = dict(url=url)
                if params.get('lists') is True:
                    from macos.engine.media_bili import classify, is_short
                    reply['result']['kind'] = 'short' if is_short(url) else (classify(url) or {}).get('type', '')
            except MediaError as exc:
                error = exc.code
        elif method == 'parse':
            url = params.get('url')
            if not supported(url):
                error = 'unsupported_url'
            elif 'accessRevision' in params and not isinstance(params['accessRevision'], str):
                error = 'invalid_request'
            elif 'listLimit' in params and (type(params['listLimit']) is not int or not 1 <= params['listLimit'] <= 64):
                error = 'invalid_request'
            elif not slots.acquire(blocking=False):
                error = 'busy'
            elif not events.begin_parse(rid):
                slots.release()
                error = 'busy'
            else:
                reply['result'] = {'accepted': True}
                parser = threading.Thread(target=parse_items, args=(core, url, rid, events, slots),
                                          kwargs={'access_revision': params.get('accessRevision'),
                                                  'list_limit': params.get('listLimit')}, daemon=True)
                parser.start()
        else:
            error = 'unknown_method'
        if error:
            reply['error'] = {'code': error}
        write_frame(replies.fileno(), reply)
        if method == 'shutdown' and not error:
            return


def main():
    # Only these non-inheritable descriptors may carry the protocol. Library
    # prints and inherited FFmpeg standard streams cannot consume commands.
    with (os.fdopen(os.dup(0), 'rb') as commands, os.fdopen(os.dup(1), 'wb') as replies,
          os.fdopen(os.dup(2), 'wb') as diagnostics, open(os.devnull, 'r+b') as null):
        for fd in range(3):
            os.dup2(null.fileno(), fd)
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from macos.engine.media_process import ToolGroup
            from macos.engine.media_core import MediaCore
            with closing(ToolGroup()) as tools, closing(TaskEvents()) as events, closing(MediaCore()) as core:
                args = sys.argv[1:]
                path = args[1] if len(args) >= 2 and args[0] == '--library' else None
                private = bool(path and '--private-channel' in args[2:])
                if private:
                    import socket
                    channel = socket.socket(fileno=os.dup(diagnostics.fileno()))
                    if channel.family != socket.AF_UNIX or channel.type != socket.SOCK_STREAM:
                        raise ValueError
                    threading.Thread(target=receive_grants, args=(core.access, channel), daemon=True).start()
                serve(core, commands, replies, events, tools, path,
                      '--allow-loopback-samples' in args[2:], private)
        except Exception:
            diagnostics.write(b'Media session failed\n')
            raise SystemExit(1) from None


if __name__ == '__main__':
    main()
