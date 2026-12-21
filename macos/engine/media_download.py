"""Translate upstream task ownership and worker completion to protocol events."""
from contextlib import ExitStack
import copy
import hashlib
import os
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4

from app import core
from app.task_files import TaskFiles
from macos.engine import media_fragments, media_subtitles, media_transfer
from macos.engine.media_core import MediaError, TOOLS
from macos.engine.media_process import ManagedTool
from macos.engine.media_requests import Network
from macos.engine.media_selection import (
    bilibili_cid, same_bilibili_stream, same_douyin_stream,
    same_work_webpage, same_x_stream, same_xiaohongshu_stream,
)
from macos.engine.media_storage import Storage, publication
from macos.engine.media_validation import failure_detail, validate_media


def _digest(fd):
    h = hashlib.sha256()
    offset = 0
    while data := os.pread(fd, 1024 * 1024, offset):
        h.update(data)
        offset += len(data)
    return h.digest()


def _tracks(task):
    if task.option.kind == 'audio':
        return ('audio',)
    if len(task.option.streams) > 1:
        return ('video', 'audio')
    info = task.video.info
    selected = next((f for f in info.get('formats', []) if f.get('format_id') == task.option.format), info)
    audio = selected.get('acodec')
    if audio == 'none':
        return ('video',)
    return ('video', 'audio' if audio else 'audio?')


