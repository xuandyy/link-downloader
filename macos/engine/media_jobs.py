"""Durable job operations. Only the active attempt can advance a row."""
import json
import re
import time
import threading
from uuid import uuid4

from macos.engine.media_core import RETRY_WITH_CHECKPOINT, MediaError
from macos.engine.media_library import destination
from macos.engine.media_selection import fingerprint, selection, visible


def public(job):
    return {key: value for key, value in job.items() if key in {
        'jobId', 'taskId', 'version', 'status', 'title', 'label', 'basename', 'directory', 'accessSite',
        'directoryDevice', 'directoryInode', 'code', 'detail', 'path', 'identity', 'sha256',
        'missingFragments', 'missingSeconds', 'deliveredAt', 'size', 'subtitles', 'subtitleResults'}}


def save(db, job):
    changed = db.execute('UPDATE jobs SET status=?,version=?,data=? WHERE id=? AND version=?',
                         (job['status'], job['version'], json.dumps(job), job['jobId'], job['version'] - 1))
    if changed.rowcount != 1:
        raise MediaError('stale_version')


def fetch(db, params, *, attempt=False):
    if (not isinstance(params.get('jobId'), str) or type(params.get('version')) is not int
            or not 0 < params['version'] < 2**63 - 1):
        raise MediaError('invalid_request')
    row = db.execute('SELECT data FROM jobs WHERE id=? AND version=?',
                     (params['jobId'], params['version'])).fetchone()
    if row and row[0]:
        job = json.loads(row[0])
        if not attempt or params.get('taskId') == job['taskId']:
            return job
    raise MediaError('stale_version')


def restore_checkpoint(job):
    # A new grant can fail during extraction, before a single byte is copied.
    # Keep the last verified input until a new checkpoint supersedes it.
    saved = job.pop('priorCheckpoint', None)
    if saved and job.get('unused'):
        previous = job['unused'].pop()
        if 'workspace' in job:
            job['unused'].append(job['workspace'])
        job.update(workspace=previous, checkpoint=saved)


class Stop(threading.Event):
    # The protocol loop is the sole setter. A timeout or another operation
    # must not reinterpret an existing stop after the worker returns.
    reason = None

    def request(self, reason):
        if not self.is_set():
            self.reason = reason
            self.set()


