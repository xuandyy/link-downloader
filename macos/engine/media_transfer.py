"""Direct HTTP streams. Reuse only verified regions of a strong entity."""
import hashlib
import os
import re
import time

from app import fastdl, fastfd
from macos.engine.media_core import ACCESS_FAILURES, MediaError
from macos.engine.media_requests import ambiguous_headers, download_length, range_identity, strong_tag
from macos.engine.media_validation import failure_detail


BLOCK = 64 * 1024
_MAX_REGIONS = 256


def _fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def digest(fd, start=0, end=None):
    """One read for a finished file, or the saved bytes of a paused transfer."""
    end = os.fstat(fd).st_size if end is None else end
    checksum = hashlib.sha256()
    while start < end:
        data = os.pread(fd, min(end - start, 1024 * 1024), start)
        if not data:
            raise MediaError('short_read')
        checksum.update(data)
        start += len(data)
    return checksum.digest()


def _checkpoint(handle, total, gaps):
    regions = []
    cursor = 0
    for lo, end in [*gaps, (total, total)]:
        if lo > cursor:
            regions.append([cursor, lo, digest(handle, cursor, lo).hex()])
        cursor = end
    return regions if 0 < len(regions) <= _MAX_REGIONS else None


def _restore(handle, saved, total):
    rows = saved.get('regions')
    if not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_REGIONS:
        raise MediaError('restart_required')
    missing = []
    cursor = 0
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise MediaError('restart_required')
        lo, end, expected = row
        if (type(lo) is not int or type(end) is not int or not cursor <= lo < end <= total
                or not isinstance(expected, str) or digest(handle, lo, end).hex() != expected):
            raise MediaError('restart_required')
        if lo > cursor:
            missing.append((cursor, lo))
        cursor = end
    if cursor < total:
        missing.append((cursor, total))
    if os.fstat(handle).st_size != cursor:
        raise MediaError('restart_required')
    return missing


def install(current):
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking.common import Request
    from yt_dlp.networking.exceptions import HTTPError, RequestError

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
                code = task.files.failure or task.network.failure
                task.files.failure = code if code in ACCESS_FAILURES else 'restart_required'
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
        tmp = fd.temp_name(filename)
        name = os.path.basename(tmp)
        persistent = (getattr(task.files, 'extended', False) is True and len(task.option.streams) == 1
                      and re.fullmatch(r'stream\.[a-zA-Z0-9]{1,12}\.part', name))
        if saved is not None and (not persistent or not isinstance(saved, dict)
                                  or saved.get('name') != name
                                  or saved.get('requestHash') != _fingerprint(info['url'])):
            raise MediaError('restart_required')

        def request(method='GET', **extra):
            try:
                return fd.ydl.urlopen(Request(info['url'], method=method, headers={**headers, **extra}))
            except HTTPError as exc:
                if exc.status not in (401, 403, 412, 429):
                    raise
                exc.close()
                code = task.network.failure
                if exc.status in (412, 429) or code not in ACCESS_FAILURES:
                    code = 'site_restricted'
                task.files.failure = code
                raise MediaError(code) from None

        def report(done, total, speed, status='downloading'):
            fd._hook_progress(dict(status=status, filename=filename, tmpfilename=tmp,
                                   downloaded_bytes=done, total_bytes=total, speed=speed,
                                   elapsed=time.monotonic() - start), info)

        # On resume, never issue a speculative full GET. Obtain the strong tag
        # via HEAD so neither it nor signed URLs need to survive application exit.
        with request('HEAD' if saved is not None else 'GET') as first:
            if (first.status != 200 or first.headers.get('Content-Encoding', 'identity') != 'identity'
                    or 'Content-Range' in first.headers or ambiguous_headers(first.headers)):
                raise MediaError('invalid_response')
            total = download_length(first.headers, task.network, 'invalid_response', default=0)
            tag = strong_tag(first.headers)
            resumable = total > 0 and tag is not None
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

            def open_range(url, headers):
                try:
                    response = request(**headers, **{'If-Range': tag})
                except (MediaError, RequestError) as exc:
                    if isinstance(exc, MediaError) or task.network.failure in ACCESS_FAILURES:
                        raise fastdl.ChangedStream() from exc
                    raise
                try:
                    lo, last = map(int, headers['Range'][6:].split('-'))
                    length = download_length(response.headers, task.network, 'entity_changed')
                    if (range_identity(response, lo, last + 1) != (first.url, tag, total)
                            or length != last + 1 - lo and (saved or length is not None)):
                        raise MediaError('entity_changed')
                    return response
                except MediaError as exc:
                    response.close()
                    raise fastdl.ChangedStream() from exc

            transfer = fastdl.FastDownloader(
                [info['url']], {}, tmp, open_range, total_hint=total, bind_part=True,
                connections=connections if parallel else 1, min_split=256 * 1024,
                is_cancelled=lambda: bool(task._stop), on_progress=report)
            with (task.files.open_resume(tmp) if saved is not None else task.files.open_part(tmp, 'wb')) as out:
                handle = out.fileno()
                filling = False
                try:
                    if saved is not None:
                        missing = _restore(handle, saved, total)
                        transfer.done = total - sum(hi - lo for lo, hi in missing)
                    else:
                        try:
                            transfer.write_response(out, first, first.read(BLOCK), limit=4 * BLOCK if parallel else None)
                        except RequestError:
                            if not resumable or not transfer.done:
                                raise
                        missing = [(transfer.done, total)] if transfer.done < total else []
                    if missing:
                        if not resumable or not transfer.done:
                            raise MediaError('incomplete_media')
                        task.files.verify_part(tmp, handle)
                        filling = True
                        transfer.fill_ranges(out, missing)
                    out.flush()
                    task.files.verify_part(tmp, handle)
                    if not transfer.done or (total and transfer.done != total) or os.fstat(handle).st_size != transfer.done:
                        raise MediaError('incomplete_media')
                    whole = digest(handle)
                except fastdl.ChangedPart:
                    raise MediaError('ownership_changed') from None
                except (fastdl.ChangedStream, fastdl.DownloadFailed) as exc:
                    raise MediaError('entity_changed') from exc
                except fastdl.Cancelled:
                    from yt_dlp.utils import DownloadCancelled
                    raise DownloadCancelled() from None
                finally:
                    if entity and task._stop == 'pause' and transfer.done:
                        out.flush()
                        task.files.verify_part(tmp, handle)
                        gaps = transfer.pending_ranges() if filling else [(transfer.done, total)]
                        if regions := _checkpoint(handle, total, gaps):
                            task.files.checkpoint = dict(entity, regions=regions)
        if getattr(task.files, 'detail', None) == 'transfer':
            task.files.failure = task.files.detail = None
        task.files.record(tmp, whole)
        task.files.move_part(tmp, filename)
        report(transfer.done, total, None, 'finished')
        return True

    HttpFD.real_download = download
