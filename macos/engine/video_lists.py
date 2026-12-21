"""One window list. A stopped request can unwind but cannot publish or advance."""
import json
import threading

from macos.engine.media_core import MediaError


class VideoLists:
    def __init__(self, core, events, reader_factory=None):
        self.core, self.events = core, events
        self.factory = reader_factory
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.active = self.handle = self.reader = None

    def stop(self, *, release=False, rid=None, code='cancelled'):
        with self.lock:
            if self.active and (rid is None or self.active[0] == rid):
                current, stop = self.active
                stop.set()
                self.active = None
                self.events.update(dict(id=current, event='list_end', code=code))
            if release:
                self.reader = self.handle = None

    def start(self, rid, params):
        from macos.engine import media_bili
        url, handle = params.get('url'), params.get('handle')
        revision = params.get('accessRevision')
        if (not isinstance(url, str) or not isinstance(handle, str) or not 1 <= len(handle) <= 64
                or revision is not None and not isinstance(revision, str)):
            raise MediaError('invalid_request')
        with self.lock:
            if self.active or not self.slots.acquire(False):
                raise MediaError('busy')
            stop = threading.Event()
            self.active = rid, stop
        threading.Thread(target=self._run, args=(rid, stop, url, handle, revision), daemon=True).start()

    def _run(self, rid, stop, url, handle, revision):
        from macos.engine import media_bili
        timer = threading.Timer(60, self.stop, kwargs=dict(rid=rid, code='timeout'))
        timer.start()
        try:
            if media_bili.is_short(url):
                final = media_bili.resolve_short(url, stop)
                result = dict(url=final, kind=(media_bili.classify(final) or {}).get('type', ''))
                reader = None
            else:
                reader = (self.factory or media_bili.Reader)(self.core, url, revision)
                result = reader.read('', 1, set(), stop=stop)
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
                    self.handle, self.reader = handle, reader
                for frame in frames:
                    self.events.update(frame)
                self.active = None
        except MediaError as exc:
            self.stop(rid=rid, code=exc.code)
        except Exception:
            self.stop(rid=rid, code='list_failed')
        finally:
            timer.cancel()
            self.slots.release()
