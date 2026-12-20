"""Direct HTTP streams. Keep range state in the active task, never in a sidecar."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import re
import threading
import time

from app import fastdl, fastfd
from macos.engine.media_core import MediaError
from macos.engine.media_requests import download_length
from macos.engine.media_validation import failure_detail


BLOCK = 64 * 1024


def install(current):
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.exceptions import RequestError

    original = HttpFD.real_download

    def download(fd, filename, info):
        task = getattr(current, 'task', None)
        if task is None:
            return original(fd, filename, info)
        try:
            return direct(task, fd, filename, info)
        except MediaError as exc:
            # Preserve the existing protocol code across upstream error handling.
            if detail := failure_detail(exc):
                task.files.failure = task.files.failure or task.network.failure or 'download_failed'
                task.files.detail = detail
            raise

    def direct(task, fd, filename, info):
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

        def request(**extra):
            return fd.ydl.urlopen(Request(info['url'], headers={**headers, **extra}))

        def report(size, status='downloading'):
            nonlocal done
            with progress_lock:
                done += size
                fd._hook_progress(dict(status=status, filename=filename, tmpfilename=tmp,
                                       downloaded_bytes=done, total_bytes=total,
                                       elapsed=time.monotonic() - start), info)

        # A refused initial request can trigger upstream URL renewal. Do not
        # reserve a part name until we actually have a response to write.
        with request() as first, task.files.open_part(tmp, 'wb') as out:
            if first.status != 200 or first.headers.get('Content-Encoding', 'identity') != 'identity':
                raise MediaError('invalid_response')
            total = download_length(first.headers, task.network, 'invalid_response', default=0)
            tag = first.headers.get('ETag', '')
            resumable = total > 0 and re.fullmatch(r'"[!#-~]*"', tag)
            parallel = (resumable and first.headers.get('Accept-Ranges') == 'bytes'
                        and total >= 1024 * 1024 and connections > 1)
            handle = out.fileno()

            def check_owner():
                task.files.verify_part(tmp, handle)

            def receive(response, lo, hi, *, initial=False):
                digest = hashlib.sha256()
                pos = lo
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
                return lo, pos, digest.digest()

            def fetch(bounds):
                lo, hi = bounds
                check_owner()
                with request(Range=f'bytes={lo}-{hi-1}', **{'If-Range': tag}) as response:
                    h = response.headers
                    length = download_length(h, task.network, 'entity_changed', default=hi - lo)
                    if (response.status != 206 or response.url != first.url
                            or h.get('ETag') != tag
                            or h.get('Content-Encoding', 'identity') != 'identity'
                            or h.get('Content-Range') != f'bytes {lo}-{hi-1}/{total}'
                            or length != hi - lo):
                        raise MediaError('entity_changed')
                    return receive(response, lo, hi)

            # Reuse the first request for a prefix. No speculative sparse-file
            # size is ever accepted as evidence of completion.
            prefix = receive(first, 0, 4 * BLOCK if parallel else total, initial=True)
            regions = [prefix]
            offset = prefix[1]
            if total and offset < total:
                if not resumable or not offset:
                    raise MediaError('incomplete_media')
                count = min(connections, (total - offset + BLOCK - 1) // BLOCK) if parallel else 1
                edges = [offset + (total - offset) * i // count for i in range(count + 1)]
                with ThreadPoolExecutor(max_workers=count) as pool:
                    regions.extend(pool.map(fetch, zip(edges, edges[1:])))
            check_owner()
            if not done or (total and done != total) or os.fstat(handle).st_size != done:
                raise MediaError('incomplete_media')
            whole = hashlib.sha256()
            cursor = 0
            for lo, end, expected in regions:
                if lo != cursor:
                    raise MediaError('range_gap')
                # Even one connection can split into several regions on retry.
                actual = whole if len(regions) == 1 else hashlib.sha256()
                while cursor < end:
                    data = os.pread(handle, min(end - cursor, BLOCK), cursor)
                    if not data:
                        raise MediaError('short_read')
                    whole.update(data)
                    if actual is not whole:
                        actual.update(data)
                    cursor += len(data)
                if actual.digest() != expected:
                    raise MediaError('content_changed')
        if getattr(task.files, 'detail', None) == 'transfer':
            task.files.failure = task.files.detail = None
        task.files.record(tmp, whole.digest())
        task.files.move_part(tmp, filename)
        report(0, 'finished')
        return True

    HttpFD.real_download = download
