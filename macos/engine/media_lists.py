"""One window list. A stopped request can unwind but cannot publish or advance."""
import copy
import json
import threading

from macos.engine.media_core import MediaError


class VideoLists:
    def __init__(self, core, events, reader_factory=None):
        self.core, self.events = core, events
        self.factory = reader_factory
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.active = self.handle = self.reader = self.pending = None
        self.cursors = {}

    def confirm(self, rid):
        # A page queued shortly before Stop might never be displayed.
        with self.lock:
            if not self.pending or self.pending[0] != rid:
                raise MediaError('invalid_request')
            _, handle, self.reader, key, cursor = self.pending
            if handle != self.handle:
                self.cursors.clear()
                self.handle = handle
            if key:
                self.cursors[key] = cursor
            self.pending = None

    def stop(self, *, release=False, token=None, code='cancelled', details=None):
        with self.lock:
            if token is not None and (not self.active or token is not self.active[1]):
                return
            if self.active:
                current, stop = self.active
                stop.set()
                self.active = None
                info = {key: value for key, value in (details or {}).items()
                        if key in ('stage', 'siteCode', 'httpStatus')}
                self.events.update(dict(id=current, event='list_end', code=code, **info))
            self.pending = None
            if release:
                self.reader = self.handle = None
                self.cursors.clear()

    def start(self, rid, params):
        key = params.get("key", "")
        url, handle = params.get('url'), params.get('handle')
        revision = params.get('accessRevision')
        if (not isinstance(key, str) or not isinstance(url, str) or not isinstance(handle, str) or not 1 <= len(handle) <= 64
                or revision is not None and not isinstance(revision, str)):
            raise MediaError('invalid_request')
        handle = (handle, url, revision)
        with self.lock:
            if key and self.handle and handle[0] == self.handle[0] and handle != self.handle:
                raise MediaError('access_expired')
            if key not in ('', '@sources') and handle != self.handle:
                raise MediaError('invalid_request')
            if self.active or self.pending or not self.slots.acquire(False):
                raise MediaError('busy')
            stop = threading.Event()
            self.active = rid, stop
            reader = copy.copy(self.reader) if key and handle == self.handle else None
            cursor = self.cursors.get(key, (1, set(), False))
        threading.Thread(target=self._run, args=(rid, stop, url, handle, revision, reader, key, cursor), daemon=True).start()

    def _run(self, rid, stop, url, handle, revision, reader, key, cursor):
        from macos.engine import media_bili
        timer = threading.Timer(60, self.stop, kwargs=dict(token=stop, code='timeout'))
        timer.start()
        try:
            if media_bili.is_short(url):
                final = media_bili.resolve_short(url, stop)
                result = dict(url=final, kind=(media_bili.classify(final) or {}).get('type', ''))
                reader = None
            else:
                reader = reader or (self.factory or media_bili.Reader)(self.core, url, revision)
                page, seen, alt = cursor
                if not page:
                    raise MediaError('invalid_request')
                result = reader.read(key, page, seen, alt, stop=stop)
            entries = result.pop('entries', [])
            frames = [dict(id=rid, event='list_items', entries=entries[i:i+40])
                      for i in range(0, len(entries), 40)]
            frames.append(dict(result, id=rid, event='list_end', count=len(entries)))
            if any(len(json.dumps(frame, allow_nan=False)) >= 1048576 for frame in frames):
                raise MediaError('list_failed')
            with self.lock:
                if stop.is_set():
                    return
                if reader:
                    current = result.get('source', {}).get('key')
                    if current:
                        next_page = page + 1 if result['more'] else 0
                        cursor = next_page, seen.union(row['url'] for row in entries), result.get('alt', False)
                    self.pending = rid, handle, reader, current, cursor
                for frame in frames:
                    self.events.update(frame)
                self.active = None
        except MediaError as exc:
            self.stop(token=stop, code=exc.code, details=exc.details)
        except Exception:
            self.stop(token=stop, code='list_failed')
        finally:
            timer.cancel()
            self.slots.release()
