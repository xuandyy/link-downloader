"""VOD fragments stay in a bounded read window. Only the owner writes the stream."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
import time

from app import fastdl, fragfix
from macos.engine.media_core import MediaError
from macos.engine.media_requests import download_length, range_identity


def options(task):
    # Never ask yt-dlp to adopt, truncate or remove a .ytdl or -FragN file.
    return {'_no_ytdl_file': True, 'continuedl': False, 'mac_vod': task}


def duration(task):
    return task.video.duration or getattr(task, 'manifest_duration', 0)


def summary(task):
    if hasattr(task, 'saved_summary'):
        return task.saved_summary
    count, seconds, _ = task._frag.missing_summary(duration(task))
    if not count:
        return {}
    result = dict(missingFragments=count)
    if seconds:
        result['missingSeconds'] = seconds
    return result


def _read(fd, info, fragment, entities):
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import HTTPError, TransportError

    headers = dict(info.get('http_headers') or {})
    headers['Accept-Encoding'] = 'identity'
    span = fragment.get('byte_range')
    if span:
        start, end = span['start'], span['end']
        headers['Range'] = f'bytes={start}-{end-1}'
        if prior := entities.get(fragment['url']):
            headers['If-Range'] = prior[1]
    transport_error = False
    for attempt in range(fragfix.GONE_TRIES + fragfix.KNOWN_RETRIES):
        if fd.params['vd_cancel']():
            raise fastdl.Cancelled()
        try:
            request = Request(fragment['url'], data=info.get('request_data'), headers=headers)
            with fd.ydl.urlopen(request) as response:
                if response.status != (206 if span else 200):
                    raise MediaError('invalid_response')
                length = download_length(response.headers, fd.params['mac_vod'].network, 'invalid_fragment')
                if span:
                    identity = range_identity(response, start, end)
                    if entities.setdefault(fragment['url'], identity) != identity:
                        raise MediaError('entity_changed')
                data = response.read()
                if not data or (length is not None and len(data) != length) or fastdl.is_page(data):
                    raise MediaError('invalid_fragment')
                if span and len(data) != end - start:
                    raise MediaError('short_range')
                return data, headers
        except HTTPError as exc:
            exc.close()
            if exc.status not in fragfix.GONE_STATUS:
                raise MediaError('fragment_refused') from None
        except TransportError:
            transport_error = True
        time.sleep(.05 * (attempt + 1))
    if transport_error:
        raise MediaError('fragment_disconnected')
    return None, headers


def _append(fd, ctx, fragments, info, *, pack_func=None, finish_func=None, **kwargs):
    task = fd.params['mac_vod']
    stream = info.get('format_id') or ctx['filename']
    total = ctx.get('total_frags')
    # yt-dlp counts DASH initialization in total_frags, but HLS counts only media.
    if 'mac_hls_duration' in info:
        init = int(len(fragments) == total + 1)
        seconds = info['mac_hls_duration']
    else:
        parts = info.get('fragments')
        parts = parts if isinstance(parts, list) else []
        init = int(bool(parts and not parts[0].get('duration')))
        if total:
            total -= init
        seconds = sum(p['duration'] for p in parts if isinstance(p.get('duration'), (int, float)))
    if 0 < seconds < math.inf:
        task.manifest_duration = max(getattr(task, 'manifest_duration', 0), seconds)
    state = task._frag
    state.seen(stream, total)
    decrypt = fd.decrypter(info)
    workers = max(1, min(4, fd.params.get('concurrent_fragment_downloads', 1)))
    entities = {}
    pending = deque()
    digest = hashlib.sha256()
    written = 0
    expected = 0
    with ctx['dest_stream'] as out, ThreadPoolExecutor(max_workers=workers) as pool:
        it = iter(fragments)
        while True:
            while len(pending) < workers and (fragment := next(it, None)) is not None:
                pending.append((fragment, pool.submit(_read, fd, info, fragment, entities)))
            if not pending:
                break
            fragment, result = pending.popleft()
            expected += 1
            if fragment['frag_index'] != expected:
                raise MediaError('fragment_order')
            data, headers = result.result()
            if fd.params['vd_cancel']():
                raise fastdl.Cancelled()
            index = expected - init
            key = (stream, index)
            if data is None:
                if not total or not 1 < index < total or ctx.get('ad_frags'):
                    raise MediaError('required_fragment')
                # Recheck the last successful segment, not just the connection.
                if state.net(stream, lambda *last: fragfix.probe(fd.ydl, *last)) != 'ok':
                    raise MediaError('fragment_disconnected')
                # _read has already exhausted both upstream retry budgets.
                state.known[key] = 'gone'
                if state.failed(key, 'ok', 'gone') != 'skip':
                    raise MediaError('required_fragment')
                continue
            data = decrypt(fragment, data)
            if pack_func:
                data = pack_func(data, expected)
            if not data or out.write(data) != len(data):
                raise MediaError('short_write')
            digest.update(data)
            written += len(data)
            state.done(key, fragment['url'], headers)
            fd._hook_progress(dict(status='downloading', filename=ctx['filename'],
                                    downloaded_bytes=written, fragment_index=expected,
                                    total_bytes_estimate=(written * (total + init) // expected if total else 0),
                                    fragment_count=ctx['total_frags'], ctx_id=ctx.get('ctx_id')), info)
        if not written or (total and expected != total + init):
            raise MediaError('incomplete_media')
        if finish_func:
            tail = finish_func()
            if out.write(tail) != len(tail):
                raise MediaError('short_write')
            digest.update(tail)
    task.files.record(ctx['tmpfilename'], digest.digest())
    # The stock finalizer unlinks a filename directly when it sees zero bytes.
    # Hand off only through the task's guarded transfer.
    fd.try_rename(ctx['tmpfilename'], ctx['filename'])
    fd._hook_progress(dict(status='finished', filename=ctx['filename'],
                            downloaded_bytes=written, total_bytes=written,
                            elapsed=time.time() - ctx['started'], ctx_id=ctx.get('ctx_id')), info)
    return True


def _multiple(fd, *streams, **kwargs):
    # The standard DASH executor may propagate a failed track before joining
    # its sibling. Keep one owner of the stream write handles until all stop.
    try:
        for ctx, fragments, info in streams:
            _append(fd, ctx, fragments, info, **kwargs)
        return True
    finally:
        for ctx, _, _ in streams:
            ctx['dest_stream'].close()


def install():
    from yt_dlp.downloader.external import FFmpegFD
    from yt_dlp.downloader.fragment import FragmentFD
    from yt_dlp.downloader.hls import HlsFD
    from yt_dlp.extractor.common import InfoExtractor

    can_download = HlsFD.can_download

    def manifest(text, info, *args, **kwargs):
        # Whole seconds suffice for the gap estimate and the optional tail probe.
        try:
            info['mac_hls_duration'] = InfoExtractor()._parse_m3u8_vod_duration(text, info.get('id')) or 0
        except (ValueError, OverflowError):
            info['mac_hls_duration'] = 0
        return can_download(text, info, *args, **kwargs)

    def external(fd, filename, info):
        # FFmpeg may mux our own files but may not acquire URLs outside the
        # anonymous session or create output through its own filename logic.
        raise MediaError('unsupported_transport')

    HlsFD.can_download = staticmethod(manifest)
    FFmpegFD.real_download = external
    FragmentFD.download_and_append_fragments = _append
    FragmentFD.download_and_append_fragments_multiple = _multiple