class _OwnedFiles(TaskFiles):
    def __init__(self, directory, parent=None):
        super().__init__(directory)
        self.storage = Storage(directory, parent)
        self.digests = {}
        self.failure = None
        self.detail = None
        self.merged = False
        self.cleaned = False
        self.resume = self.checkpoint = None
        self.previous = self.local = self.copied_part = None

    def open_resume(self, tmp):
        from macos.engine.media_workspace import copy_part
        stream = copy_part(self.storage.folder.parent.parent, self.previous, self.resume['name'],
                           self.storage, tmp)
        try:
            self.copied_part = os.fstat(stream.fileno())
            return stream
        except OSError:
            stream.close()
            raise

    def watch(self, ydl, task):
        # Keep the original naming policy. Only the final basename crosses
        # from the private workspace to the selected directory.
        output = ydl.get_output_path

        def path(dir_type='', filename=None):
            dest = output(dir_type, filename)
            if filename and dir_type in ('', 'default', 'temp'):
                return str(self.storage.folder / Path(dest).name)
            return dest
        ydl.get_output_path = path
        return True

    def collect(self):
        # Ownership starts at exclusive creation, never at a directory scan.
        pass

    def open_part(self, path, mode):
        try:
            return os.fdopen(self.storage.create(path), mode)
        except MediaError as exc:
            self.failure = exc.code
            raise

    def verify_part(self, path, fd):
        try:
            self.storage.check(path, fd)
        except MediaError as exc:
            self.failure = exc.code
            raise

    def record(self, path, digest):
        self.digests[str(path)] = digest

    def move_part(self, source, target):
        try:
            actual = self.storage.transfer(source, target)
            if self.digests.get(str(source)) != actual:
                raise MediaError('content_changed')
            self.record(target, actual)
        except MediaError as exc:
            self.failure = exc.code
            raise

    def finished(self, path, *, changed=False):
        try:
            self.storage.check(path)
            if str(path) not in self.digests:
                raise MediaError('ownership_changed')
        except MediaError as exc:
            self.failure = exc.code
            raise

    def remember_local(self, task, inputs, target, maps):
        if not task.jobs:
            return
        # Commit this recipe only on a controlled, settled stop. A partially
        # written mux output never appears among the inputs.
        parts = [dict(key=hashlib.sha256(os.fsencode(Path(path).name)).hexdigest(),
                      digest=self.digests[str(path)].hex()) for path in inputs]
        self.local = dict(local=True, parts=parts, ext=Path(target).suffix, maps=maps,
                          duration=media_fragments.duration(task), summary=media_fragments.summary(task),
                          missing=getattr(task, 'missing_by_track', {}))

    def reprocess(self, task, notify):
        import re
        from macos.engine.media_workspace import copy_part
        recipe = self.resume
        if (not re.fullmatch(r'\.[A-Za-z0-9]{1,8}', recipe['ext'])
                or len(recipe['parts']) not in (1, 2)
                or any(not re.fullmatch(r'-map|[01]:[va]:0[?]?', arg) for arg in recipe['maps'])):
            raise MediaError('restart_required')
        inputs = []
        task.missing_by_track = recipe['missing']
        task.saved_summary = recipe['summary']
        task.manifest_duration = recipe['duration']
        for part in recipe['parts']:
            if task._stop:
                raise core.yt().DownloadCancelled()
            path = self.storage.folder / (uuid4().hex + recipe['ext'])
            with copy_part(self.storage.folder.parent.parent, self.previous, part['key'],
                           self.storage, path, hashed=True) as stream:
                digest = _digest(stream.fileno())
                if digest.hex() != part['digest']:
                    raise MediaError('restart_required')
                self.record(path, digest)
            inputs.append(path)
        if recipe['maps']:
            path = self.storage.folder / (uuid4().hex + recipe['ext'])
            self.mux(task, inputs, path, recipe['maps'])
        self.merged = True
        task.filepath = str(path)
        self.publish(task, task.filepath, notify)

    def mux(self, task, inputs, target, maps):
        task.muxing = True
        if task.jobs:
            task.report(task)
        # Pass already opened descriptors to FFmpeg. fd: supports seeking
        # for MP4 headers and cannot choose or overwrite another file.
        with ExitStack() as stack:
            def own(fd):
                stack.callback(os.close, fd)
                return fd
            handles = []
            args = [TOOLS / 'ffmpeg', '-nostdin', '-v', 'error']
            for path in inputs:
                fd = own(self.storage.open(path))
                if _digest(fd) != self.digests[str(path)]:
                    raise MediaError('content_changed')
                args.extend(['-protocol_whitelist', 'fd', '-fd', str(fd), '-i', 'fd:'])
                handles.append(fd)
            self.remember_local(task, inputs, target, maps)
            # Only the inherited handle may write before the muxer exits.
            # No pathname writer can supply the bytes we are about to hash.
            output = own(self.storage.create(target, 0o400))
            container = Path(target).suffix[1:].lower()
            fmt = {'m4a': 'ipod', 'mkv': 'matroska', 'ts': 'mpegts'}.get(container, container)
            args += [*maps, '-c', 'copy', '-strict', 'unofficial', '-f', fmt, '-fd', str(output), 'fd:']
            with ManagedTool(args, pass_fds=(*handles, output), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                task.media_process = proc
                try:
                    _stop_tool(task)
                    if proc.wait():
                        raise MediaError('merge_failed')
                finally:
                    task.media_process = None
            for path, fd in zip(inputs, handles):
                self.storage.check(path, fd)
                if _digest(fd) != self.digests[str(path)]:
                    raise MediaError('content_changed')
            self.storage.check(target, output)
            self.record(target, _digest(output))

    def publish(self, task, original, notify=None):
        path = Path(task.filepath)
        tracks = _tracks(task)
        subtitles = []

        def validate(fd):
            def report(fraction):
                task.post, task.post_eta = fraction, None
                if notify:
                    notify(task)

            task.verifying = True
            task.post, task.post_eta = None, None
            if notify:
                notify(task)
            validate_media(fd, container=path.suffix[1:], tracks=tracks,
                           progress=report if self.extended else None,
                           sha256=self.digests[str(source)].hex(),
                           duration=media_fragments.duration(task) or None,
                           missing_seconds=getattr(task, 'missing_by_track', {}), cancelled=lambda: bool(task._stop))
            if task._stop:
                raise core.yt().DownloadCancelled()
            if task.jobs and task.job.get('subtitles'):
                subtitles.extend(media_subtitles.prepare(task))
                if task._stop:
                    raise core.yt().DownloadCancelled()
            if self.extended:
                task.saving = True
                report(None)

        try:
            source = path
            if not self.merged and getattr(task, 'needs_remux', False):
                source = self.storage.folder / (uuid4().hex + path.suffix)
                self.mux(task, [path], source, ['-map', '0:a:0'] if tracks == ('audio',)
                         else ['-map', '0:v:0', '-map', '0:a:0?'])
            self.remember_local(task, [source], source, [])

            def prepare(target, fd, expected):
                intent = publication(self.storage.dest, target, fd, expected, media_fragments.summary(task))
                if subtitles:
                    intent['subtitlePlan'] = [dict(label, status='failed', code='interrupted') if data else label
                                              for label, data in subtitles]
                # After validation has entered saving, exit drains this
                # critical section. No pause may strand an unused intent.
                task.jobs.intent(task.job, intent)

            name = task.basename + path.suffix if task.basename else path.name
            result = self.storage.publish(source, name, validate, prepare if task.jobs else None)
            task.filepath = task._expected_name = str(result)
            self.storage.confirm()
            self.cleanup()
            if subtitles:
                task.subtitle_files = [media_subtitles.deliver(task, result, index, *track)
                                       for index, track in enumerate(subtitles)]
        except MediaError as exc:
            self.detail = failure_detail(exc)
            self.failure = exc.code
            raise

    def cleanup(self, old=None):
        if not old and not self.cleaned and self.failure != 'unknown_outcome':
            self.cleaned = True
            if not self.storage.cleanup():
                self.failure = 'ownership_changed'


_current = threading.local()


class _Manager(core.DownloadManager):
    def _download(self, task):
        if task.jobs:
            try:
                task.jobs.started(task.job)
            except MediaError:
                task.files.failure = 'library_write'
                self._transition(task, core.FAILED)
                return
        if task.files.resume and task.files.resume.get('local'):
            self._transition(task, core.MERGING)
            self.on_update(task)
            try:
                task.files.reprocess(task, self.on_update)
                self._transition(task, core.DONE)
            except Exception as exc:
                if task._stop:
                    if self._stopped(task):
                        task.files.cleanup()
                else:
                    task.files.failure = exc.code if isinstance(exc, MediaError) else 'restart_required'
                    self._transition(task, core.FAILED)
            return
        super()._download(task)

    def _reparse(self, task, old, logger):
        # Only before the first transfer. Checkpoint and in-transfer retries
        # must still match exact URLs and pass the existing entity checks.
        access = task.network.access
        initial_site = access.site if (task.refresh_source and access) else None
        task.media_settings.mac_selection = old, task.option, initial_site
        return super()._reparse(task, old, logger)

    def _build_opts(self, task, logger):
        options = super()._build_opts(task, logger)
        if task.jobs:
            options['outtmpl'] = {'default': os.path.join(task.out_dir.replace('%', '%%'), 'stream.%(ext)s')}
        options.pop('mac_selection', None)
        options['mac_connections'] = options.pop('vd_connections', 1)
        options['vd_cancel_http'] = options['vd_should_stop']
        # Stream-copy fixes are done by mux() with registered descriptors.
        options.update(media_fragments.options(task), fixup='never', updatetime=False)
        return options

    def _complete_local(self, task, logger):
        task.files.publish(task, task.filepath, self.on_update)

    def _worker(self, task):
        _current.task = task
        task.transfer_started = time.monotonic()
        try:
            super()._worker(task)
        finally:
            del _current.task


def _same_selection(old, new, option, initial_bili=False, *, initial_site=None):
    """Verify the selected tracks and restrict the new extraction before ranking."""
    # A generic page ID can just be its basename. Compare both the source and
    # every selected track, including the exact resource (query included).
    site = initial_site or ('bilibili' if initial_bili else None)
    if not all(old.get(key) for key in ('extractor_key', 'webpage_url', 'id')):
        return False
    if any(old.get(key) != new.get(key) for key in (
            'extractor_key', 'id', 'title', 'uploader_id', 'duration')):
        return False
    if not same_work_webpage(old, new, site):
        return False
    cid = bilibili_cid(old)
    if cid != bilibili_cid(new):
        return False
    if not option.streams or new.get('_type', 'video') != 'video' or new.get('is_live'):
        return False
    def selected(info, fid):
        matches = [fmt for fmt in info.get('formats') or [info] if fmt.get('format_id') == fid]
        return matches[0] if len(matches) == 1 else {}

    extractor = old['extractor_key']

    def same_initial_stream(before, after, fid):
        if before.get('fragments') or before.get('manifest_url'):
            return False
        if site == 'bilibili' and extractor == 'BiliBili':
            return same_bilibili_stream(before, after, cid, fid, pin_common=True)
        if site == 'xiaohongshu' and extractor in ('XiaoHongShuNote', 'XiaoHongShu'):
            return same_xiaohongshu_stream(before, after, pin_common=True)
        if site == 'douyin' and extractor in ('DouyinShare', 'Douyin'):
            return same_douyin_stream(before, after, pin_common=True)
        if site == 'x' and extractor == 'Twitter':
            return same_x_stream(before, after, pin_common=True)
        return False

    for fid, _ in option.streams:
        before, after = selected(old, fid), selected(new, fid)
        if not fid or not before.get('url') or any(before.get(key) != after.get(key) for key in (
                'protocol', 'manifest_url', 'fragments', 'ext', 'filesize',
                'vcodec', 'acodec', 'width', 'height', 'fps', 'tbr', 'abr', 'language', 'audio_channels')):
            return False
        if extractor == 'BiliBili' and any(
                before.get(key) != after.get(key) for key in ('dynamic_range', 'quality')):
            return False
        # Even an unchanged secondary track can have an unverified backup
        # that upstream would otherwise benchmark and promote to primary.
        changed = any(before.get(key) != after.get(key) for key in ('url', 'url_candidates'))
        if site and not changed:
            # If backups cannot be verified, use only the identical primary.
            if after.get('url_candidates') and not same_initial_stream(before, after, fid):
                after.pop('url_candidates', None)
        elif changed and not same_initial_stream(before, after, fid):
            return False
    return True


def _install_hooks():
    from yt_dlp.postprocessor import ffmpeg
    from yt_dlp.downloader.common import FileDownloader
    base_options = core.base_options
    extract = core.extract

    def options(settings, logger):
        opts = base_options(settings, logger)
        if hasattr(settings, 'mac_network'):
            opts['mac_network'] = settings.mac_network
            opts['mac_selection'] = settings.mac_selection
        return opts

    def checked_extract(opts, *args, **kwargs):
        # Check before upstream restores the original identity for filenames.
        selection = opts.pop('mac_selection', None)
        info = extract(opts, *args, **kwargs)
        if selection is not None:
            old, option, initial_site = selection
            if not _same_selection(old, info, option, initial_site=initial_site):
                network = opts['mac_network']
                network.failure = 'selection_changed' if network.access else 'invalid_selection'
                raise MediaError(network.failure)
        return info

    core.base_options = options
    core.extract = checked_extract
    media_transfer.install(_current)
    media_fragments.install()

    def guarded_merge(self, info):
        task = _current.task
        maps = []
        for i, fmt in enumerate(info['requested_formats']):
            for kind in ('v', 'a'):
                if fmt.get(kind + 'codec') != 'none':
                    maps += ['-map', f'{i}:{kind}:0']
        try:
            task.files.mux(task, info['__files_to_merge'], info['filepath'], maps)
            task.files.merged = True
        except MediaError as exc:
            task.files.failure = exc.code
            raise
        return [], info

    ffmpeg.FFmpegMergerPP.run = guarded_merge
    original_open = FileDownloader.sanitize_open

    def tracked_open(self, filename, open_mode):
        task = getattr(_current, 'task', None)
        if task and filename.endswith('.part') and open_mode in ('ab', 'wb'):
            task.needs_remux = True
            return task.files.open_part(filename, open_mode), filename
        return original_open(self, filename, open_mode)

    def tracked_rename(self, source, target):
        _current.task.files.move_part(source, target)

    FileDownloader.try_rename = tracked_rename
    FileDownloader.sanitize_open = tracked_open


def _stop_tool(task):
    process = getattr(task, 'media_process', None)
    if process and task._stop:
        process.kill()


def _metrics(task):
    if getattr(task, 'saving', False):
        stage = 'saving'
    elif getattr(task, 'verifying', False):
        stage = 'verifying'
    elif task.status == core.QUEUED:
        stage = 'queued'
    elif task.status == core.MERGING or getattr(task, 'muxing', False):
        stage = 'merging'
    elif task.progress >= 1:
        stage = 'processing'
    else:
        stage = 'downloading'
    # The native direct/fragment handlers report byte counts but may have
    # no instantaneous speed. Use elapsed transfer time, excluding the queue.
    speed = eta = None
    total = task.total if 0 < task.total < 2**63 else None
    if stage == 'downloading' and task.downloaded and hasattr(task, 'transfer_started'):
        elapsed = time.monotonic() - task.transfer_started
        if elapsed > 0:
            speed = task.speed or task.downloaded / elapsed
            if total and total > task.downloaded and speed > 0:
                eta = (total - task.downloaded) / speed
    return dict(stage=stage, downloaded=task.downloaded, total=total, speed=speed, eta=eta)


class Downloads:
    def __init__(self, settings, *, monotonic=time.monotonic, wait=None):
        self.extended = False
        self.installed = False
        self.active = {}
        self.finishing = {}
        self.lock = threading.RLock()
        self._monotonic = monotonic
        self._wait = wait
        # Upstream captures the current settings before it launches an expired
        # URL re-extraction on another thread. Keep the snapshot in that copy.
        def current_settings():
            task = getattr(_current, 'task', None)
            return task.media_settings if task else settings

        self.manager = _Manager(current_settings, self._updated, lambda *args: None)

    def start(self, video, option, directory, task_id, update, expected=None, name=None, *, jobs=None, params=None,
              resume=None, network=None, prior=None):
        folder = Path(directory)
        try:
            usable = folder.is_absolute() and folder.is_dir() and os.access(folder, os.W_OK | os.X_OK)
        except (OSError, ValueError):
            usable = False
        if not usable:
            raise MediaError('unsafe_destination')
        # Upstream can rewrite stream URLs on retry. A second download of the
        # same selection must never share mutable stream metadata with the first.
        task = core.DownloadTask(copy.deepcopy(video), option, str(folder))
        task.media_settings = copy.copy(self.manager.get_settings())
        access = getattr(video, 'access', None)
        if access:
            access.check()
            # Recheck permissions and exact selection before consuming a URL
            # from a card. Resumes already re-extracted the page for this job.
            task.refresh_source = resume is None
        if network is not None and network.access is not access:
            raise MediaError('access_expired')
        task.network = task.media_settings.mac_network = network or Network(access=access)
        # Strict by default, even if upstream adds another extraction path.
        task.media_settings.mac_selection = video.info, option, None
        with self.lock:
            if len(self.active) >= 32:
                raise MediaError('busy')
            # A resume worker and the command loop can both submit the first
            # task. Finish wrapping upstream functions once before either runs.
            if not self.installed:
                _install_hooks()
                self.installed = True
            task.jobs = jobs
            task.report = self._updated
            task.files = _OwnedFiles(str(folder), jobs.library.root if jobs else None)
            task.files.extended = self.extended
            if prior:
                task.files.previous, task.files.resume = prior
            task.basename = name
            # The folder may have changed since the window captured the selection.
            if expected is not None:
                store = task.files.storage
                actual = os.fstat(store.dest)
                if (str(actual.st_dev), str(actual.st_ino)) != expected:
                    store.cleanup()
                    store.close()
                    raise MediaError('unsafe_destination')
            task.out_dir = str(task.files.storage.folder)
            receipt = dict(taskId=task_id)
            if jobs:
                try:
                    task.job = resume or jobs.accept(video, option, params, name, task_id)
                    from macos.engine.media_library import identity
                    if identity(task.files.storage.dest) != task.job['owner']:
                        raise MediaError('unsafe_destination')
                    receipt.update(jobId=task.job['jobId'], version=task.job['version'])
                except BaseException:
                    task.files.storage.cleanup()
                    task.files.storage.close()
                    raise
            self.active[task] = task_id, update
        self.manager.add(task)
        return receipt

    def _updated(self, task):
        with self.lock:
            if task not in self.active:
                return
            task_id, update = self.active[task]
            event = dict(taskId=task_id, status='progress', progress=task.progress,
                         post=task.post, post_eta=task.post_eta, **_metrics(task))
            # _settled is signalled only after the worker releases its slot
            # and completes file operations. 100% can still mean postprocessing.
            storage = task.files.storage
            if task._settled.is_set() and (storage.attempted or task.status in (
                    core.DONE, core.FAILED, core.CANCELED, core.EXISTS) or (task.jobs and task.status == core.PAUSED)):
                self.manager.remove(task)
                del self.active[task]
                done = self.finishing[task] = threading.Event()
            else:
                if task.jobs:
                    event.update(jobId=task.job['jobId'], version=task.job['version'])
                update(event)
                return

        try:
            self._finish(task, storage, event, update)
        finally:
            if not getattr(storage, 'deferred', False):
                storage.close()
            with self.lock:
                self.finishing.pop(task)
                done.set()

    def _finish(self, task, storage, event, update):
        if storage.attempted:
            try:
                receipt = storage.receipt()
            except MediaError:
                task.files.failure = 'unknown_outcome'
        if hasattr(task, 'subtitle_files'):
            event['subtitleResults'] = [media_subtitles.receipt(*entry) for entry in task.subtitle_files]
        if task.files.failure == 'unknown_outcome':
            event.update(status='failed', code='unknown_outcome')
        elif storage.attempted:
            # A failed upstream output scan or late cancellation cannot
            # undo an exclusive publication verified against its receipt.
            event.update(receipt, **media_fragments.summary(task))
            if task.files.failure:
                event.update(code=task.files.failure)
        elif task.jobs and task.status == core.PAUSED:
            event.update(status='paused')
        elif task.status == core.CANCELED:
            event.update(status="cancelled")
            task.files.cleanup()
            if task.files.failure == 'ownership_changed':
                event.update(code='ownership_changed')
        else:
            event.update(status='failed', code=task.files.failure or task.network.failure or 'download_failed')
        if task.jobs and event['status'] in ('paused', 'failed') and not storage.attempted:
            from macos.engine.media_workspace import discard_unchanged_retry, snapshot
            try:
                manifest = snapshot(storage)
                # A Range denial can arrive after copying the old partial. Never
                # accumulate a full extra copy per retry, or remove new progress.
                denied = (event['status'] == 'failed' and task.job.get('priorCheckpoint')
                          and event['code'] in ('access_expired', 'access_denied'))
                if not denied or not discard_unchanged_retry(
                        task.jobs.library.root, task.files.previous, manifest, task.files.copied_part):
                    task.job['workspace'] = manifest
                checkpoint = task.files.local or task.files.checkpoint
                if checkpoint and event['status'] == 'paused':
                    task.job['checkpoint'] = checkpoint
            except (MediaError, OSError) as exc:
                if event['status'] == 'paused' and getattr(exc, 'code', None) == 'workspace_write':
                    # Keep the original open handles. A shutdown retry may
                    # sync them, but must never adopt files from a fresh scan.
                    storage.deferred = True
                    task.jobs.defer_sync(task.job, storage, task.files.local or task.files.checkpoint, event)
                    update(dict(event, status='failed', code='library_write', jobId=task.job['jobId'],
                                version=task.job['version'] + 1))
                    return
                event.update(status='failed', code='inspect_required')
        if task.files.extended and event['status'] == 'failed':
            detail = failure_detail(MediaError(event['code'])) or task.files.detail
            if detail:
                event['detail'] = detail
        if task.jobs:
            event.update(jobId=task.job['jobId'], version=task.job['version'])
            try:
                task.jobs.settle(task.job, event)
            except MediaError:
                event.update(status='failed', code='unknown_outcome', version=task.job['version'] + 1)
        update(event)

    def control(self, ref, action):
        with self.lock:
            for task, (key, _) in self.active.items():
                if not task.jobs or key != ref['taskId']:
                    continue
                if task._stop or getattr(task, 'saving', False):
                    raise MediaError('invalid_task')
                if action == 'pause':
                    if (task.status not in (core.QUEUED, core.RUNNING)
                            or getattr(task, 'verifying', False) or getattr(task, 'muxing', False)):
                        raise MediaError('invalid_task')
                    self.manager.pause(task)
                else:
                    self.manager.cancel(task)
                    _stop_tool(task)
                return
        raise MediaError('invalid_task')

    def cancel(self, task_id):
        with self.lock:
            for task, (key, _) in self.active.items():
                if key == task_id and task.status in (core.QUEUED, core.RUNNING, core.MERGING):
                    self.manager.cancel(task)
                    _stop_tool(task)
                    return
        raise MediaError("invalid_task")

    def close(self, *, monotonic=None, wait=None):
        clock = monotonic or self._monotonic
        await_event = wait or self._wait or (lambda event, timeout: event.wait(timeout))
        self.manager.pause_for_exit()
        with self.lock:
            pending = list(self.active)
        for task in pending:
            _stop_tool(task)
        deadline = clock() + 3
        for task in pending:
            if not await_event(task._settled, max(0, deadline - clock())):
                raise TimeoutError("Media worker did not stop")
            # The manager signals settlement just before its last callback.
            # Complete the notification here if that callback has not run yet.
            with self.lock:
                if task in self.active:
                    if not task.jobs and task.status == core.PAUSED and not task.files.storage.attempted:
                        key, update = self.active.pop(task)
                        update(dict(taskId=key, status='failed', code='interrupted'))
                    else:
                        self._updated(task)
        with self.lock:
            finalizers = list(self.finishing.values())
        for done in finalizers:
            if not await_event(done, max(0, deadline - clock())):
                raise TimeoutError('Media checkpoint not saved')