class Jobs:
    def __init__(self, library, *, monotonic=time.monotonic, join=None):
        self.library = library
        self._monotonic = monotonic
        self._join = join
        self.checks = {}
        self.lock = threading.RLock()
        self.pending = {}
        self.deferred = {}
        with library.transaction() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE, operation TEXT UNIQUE,
                status TEXT, version INTEGER, data TEXT)''')
            db.execute('''CREATE TABLE IF NOT EXISTS history (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE)''')
            for raw, in db.execute("SELECT data FROM jobs WHERE status='active'").fetchall():
                job = json.loads(raw)
                if job.get('intent'):
                    job.update(status='unknown', code='unknown_outcome')
                elif job.get('started'):
                    job.update(status='failed', code='inspect_required')
                else:
                    job.update(status='paused')
                if not job.get('intent'):
                    restore_checkpoint(job)
                job['version'] += 1
                save(db, job)

    def accept(self, video, option, params, name, task_id):
        op = params.get('operationId')
        if not isinstance(op, str) or not re.fullmatch('[a-fA-F0-9-]{32,36}', op):
            raise MediaError('invalid_request')
        owner = destination(params, self.library.root)
        job = dict(jobId=uuid4().hex, taskId=task_id, status='active', version=1,
                   title=visible(video.title, '媒体'), label=visible(option.label, option.kind),
                   basename=name, directory=params['directory'], directoryDevice=params['directoryDevice'],
                   directoryInode=params['directoryInode'], owner=owner, **selection(video, option, self.library.samples))
        access = getattr(video, 'access', None)
        if access is not None:
            access.guard(job['title'], job['label'], name, job['page'])
            job.update(accessSite=access.site, accessIdentity=access.identity)
        if params.get('subtitles') and option.kind == 'video':
            job['subtitles'] = True
        if type(option.size) is int and 0 < option.size < 2**63:
            job['size'] = option.size
        with self.library.transaction() as db:
            if db.execute("SELECT count(*) FROM jobs WHERE status='active'").fetchone()[0] >= 32:
                raise MediaError('busy')
            prefs = json.loads(db.execute('SELECT value FROM preferences').fetchone()[0])
            if prefs.get('directory') == job['directory'] and prefs.get('owner') != owner:
                raise MediaError('unsafe_destination')
            row = db.execute('INSERT OR IGNORE INTO jobs(id,operation,status,version,data) VALUES (?,?,?,?,?)',
                             (job['jobId'], fingerprint(op), 'active', 1, json.dumps(job)))
            if not row.rowcount:
                raise MediaError('stale_version')
        return job

    def page(self, params, history=False):
        cursor = params.get('cursor')
        if cursor is not None and (not isinstance(cursor, str) or not re.fullmatch('[0-9]{1,18}', cursor)):
            raise MediaError('invalid_request')
        before = int(cursor) if cursor else 2**63 - 1
        query = ("SELECT h.seq,j.data FROM history h JOIN jobs j ON j.id=h.id WHERE h.seq<? ORDER BY h.seq DESC"
                 if history else "SELECT seq,data FROM jobs WHERE seq<? AND status IN "
                 "('active','paused','unknown','failed') ORDER BY seq DESC")
        items = []
        with self.library.transaction() as db:
            for seq, raw in db.execute(query + ' LIMIT 21', (before,)):
                if len(items) == 20:
                    return dict(items=items, next=str(last))
                items.append(public(json.loads(raw)))
                last = seq
        return dict(items=items)

    def started(self, ref):
        with self.library.transaction() as db:
            job = fetch(db, ref, attempt=True)
            job['started'] = True
            db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(job), job['jobId']))

    def finish(self, ref, event):
        from macos.engine.media_workspace import discard
        unused = ref.get('unused', [])
        # Even an empty *new* workspace can be checkpointed after HEAD/Range
        # rejection. It never supersedes earlier bytes without a new proof.
        supersedes = event['status'] == 'paused' and bool(ref.get('checkpoint'))
        preserve = event['status'] not in ('delivered', 'cancelled') and not supersedes
        with self.library.transaction() as db:
            job = fetch(db, ref, attempt=True)
            job['unused'] = list(unused) if preserve else []
            if 'workspace' in ref:
                job['workspace'] = ref['workspace']
                if 'checkpoint' in ref:
                    job['checkpoint'] = ref['checkpoint']
            if (preserve and not job.get('intent') and
                    (event['status'] == 'paused' or event.get('code') in (*RETRY_WITH_CHECKPOINT, 'selection_changed'))):
                restore_checkpoint(job)
            else:
                job.pop('priorCheckpoint', None)
            if job.get('intent') and event['status'] != 'delivered':
                event.update(status='failed', code='unknown_outcome', detail='unknown')
            job.update(status=event['status'], version=ref['version'] + 1)
            for key in ('code', 'detail', 'path', 'identity', 'sha256',
                        'missingFragments', 'missingSeconds', 'subtitleResults'):
                if key in event:
                    job[key] = event[key]
            if event.get('code') == 'unknown_outcome':
                job['status'] = 'unknown'
            if job.get('subtitles'):
                event['subtitles'] = True
            if job['status'] == 'delivered':
                if job.get('code') == 'unknown_outcome':
                    job.pop('code')
                    job.pop('detail', None)
                job.pop('accessSite', None)
                job['deliveredAt'] = time.time()
                job = public(job)
                db.execute('INSERT INTO history(id) VALUES (?)', (job['jobId'],))
            save(db, job)
            if job['status'] == 'cancelled':
                db.execute('UPDATE jobs SET data=NULL WHERE id=?', (job['jobId'],))
        # The last usable checkpoint must survive failure to commit its replacement.
        if not preserve:
            for manifest in unused:
                if not discard(self.library.root, manifest):
                    event.setdefault('code', 'ownership_changed')
        event.update(jobId=job['jobId'], version=job['version'])

    def intent(self, ref, intent, *, subtitle_index=None):
        with self.library.transaction() as db:
            job = fetch(db, ref, attempt=True)
            if job['status'] != 'active' or intent['directory'] != job['owner']:
                raise MediaError('unsafe_destination')
            if subtitle_index is None:
                job.update(intent=intent)
            else:
                # Preserve the video proof. Each sidecar has its own exclusive
                # rename and may need inspection after an interrupted save.
                job['intent']['subtitlePlan'][subtitle_index].update(
                    status='unknown', code='unknown_outcome', intent=intent)
            db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(job), job['jobId']))

    def reconcile(self, params, update):
        from macos.engine.media_storage import reconcile
        with self.library.transaction() as db:
            job = fetch(db, params)
            if db.execute("SELECT count(*) FROM jobs WHERE status='active'").fetchone()[0] >= 32:
                raise MediaError('busy')
            if job['status'] != 'unknown' or not job.get('intent'):
                raise MediaError('invalid_task')
            job.update(version=job['version'] + 1, taskId=uuid4().hex, status='active')
            save(db, job)
        stop = Stop()
        ref = dict(taskId=job['taskId'], jobId=job['jobId'], version=job['version'])

        def inspect():
            try:
                try:
                    event = dict(reconcile(job, stop), taskId=job['taskId'])
                except Exception:
                    event = dict(status='failed', code='unknown_outcome', taskId=job['taskId'])
                try:
                    self.settle(job, event)
                except MediaError:
                    event = dict(ref, status='failed', code='unknown_outcome', version=job['version'] + 1)
                update(event)
            finally:
                with self.lock:
                    self.checks.pop(job['taskId'], None)

        thread = threading.Thread(target=inspect, daemon=True)
        with self.lock:
            self.checks[job['taskId']] = (ref, thread, stop)
        thread.start()
        return ref

    def stop_checks(self, *, monotonic=None, join=None):
        clock = monotonic or self._monotonic
        await_thread = join or self._join or (lambda thread, timeout: thread.join(timeout))
        with self.lock:
            active = list(self.checks.values())
        for _, _, stop in active:
            stop.request('paused')
        deadline = clock() + 3
        for _, thread, _ in active:
            await_thread(thread, max(0, deadline - clock()))
            if thread.is_alive():
                raise TimeoutError('Inspection has not stopped')

    def control(self, downloads, params, method):
        with self.library.transaction() as db:
            job = fetch(db, params)
            if job['status'] == 'active' and params.get('taskId') != job['taskId']:
                raise MediaError('stale_version')
            if job['status'] in ('paused', 'failed') and method == 'cancel':
                job.update(status='cancelled', version=job['version'] + 1)
                save(db, job)
            elif job['status'] != 'active':
                raise MediaError('invalid_task')
        if job['status'] == 'cancelled':
            from macos.engine.media_workspace import discard
            materials = job.get('unused', []) + ([job['workspace']] if 'workspace' in job else [])
            if not all([discard(self.library.root, m) for m in materials]):
                job['code'] = 'ownership_changed'
            else:
                with self.library.transaction() as db:
                    db.execute("UPDATE jobs SET data=NULL WHERE id=? AND status='cancelled'", (job['jobId'],))
            return dict(accepted=True, job=public(job))
        with self.lock:
            check = self.checks.get(job['taskId'])
            if check and method == 'cancel':
                check[2].request('cancelled')
                return dict(accepted=True)
        downloads.control(job, method)
        return dict(accepted=True)

    def resume(self, core, params, method, update):
        from macos.engine.media_engine import resolve
        from macos.engine.media_selection import source, source_key

        with self.library.transaction() as db:
            job = fetch(db, params)
            expected = 'paused' if method == 'continue' else 'failed'
            if job['status'] != expected or job.get('intent'):
                raise MediaError('invalid_task')
            if db.execute("SELECT count(*) FROM jobs WHERE status='active'").fetchone()[0] >= 32:
                raise MediaError('busy')
            if type(params.get('fromStart', False)) is not bool:
                raise MediaError('invalid_request')
            if 'directory' in params:
                job['owner'] = destination(params, self.library.root)
                for key in ('directory', 'directoryInode', 'directoryDevice'):
                    job[key] = params[key]
            elif destination(job, self.library.root) != job['owner']:
                raise MediaError('unsafe_destination')
            # Resolve and pin the specific live grant before accepting this attempt.
            # The worker must never look up a newer login after this transaction.
            access = None
            if 'accessSite' in job or 'accessIdentity' in job:
                revision = params.get('accessRevision')
                if not isinstance(revision, str):
                    raise MediaError('access_expired')
                if not isinstance(job.get('accessSite'), str) or not isinstance(job.get('accessIdentity'), str):
                    raise MediaError('access_denied')
                access = core.access.for_identity(job['accessSite'], job['accessIdentity'])
                if access.revision.lower() != revision.lower():
                    raise MediaError('access_denied')
            elif 'accessRevision' in params:
                raise MediaError('access_denied')
            page = resolve(params['url']) if 'url' in params else job.get('page')
            if not page:
                raise MediaError('source_required')
            if source_key(source(page, self.library.samples) or page, access) != job['sourceKey']:
                raise MediaError('selection_changed')
            fresh = params.get('fromStart', False)
            if job.get('needsConsent') or job.get('started'):
                if not fresh and not job.get('checkpoint'):
                    raise MediaError('restart_required')
            previous = job.pop('workspace', None)
            if previous:
                job.setdefault('unused', []).append(previous)
            checkpoint = job.pop('checkpoint', None) if not fresh else None
            job.pop('checkpoint', None)
            if previous and checkpoint:
                job['priorCheckpoint'] = checkpoint
            job.pop('detail', None)
            job.pop('code', None)
            job.update(status='active', taskId=uuid4().hex, version=job['version'] + 1,
                       started=False, needsConsent=bool(previous or job.get('needsConsent')))
            save(db, job)
        ref = dict(taskId=job['taskId'], jobId=job['jobId'], version=job['version'])
        stop = Stop()

        def launch():
            try:
                try:
                    from macos.engine.media_requests import Network
                    network = Network(access=access)
                    if checkpoint and not checkpoint.get('local'):
                        network.probe_hash = checkpoint['requestHash']
                    choices = []
                    for _, video, formats in core.parse(page, network):
                        if stop.is_set():
                            break
                        for option in formats.values():
                            if selection(video, option, self.library.samples)['selection'] == job['selection']:
                                choices.append((video, option))
                    network.probe_hash = None
                    if len(choices) != 1:
                        raise MediaError('selection_changed')
                    video, option = choices[0]
                    # Transfer ownership of this attempt exactly once. A stop
                    # racing re-extraction cannot launch a second worker.
                    with self.lock:
                        if stop.is_set():
                            raise MediaError('interrupted')
                        core.downloads.start(video, option, job['directory'], job['taskId'], update,
                                             (job['directoryDevice'], job['directoryInode']), job['basename'],
                                             jobs=self, resume=job, network=network,
                                             prior=(previous, checkpoint) if checkpoint else None)
                        self.checks.pop(job['taskId'], None)
                    return
                except MediaError as exc:
                    code = ('restart_required' if checkpoint and exc.code == 'parse_failed' else exc.code)
                except Exception:
                    code = 'parse_failed'
                event = dict(taskId=job['taskId'], status='failed', code=code)
                if stop.is_set():
                    event = dict(taskId=job['taskId'], status=stop.reason)
                try:
                    self.settle(job, event)
                except MediaError:
                    event = dict(ref, status='failed', code='unknown_outcome', version=job['version'] + 1)
                update(event)
            finally:
                with self.lock:
                    self.checks.pop(job['taskId'], None)

        thread = threading.Thread(target=launch, daemon=True)
        with self.lock:
            self.checks[job['taskId']] = (ref, thread, stop)
        thread.start()
        return ref

    def remove_history(self, params, *, clear):
        with self.library.transaction() as db:
            if clear:
                db.execute("UPDATE jobs SET data=NULL WHERE status='delivered'")
                db.execute('DELETE FROM history')
            else:
                key = params.get('jobId')
                if not isinstance(key, str):
                    raise MediaError('invalid_request')
                if not db.execute('DELETE FROM history WHERE id=?', (key,)).rowcount:
                    raise MediaError('stale_version')
                db.execute("UPDATE jobs SET data=NULL WHERE status='delivered' AND id=?", (key,))
        return True

    def settle(self, job, event):
        try:
            self.finish(job, event)
        except MediaError:
            with self.lock:
                self.pending[job['jobId']] = (job, event.copy(), False)
            raise

    def defer_sync(self, job, storage, checkpoint, event):
        with self.lock:
            self.deferred[job['jobId']] = (job, storage, checkpoint, event.copy(), False)

    def unsaved(self):
        with self.lock:
            keys = set(self.pending) | set(self.deferred)
            keys.update(ref['jobId'] for ref, _, _ in self.checks.values())
        try:
            with self.library.transaction() as db:
                keys.update(key for key, in db.execute("SELECT id FROM jobs WHERE status='active'"))
        except MediaError:
            pass
        return sorted(keys)

    def confirm_saved(self):
        # Repeating shutdown retries only the database transaction. Never
        # repeat a rename. Reopen a published object before recording it.
        from macos.engine.media_storage import reconcile
        from macos.engine.media_workspace import snapshot
        for key, (ref, storage, checkpoint, event, reported) in list(self.deferred.items()):
            if not reported:
                self.deferred[key] = (ref, storage, checkpoint, event, True)
                continue
            ref['workspace'] = snapshot(storage)
            if checkpoint:
                ref['checkpoint'] = checkpoint
            self.finish(ref, event)
            storage.close()
            self.deferred.pop(key)
        for key, (ref, event, reported) in list(self.pending.items()):
            if not reported:
                self.pending[key] = (ref, event, True)
                continue
            if event['status'] == 'delivered':
                with self.library.transaction() as db:
                    job = fetch(db, ref, attempt=True)
                try:
                    verified = reconcile(job, threading.Event())
                    if verified['status'] != 'delivered':
                        event = dict(taskId=ref['taskId'])
                    event.update(verified)
                except (OSError, MediaError, KeyError):
                    event = dict(taskId=ref['taskId'], status='failed', code='unknown_outcome')
            self.finish(ref, event)
            self.pending.pop(key)
        if self.pending or self.deferred:
            raise MediaError('library_write')
        with self.library.transaction() as db:
            if db.execute("SELECT 1 FROM jobs WHERE status='active' LIMIT 1").fetchone():
                raise MediaError('library_write')
