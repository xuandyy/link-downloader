"""Durable job operations. Only the active attempt can advance a row."""
import json
import re
import time
import threading
from uuid import uuid4

from macos.engine.media_core import MediaError
from macos.engine.media_library import destination
from macos.engine.media_selection import fingerprint, selection, visible


def public(job):
    return {key: value for key, value in job.items() if key in {
        'jobId', 'taskId', 'version', 'status', 'title', 'label', 'basename', 'directory',
        'directoryDevice', 'directoryInode', 'code', 'detail', 'path', 'identity', 'sha256',
        'missingFragments', 'missingSeconds', 'deliveredAt', 'size'}}


def save(db, job):
    changed = db.execute('UPDATE jobs SET status=?,version=?,data=? WHERE id=? AND version=?',
                         (job['status'], job['version'], json.dumps(job), job['jobId'], job['version'] - 1))
    if changed.rowcount != 1:
        raise MediaError('stale_version')


def fetch(db, params, *, attempt=False):
    if not isinstance(params.get('jobId'), str) or type(params.get('version')) is not int:
        raise MediaError('invalid_request')
    row = db.execute('SELECT data FROM jobs WHERE id=? AND version=?',
                     (params['jobId'], params['version'])).fetchone()
    if row and row[0]:
        job = json.loads(row[0])
        if not attempt or params.get('taskId') == job['taskId']:
            return job
    raise MediaError('stale_version')


class Jobs:
    def __init__(self, library):
        self.library = library
        self.checks = {}
        self.lock = threading.Lock()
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
        if type(option.size) is int and 0 < option.size < 2**63:
            job['size'] = option.size
        with self.library.transaction() as db:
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
        with self.library.transaction() as db:
            job = fetch(db, ref, attempt=True)
            if 'workspace' in ref:
                job['workspace'] = ref['workspace']
            if job.get('intent') and event['status'] != 'delivered':
                event.update(status='failed', code='unknown_outcome', detail='unknown')
            job.update(status=event['status'], version=ref['version'] + 1)
            for key in ('code', 'detail', 'path', 'identity', 'sha256', 'missingFragments', 'missingSeconds'):
                if key in event:
                    job[key] = event[key]
            if event.get('code') == 'unknown_outcome':
                job['status'] = 'unknown'
            if job['status'] == 'delivered':
                if job.get('code') == 'unknown_outcome':
                    job.pop('code')
                    job.pop('detail', None)
                job['deliveredAt'] = time.time()
                job = public(job)
                db.execute('INSERT INTO history(id) VALUES (?)', (job['jobId'],))
            save(db, job)
        event.update(jobId=job['jobId'], version=job['version'])

    def intent(self, ref, intent):
        with self.library.transaction() as db:
            job = fetch(db, ref, attempt=True)
            if job['status'] != 'active' or intent['directory'] != job['owner']:
                raise MediaError('unsafe_destination')
            job.update(intent=intent)
            db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps(job), job['jobId']))

    def reconcile(self, params, update):
        from macos.engine.media_storage import reconcile
        with self.library.transaction() as db:
            job = fetch(db, params)
            if job['status'] != 'unknown' or not job.get('intent'):
                raise MediaError('invalid_task')
            job.update(version=job['version'] + 1, taskId=uuid4().hex, status='active')
            save(db, job)
        stop = threading.Event()
        ref = dict(taskId=job['taskId'], jobId=job['jobId'], version=job['version'])

        def inspect():
            try:
                try:
                    event = dict(reconcile(job, stop), taskId=job['taskId'])
                except Exception:
                    event = dict(status='failed', code='unknown_outcome', taskId=job['taskId'])
                try:
                    self.finish(job, event)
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

    def stop_checks(self):
        with self.lock:
            active = list(self.checks.values())
        for _, _, stop in active:
            stop.set()
        for _, thread, _ in active:
            thread.join()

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
            if 'workspace' in job and not discard(self.library.root, job['workspace']):
                job['code'] = 'ownership_changed'
            else:
                with self.library.transaction() as db:
                    db.execute("UPDATE jobs SET data=NULL WHERE id=? AND status='cancelled'", (job['jobId'],))
            return dict(accepted=True, job=public(job))
        with self.lock:
            check = self.checks.get(job['taskId'])
            if check and method == 'cancel':
                check[2].set()
                return dict(accepted=True)
        downloads.control(job, method)
        return dict(accepted=True)
