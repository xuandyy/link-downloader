"""Direct HTTP streams. Reuse only verified regions of a strong entity."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import re
import threading
import time

from app import fastfd
from macos.engine.media_core import MediaError
from macos.engine.media_requests import download_length
from macos.engine.media_validation import failure_detail


BLOCK = 64 * 1024
_MAX_REGIONS = 256


def _fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _ambiguous(headers):
    # A Message can contain multiple values even if .get() exposes only one.
    names = [key.lower() for key in headers]
    return (any(names.count(key) > 1 for key in ('etag', 'content-range', 'content-length', 'content-encoding'))
            or ('transfer-encoding' in names and 'content-length' in names))


def _verify_regions(handle, regions, *, complete):
    """Compare readback with receipt hashes. Only complete coverage yields a file hash."""
    whole = hashlib.sha256() if complete else None
    cursor = 0
    for lo, end, expected in regions:
        if lo < cursor or (complete and lo != cursor):
            raise MediaError('range_gap')
        # Even one connection can split into several regions on retry.
        actual = whole if complete and len(regions) == 1 else hashlib.sha256()
        cursor = lo
        while cursor < end:
            data = os.pread(handle, min(end - cursor, BLOCK), cursor)
            if not data:
                raise MediaError('short_read')
            actual.update(data)
            if whole is not None and actual is not whole:
                whole.update(data)
            cursor += len(data)
        if actual.digest() != expected:
            raise MediaError('content_changed')
    if cursor != os.fstat(handle).st_size:
        raise MediaError('incomplete_media')
    if complete:
        return whole.digest()


def _restore(handle, saved, total):
    rows = saved.get('regions')
    if not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_REGIONS:
        raise MediaError('restart_required')
    regions, missing = [], []
    cursor = 0
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise MediaError('restart_required')
        lo, end, digest = row
        if (type(lo) is not int or type(end) is not int or not cursor <= lo < end <= total
                or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest)):
            raise MediaError('restart_required')
        if lo > cursor:
            missing.append((cursor, lo))
        regions.append((lo, end, bytes.fromhex(digest)))
        cursor = end
    if cursor < total:
        missing.append((cursor, total))
    _verify_regions(handle, regions, complete=False)
    return regions, missing


def install(current):
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.exceptions import RequestError

    original = HttpFD.real_download

    def download(fd, filename, info):
        task = getattr(current, 'task', None)
        if task is None:
            return original(fd, filename, info)
        saved = task.files.resume if getattr(task.files, 'extended', False) is True else None
        try:
            return direct(task, fd, filename, info, saved)
        except (MediaError, RequestError, OSError) as exc:
            if saved is not None and not task._stop:
                # A successful HEAD does not prove that the range itself is authorized.
                code = task.network.failure
                task.files.failure = code if code in ('access_expired', 'access_denied') else 'restart_required'
                raise MediaError(task.files.failure) from None
            # Preserve the existing protocol code across upstream error handling.
            if isinstance(exc, MediaError) and (detail := failure_detail(exc)):
                task.files.failure = task.files.failure or task.network.failure or 'download_failed'
                task.files.detail = detail
            raise

    def direct(task, fd, filename, info, saved):
        connections = fd.params.get('mac_connections', 1)
        if info.get('request_data') is not None or info.get('fragments'):
            raise MediaError('unsupported_transport')
        if not fastfd.eligible(info, dict(fd.params, vd_connections=connections)):
            connections = 1
        headers = {k: v for k, v in info.get('http_headers', {}).items()
                   if k.lower() not in ('range', 'if-range', 'accept-encoding')}
        headers['Accept-Encoding'] = 'identity'
        start = time.monotonic()
        progress_lock = threading.Lock()
        done = 0
        tmp = fd.temp_name(filename)
        name = os.path.basename(tmp)
        persistent = (getattr(task.files, 'extended', False) is True and len(task.option.streams) == 1
                      and re.fullmatch(r'stream\.[a-zA-Z0-9]{1,12}\.part', name))
        if saved is not None and (not persistent or not isinstance(saved, dict)
                                  or saved.get('name') != name
                                  or saved.get('requestHash') != _fingerprint(info['url'])):
            raise MediaError('restart_required')

        def request(method='GET', **extra):
            return fd.ydl.urlopen(Request(info['url'], method=method, headers={**headers, **extra}))

        def report(size, status='downloading'):
            nonlocal done
            with progress_lock:
                done += size
                fd._hook_progress(dict(status=status, filename=filename, tmpfilename=tmp,
                                       downloaded_bytes=done, total_bytes=total,
                                       elapsed=time.monotonic() - start), info)

        # On resume, never issue a speculative full GET. Obtain the strong tag
        # via HEAD so neither it nor signed URLs need to survive application exit.
        with request('HEAD' if saved is not None else 'GET') as first:
            if (first.status != 200 or first.headers.get('Content-Encoding', 'identity') != 'identity'
                    or 'Content-Range' in first.headers or _ambiguous(first.headers)):
                raise MediaError('invalid_response')
            total = download_length(first.headers, task.network, 'invalid_response', default=0)
            tag = first.headers.get('ETag', '')
            resumable = total > 0 and re.fullmatch(r'"[!#-~]*"', tag)
            entity = None
            if persistent and resumable:
                entity = dict(name=name, total=total, requestHash=_fingerprint(info['url']),
                              urlHash=_fingerprint(first.url), tagHash=_fingerprint(tag))
            if saved is not None and (not entity or any(saved.get(k) != v for k, v in entity.items())):
                raise MediaError('restart_required')
            # A redirect can choose a different CDN URL on each request.
            # Finish the original response instead of splitting it into
            # speculative ranges. Real gaps still require the same entity.
            parallel = (resumable and first.url == info['url']
                        and first.headers.get('Accept-Ranges') == 'bytes'
                        and total >= 1024 * 1024 and connections > 1)
            regions = []

            def check_owner():
                task.files.verify_part(tmp, handle)

            def receive(response, lo, hi, *, initial=False):
                digest = hashlib.sha256()
                pos = lo
                try:
                    while not hi or pos < hi:
                        try:
                            chunk = response.read(min(BLOCK, hi - pos) if hi else BLOCK)
                        except (RequestError, OSError):
                            check_owner()
                            if not initial or not resumable:
                                raise
                            break
                        if not chunk:
                            break
                        check_owner()
                        if os.pwrite(handle, chunk, pos) != len(chunk):
                            raise MediaError('short_write')
                        digest.update(chunk)
                        pos += len(chunk)
                        report(len(chunk))
                    if not initial and (pos != hi or response.read(1)):
                        raise MediaError('short_range')
                    return pos
                finally:
                    # A pause may surface from read() or from the progress hook.
                    if pos > lo:
                        with progress_lock:
                            regions.append((lo, pos, digest.digest()))

            def fetch(bounds):
                lo, hi = bounds
                check_owner()
                with request(Range=f'bytes={lo}-{hi-1}', **{'If-Range': tag}) as response:
                    h = response.headers
                    length = download_length(h, task.network, 'entity_changed')
                    if (response.status != 206 or response.url != first.url or _ambiguous(h)
                            or h.get('ETag') != tag
                            or h.get('Content-Encoding', 'identity') != 'identity'
                            or h.get('Content-Range') != f'bytes {lo}-{hi-1}/{total}'
                            or (length != hi - lo and (saved is not None or length is not None))):
                        raise MediaError('entity_changed')
                    receive(response, lo, hi)

            with (task.files.open_resume(tmp) if saved is not None else task.files.open_part(tmp, 'wb')) as out:
                handle = out.fileno()
                if saved is not None:
                    regions, missing = _restore(handle, saved, total)
                    done = sum(end - lo for lo, end, _ in regions)
                else:
                    missing = []
                try:
                    if saved is None:
                        offset = receive(first, 0, 4 * BLOCK if parallel else total, initial=True)
                        if total and offset < total:
                            if not resumable or not offset:
                                raise MediaError('incomplete_media')
                            count = min(connections, (total - offset + BLOCK - 1) // BLOCK) if parallel else 1
                            edges = [offset + (total - offset) * i // count for i in range(count + 1)]
                            missing = list(zip(edges, edges[1:]))
                    if missing:
                        with ThreadPoolExecutor(max_workers=min(connections, len(missing))) as pool:
                            list(pool.map(fetch, missing))
                    check_owner()
                    if not done or (total and done != total) or os.fstat(handle).st_size != done:
                        raise MediaError('incomplete_media')
                    whole = _verify_regions(handle, sorted(regions), complete=True)
                finally:
                    # Executor shutdown above joins every writer. The owner
                    # persists this only after workspace sync and settlement.
                    if entity and task._stop == 'pause' and 0 < len(regions) <= _MAX_REGIONS:
                        check_owner()
                        task.files.checkpoint = dict(entity, regions=[
                            [lo, end, digest.hex()] for lo, end, digest in sorted(regions)])
        if getattr(task.files, 'detail', None) == 'transfer':
            task.files.failure = task.files.detail = None
        task.files.record(tmp, whole)
        task.files.move_part(tmp, filename)
        report(0, 'finished')
        return True

    HttpFD.real_download = download
