"""VOD fragments stay in a bounded read window. Only the owner writes the stream."""
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
import re
import time

from app import fastdl, fragfix
from macos.engine.media_core import MediaError
from macos.engine.media_requests import download_length


def options(task):
    # Never ask yt-dlp to adopt, truncate or remove a .ytdl or -FragN file.
    return {'_no_ytdl_file': True, 'continuedl': False, 'mac_vod': task}


def duration(task):
    return task.video.duration or getattr(task, 'manifest_duration', 0)


def summary(task):
    if hasattr(task, 'saved_summary'):
        return task.saved_summary
    saved = task._frag.dump()
    if not saved:
        return {}
    counts = Counter(stream for stream, _, _ in saved['missing'])
    result = dict(missingFragments=max(counts.values()))
    seconds = duration(task)
    if seconds:
        result['missingSeconds'] = max(seconds * n / saved['total'][s] for s, n in counts.items())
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
                data = response.read()
                if not data or (length is not None and len(data) != length) or fastdl.is_page(data):
                    raise MediaError('invalid_fragment')
                if span:
                    match = re.fullmatch(rf'bytes {start}-{end-1}/(\d+)', response.headers.get('Content-Range', ''))
                    if not match or int(match[1]) < end or len(data) != end - start:
                        raise MediaError('short_range')
                    # Initial concurrent requests can arrive in either order.
                    # Pin their resolved representation before appending any
                    # subsequent ranges. Never combine weak validators.
                    tag = response.headers.get('ETag', '')
                    identity = response.url, tag, int(match[1])
                    if (not re.fullmatch(r'"[!#-~]*"', tag)
                            or entities.setdefault(fragment['url'], identity) != identity):
                        raise MediaError('entity_changed')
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
    durations = []
    if 'mac_hls_init' in info:
        init = info['mac_hls_init']
        durations = info['mac_hls_durations']
        if info['mac_duration']:
            task.manifest_duration = max(getattr(task, 'manifest_duration', 0), info['mac_duration'])
        # yt-dlp counts media URIs only and can omit ads. Never use the
        # original indices as a gap allowance after filtering.
        can_skip = bool(durations) and not ctx.get('ad_frags') and len(durations) == total
    else:
        # DASH counts the initialization object in total_frags. If it is
        # ambiguous never let the second object count as a skippable segment.
        parts = info.get('fragments')
        init = int(bool(isinstance(parts, list) and parts and not parts[0].get('duration')))
        if total:
            total -= init
            if isinstance(parts, list):
                lengths = [part.get('duration') for part in parts[init:]]
                if lengths and all(isinstance(n, (int, float)) and math.isfinite(n) and n > 0
                                   for n in lengths):
                    durations = lengths
                    task.manifest_duration = max(getattr(task, 'manifest_duration', 0), sum(lengths))
        can_skip = bool(total)
    state = task._frag
    state.seen(stream, total)
    decrypt = fd.decrypter(info)
    workers = max(1, min(4, fd.params.get('concurrent_fragment_downloads', 1)))
    entities = {}
    pending = deque()
    digest = hashlib.sha256()
    written = 0
    previous = None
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
                if not previous or not can_skip or not 1 < index < total:
                    raise MediaError('required_fragment')
                # A current, reachable neighbour distinguishes a local gap from
                # a dead playlist. Never send the manager into a reparse loop.
                if fragfix.probe(fd.ydl, *previous) != 'ok':
                    raise MediaError('fragment_disconnected')
                state.known[key] = 'gone'
                if state.failed(key, 'ok', 'gone') != 'skip':
                    raise MediaError('too_many_fragments')
                # Keep the actual allowance local to the affected track.
                # The user-facing estimate uses the maximum ratio across streams.
                length = durations[index-1] if durations else duration(task) / total
                if not hasattr(task, 'missing_by_track'):
                    task.missing_by_track = Counter()
                for kind in ('video', 'audio'):
                    if info.get(kind[0] + 'codec') != 'none':
                        task.missing_by_track[kind] += length
                continue
            data = decrypt(fragment, data)
            if pack_func:
                data = pack_func(data, expected)
            if not data or out.write(data) != len(data):
                raise MediaError('short_write')
            digest.update(data)
            written += len(data)
            previous = fragment['url'], headers
            state.done(key, *previous)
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


def _hls_timing(text, info):
    # Each media URI needs its own EXTINF, even when tags such as
    # EXT-X-BYTERANGE intervene. EXT-X-MAP has no media duration.
    durations = []
    media = 0
    aligned = True
    init = end = False
    for line in map(str.strip, text.splitlines()):
        if line.startswith('#EXTINF:'):
            value = line.removeprefix('#EXTINF:').partition(',')[0]
            seconds = float(value) if re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) else 0
            if 0 < seconds < math.inf:
                durations.append(seconds)
            else:
                aligned = False
        elif line.startswith('#EXT-X-MAP:'):
            init = True
        elif line == '#EXT-X-ENDLIST':
            end = True
        elif line and not line.startswith('#'):
            media += 1
            if media != len(durations):
                aligned = False
    total = sum(durations)
    if not math.isfinite(total):
        aligned = False
        total = 0
    info['mac_hls_init'] = int(init)
    info['mac_duration'] = total
    info['mac_hls_durations'] = durations if end and aligned and media == len(durations) else []


def install():
    from yt_dlp.downloader.external import FFmpegFD
    from yt_dlp.downloader.fragment import FragmentFD
    from yt_dlp.downloader.hls import HlsFD

    can_download = HlsFD.can_download

    def manifest(text, info, *args, **kwargs):
        _hls_timing(text, info)
        return can_download(text, info, *args, **kwargs)

    def external(fd, filename, info):
        # FFmpeg may mux our own files but may not acquire URLs outside the
        # anonymous session or create output through its own filename logic.
        raise MediaError('unsupported_transport')

    HlsFD.can_download = staticmethod(manifest)
    FFmpegFD.real_download = external
    FragmentFD.download_and_append_fragments = _append
    FragmentFD.download_and_append_fragments_multiple = _multiple
