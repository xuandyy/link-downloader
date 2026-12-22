"""Protocol checks use separate interpreter lifetimes and a private test home."""
from pathlib import Path
import json
import os
import select
import sqlite3
from contextlib import closing
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.library = self.home / 'Library'
        self.dest = self.home / '收件'
        self.dest.mkdir()
        self.runtime = ROOT

    def engine(self, library=True, injection=None, *, channel=None):
        args = [self.runtime / '.venv-macos/bin/python', '-I', '-B',
                self.runtime / 'macos/engine/media_engine.py']
        if injection:
            script = self.home / 'injected.py'
            script.write_text(f"""import os, sys
sys.path.insert(0, {str(self.runtime)!r})
from macos.engine import media_engine
{injection}
media_engine.main()
""")
            args[-1] = script
        if library:
            args.extend(['--library', self.library, '--allow-loopback-samples'])
        if channel is not None:
            args.append('--private-channel')
        p = self.enterContext(subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=channel,
            env=dict(HOME=str(self.home), TMPDIR=str(self.home), PATH='', VD_MEDIA_LOOPBACK_ONLY='1'),
            bufsize=0))
        self.addCleanup(p.kill)
        p.events = []
        p.buffer = bytearray()
        hello = self.call(p, 'hello', major=1)['result']
        self.assertFalse(hello['credentials'])
        self.assertEqual('jobsV1' in hello['capabilities'], library)
        return p

    def read(self, p, *, deadline=None):
        while b'\n' not in p.buffer:
            timeout = 20 if deadline is None else deadline - time.monotonic()
            self.assertGreater(timeout, 0, 'download progress deadline exceeded')
            self.assertTrue(select.select([p.stdout], [], [], timeout)[0], 'protocol timeout')
            data = os.read(p.stdout.fileno(), 65536)
            self.assertTrue(data, 'unexpected EOF')
            p.buffer.extend(data)
        line, _, p.buffer = p.buffer.partition(b'\n')
        return json.loads(line)

    def call(self, p, method, **params):
        p.stdin.write(json.dumps(dict(id=1, method=method, params=params)).encode() + b'\n')
        while (reply := self.read(p)).get('event'):
            p.events.append(reply)
        return reply

    def stop(self, p):
        self.assertTrue(self.call(p, 'shutdown')['result'])
        self.assertEqual(p.wait(timeout=10), 0)

    def directory(self):
        st = self.dest.stat()
        return dict(directory=str(self.dest), directoryDevice=str(st.st_dev), directoryInode=str(st.st_ino))

    def test_preferences_across_sessions(self):
        legacy = self.engine(False)
        self.assertIn('error', self.call(legacy, 'openLibrary'))
        self.stop(legacy)
        p = self.engine()
        self.assertFalse(self.library.exists())
        self.assertIn('error', self.call(p, 'settings'))
        self.assertEqual(self.call(p, 'openLibrary')['result'], dict(version=1, naming='quality'))
        rival = self.engine()
        self.assertEqual(self.call(rival, 'openLibrary')['error']['code'], 'library_busy')
        self.stop(rival)
        saved = dict(self.directory(), naming='title', version=2)
        self.assertEqual(self.call(p, 'settings', **dict(saved, version=1))['result'], saved)
        self.assertEqual(self.call(p, 'settings', version=1, naming='quality')['error']['code'], 'stale_version')
        self.stop(p)
        p = self.engine()
        self.assertEqual(self.call(p, 'openLibrary')['result'], saved)
        self.dest.rename(self.home / 'old')
        self.dest.mkdir()
        self.assertEqual(self.call(p, 'settings', **saved)['error']['code'], 'unsafe_destination')
        self.assertEqual(self.call(p, 'settings', version=2, naming='quality')['result'],
                         dict(version=3, naming='quality'))
        self.stop(p)

    def test_invalid_library_never_reset(self):
        p = self.engine()
        self.assertIn('result', self.call(p, 'openLibrary'))
        self.stop(p)
        db = self.library / 'library.sqlite'
        for version, expected in ((9, 'library_newer'), (0, 'library_invalid')):
            con = sqlite3.connect(db)
            con.execute(f'PRAGMA user_version={version}')
            con.close()
            before = db.read_bytes()
            p = self.engine()
            self.assertEqual(self.call(p, 'openLibrary')['error']['code'], expected)
            self.stop(p)
            self.assertEqual(db.read_bytes(), before)
        db.write_bytes(b'not a database')
        p = self.engine()
        self.assertIn('error', self.call(p, 'openLibrary'))
        self.stop(p)
        self.assertEqual(db.read_bytes(), b'not a database')
        old = self.library.rename(self.home / 'moved')
        self.library.symlink_to(old)
        p = self.engine()
        self.assertEqual(self.call(p, 'openLibrary')['error']['code'], 'library_invalid')
        self.stop(p)

    def test_swapped_library_and_full_disk_abort(self):
        from macos.engine.media_library import Library, MediaError
        with closing(Library(self.library)) as library:
            with self.assertRaises(MediaError):
                with library.transaction() as db:
                    db.execute("UPDATE preferences SET version=7")
                    raise OSError(28, 'simulated full disk')
            self.assertEqual(library.settings()['version'], 1)
            self.library.rename(self.home / 'old')
            self.library.mkdir(mode=0o700)
            with self.assertRaises(MediaError):
                library.settings(dict(version=1, naming='title'))
            self.assertEqual(list(self.library.iterdir()), [])

    def parse(self, p, url, **options):
        self.assertIn('result', self.call(p, 'parse', url=url, **options))
        items = []
        while True:
            event = self.read(p)
            if event['event'] == 'parse_end':
                self.assertNotIn('code', event)
                return items[0]
            if event['event'] == 'item':
                items.append(event)
            else:
                p.events.append(event)

    def finish(self, p, task):
        messages = []
        while True:
            event = next((e for e in p.events if e.get('taskId') == task), None)
            if event:
                p.events.remove(event)
            else:
                event = self.read(p)
                if event.get('taskId') != task:
                    p.events.append(event)
                    continue
            messages.append(event)
            if event['status'] != 'progress':
                return messages

    def test_delivery_stages(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        item = self.parse(p, sample.url('clip.mp4'))
        params = dict(self.directory(), resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                      operationId='1' * 32)
        task = self.call(p, 'download', **params)['result']['taskId']
        events = self.finish(p, task)
        self.assertEqual(events[-1]['status'], 'delivered')
        self.assertIn('saving', [e['stage'] for e in events[:-1]])
        self.assertEqual(Path(events[-1]['path']).read_bytes(), (sample.root / 'clip.mp4').read_bytes())
        self.stop(p)

    def test_decode_error_detail(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        item = self.parse(p, sample.url('clip.mp4'))
        (sample.root / 'clip.mp4').write_bytes(b'broken' * 5000)
        result = self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                           formatId=item['formats'][0]['formatId'], operationId='2' * 32)['result']
        event = self.finish(p, result['taskId'])[-1]
        self.assertEqual(event['status'], 'failed')
        self.assertEqual(event.get('detail'), 'decode')
        self.assertFalse(list(self.dest.iterdir()))
        self.stop(p)

    def test_other_volume_rejected_before_start(self):
        from macos.engine.media_library import Library, MediaError
        from unittest.mock import patch
        params = self.directory()
        fstat = os.fstat

        def changed(fd):
            info = fstat(fd)
            if info.st_ino == self.dest.stat().st_ino:
                return os.stat_result((*info[:2], info.st_dev + 1, *info[3:]))
            return info

        params['directoryDevice'] = str(self.dest.stat().st_dev + 1)
        with closing(Library(self.library)) as library, patch.object(os, 'fstat', changed):
            with self.assertRaisesRegex(MediaError, 'cross_device'):
                library.settings(dict(params, version=1, naming='title'))
            self.assertEqual(library.settings(), dict(version=1, naming='quality'))
        self.assertFalse(list(self.dest.iterdir()))

    def test_cross_device_at_admission(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection=f"""
original = os.fstat
def other_volume(fd):
    st = original(fd)
    if st.st_ino == {self.dest.stat().st_ino}:
        return os.stat_result((*st[:2], st.st_dev + 1, *st[3:]))
    return st
os.fstat = other_volume
""")
        self.call(p, 'openLibrary')
        item = self.parse(p, sample.url('clip.mp4'))
        params = self.directory()
        params['directoryDevice'] = str(self.dest.stat().st_dev + 1)
        reply = self.call(p, 'download', **params, resultId=item['resultId'],
                          formatId=item['formats'][0]['formatId'], operationId='8' * 32)
        self.assertEqual(reply['error']['code'], 'cross_device')
        self.assertFalse(list(self.dest.iterdir()))
        self.stop(p)

    def test_failed_schema_upgrade_rolls_back(self):
        from macos.engine.media_library import Library, MediaError
        # No v0 importer. Exercise the migration boundary on a fresh real v1.
        with closing(Library(self.library)) as library:
            saved = library.settings(dict(self.directory(), version=1, naming='title'))
            backup = self.library / 'before.sqlite'
            fd = os.open(backup, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(backup)) as copy:
                library.db.backup(copy)
            with self.assertRaises(MediaError):
                with library.transaction() as db:
                    db.execute('ALTER TABLE preferences RENAME TO old_preferences')
                    db.execute('PRAGMA user_version=2')
                    raise OSError('injected migration failure')
        with closing(Library(self.library)) as library, closing(sqlite3.connect(backup)) as copy:
            self.assertEqual(library.settings(), saved)
            self.assertEqual(library.db.execute('SELECT * FROM preferences').fetchall(),
                             copy.execute('SELECT * FROM preferences').fetchall())

    def test_ordinary_title_survives_preview_delivery_and_history(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        (sample.root / 'qa.html').write_text(
            '<title>Q&amp;A - What is a Token?</title><video src="/clip.mp4"></video>')
        p = self.engine()
        self.call(p, 'openLibrary')
        item = self.parse(p, sample.url('qa.html'))
        title = 'Q&A - What is a Token?'
        fmt = item['formats'][0]
        self.assertEqual(item['title'], title)
        self.assertEqual(fmt['basenameTitle'], title)
        self.assertTrue(fmt['basenameQuality'].startswith(title + ' ['))
        task = self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                         formatId=fmt['formatId'], operationId='1' * 32)['result']['taskId']
        result = self.finish(p, task)[-1]
        self.assertEqual(result['status'], 'delivered')
        self.assertEqual(Path(result['path']).name, fmt['basenameQuality'] + '.mp4')
        row, = self.call(p, 'history')['result']['items']
        self.assertEqual((row['title'], row['path']), (title, result['path']))
        self.stop(p)

    def test_visible_titles_distinguish_words_from_credentials(self):
        from macos.engine.media_selection import visible
        for title in ('How does it work?', 'Q&A', 'LLM Token 原理', '饼干 Cookie 教程',
                      'Password Managers', 'Digital Signature', 'Authorization Basics'):
            with self.subTest(title=title):
                self.assertEqual(visible(title, '媒体'), title)
        for title in ('https://media.invalid/clip', '?session=Private123', 'x%26k%3DPrivate123',
                      'token%253DPrivate123', 'token Private123', 'Password hunter2',
                      'token "Private123"', 'password%20%27hunter2%27', 'refresh_token abcdefghijkl',
                      'access_token abcdef', 'client_secret abcdef', 'cookie "aValue"', 'password "secret"',
                      'Cookie: Private123', 'Authorization: Basic Private123', 'Bearer Private123',
                      'refresh_token%3APrivate123', '"password": "Private123"', 'signature：Private123',
                      '提取码 1234', '口令 1234', 'x' * 32):
            with self.subTest(title=title):
                self.assertEqual(visible(title, '媒体'), '媒体')

    def test_names_and_collisions(self):
        from macos.tests.media_samples import MediaSamples
        from uuid import uuid4
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        item = self.parse(p, sample.url('clip.mp4'))
        fmt = item['formats'][0]
        self.assertIn('[', fmt['basenameQuality'])
        self.assertNotIn('[', fmt['basenameTitle'])
        self.assertEqual(fmt['extension'], 'mp4')
        def submit(name):
            return self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                             formatId=fmt['formatId'], basename=name, operationId=str(uuid4()))
        for name in ('', '.', '..', '../other', 'a:b', 'a\nb', '文' * 67, ' '):
            self.assertEqual(submit(name)['error']['code'], 'invalid_name')
        (self.dest / '试片.mp4').write_bytes(b'keep')
        tasks = [submit('试片')['result']['taskId'] for _ in range(2)]
        paths = {Path(self.finish(p, task)[-1]['path']) for task in tasks}
        self.assertEqual({path.name for path in paths}, {'试片 (2).mp4', '试片 (3).mp4'})
        self.assertEqual((self.dest / '试片.mp4').read_bytes(), b'keep')
        self.stop(p)

    def submit(self, p, sample, name='slow.mp4', **options):
        from uuid import uuid4
        item = self.parse(p, sample.url(name))
        params = dict(self.directory(), resultId=item['resultId'], formatId=item['formats'][0]['formatId'],
                      operationId=str(uuid4()))
        params.update(options)
        return self.call(p, 'download', **params)['result'], params

    def test_job_is_durable_and_operation_is_unique(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        job, params = self.submit(p, sample)
        self.assertTrue(job['jobId'])
        self.assertTrue(sample.started.wait(5))
        self.assertEqual(self.call(p, 'download', **params)['error']['code'], 'stale_version')
        self.call(p, 'release', resultId=params['resultId'])
        active, = self.call(p, 'jobs')['result']['items']
        self.assertEqual(active['jobId'], job['jobId'])
        self.assertEqual(active['status'], 'active')
        p.kill()
        p.wait(timeout=5)
        again = self.engine()
        self.call(again, 'openLibrary')
        old, = self.call(again, 'jobs')['result']['items']
        self.assertEqual(old['jobId'], job['jobId'])
        self.assertNotEqual(old['status'], 'active')
        self.assertGreater(old['version'], active['version'])
        self.assertFalse(list(self.dest.iterdir()))
        self.stop(again)

    def test_only_first_page_loaded_and_no_raw_share_data(self):
        from macos.engine.media_library import Library
        from macos.engine.media_jobs import Jobs
        from types import SimpleNamespace
        from uuid import uuid4

        secret = 'PrivateSecret123'
        url = 'https://media.invalid/clip?token=' + secret
        video = SimpleNamespace(url=url, title='token=' + secret, info=dict(
            url=url, id=secret, format_id='v', http_headers={'Authorization': secret}))
        option = SimpleNamespace(kind='video', format='v', streams=[('v', 0)], size=0,
                                 variant='', label='Cookie: ' + secret)
        with closing(Library(self.library)) as library:
            jobs = Jobs(library)
            for i in range(25):
                params = dict(self.directory(), operationId=str(uuid4()))
                jobs.accept(video, option, params, 'example', uuid4().hex)
        p = self.engine()
        self.call(p, 'openLibrary')
        page = self.call(p, 'jobs')['result']
        self.assertEqual(len(page['items']), 20)
        self.assertIn('next', page)
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        first = self.call(p, 'jobs')['result']
        self.assertEqual(first, page)
        second = self.call(p, 'jobs', cursor=page['next'])['result']
        self.assertEqual(len({job['jobId'] for job in first['items'] + second['items']}), 25)
        self.stop(p)
        for path in self.library.rglob('*'):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes())

    def test_exclusive_rename_crash_window(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        for stage in ('before', 'renamed', 'changed', 'moved', 'replaced', 'after_commit'):
            with self.subTest(stage=stage):
                self.library = self.home / stage
                self.dest = self.home / ('out-' + stage)
                self.dest.mkdir()
                (self.dest / 'video.mp4').write_bytes(b'original')
                p = self.engine(injection=f"""
from macos.engine import media_storage, media_jobs
rename = media_storage._exclusive
finish = media_jobs.Jobs.finish
def crash(*args):
    if args[0] == args[2]:
        return rename(*args)
    if '{stage}' == 'before':
        os._exit(78)
    rename(*args)
    if '{stage}' != 'after_commit':
        os._exit(78)
def lost(*args, **kwargs):
    finish(*args, **kwargs)
    os._exit(78)
media_storage._exclusive = crash
media_jobs.Jobs.finish = lost
""")
                self.call(p, 'openLibrary')
                accepted, _ = self.submit(p, sample, 'clip.mp4', basename='video')
                self.assertEqual(p.wait(timeout=10), 78)
                target = self.dest / 'video (2).mp4'
                self.assertEqual(target.exists(), stage != 'before')
                if stage == 'changed':
                    target.chmod(0o600)
                    target.write_bytes(b'x' * target.stat().st_size)
                if stage in ('replaced', 'moved'):
                    old = target.rename(self.dest / 'moved.mp4')
                    if stage == 'replaced':
                        target.write_bytes(old.read_bytes())
                again = self.engine()
                self.call(again, 'openLibrary')
                items = self.call(again, 'jobs')['result']['items']
                if stage == 'after_commit':
                    self.assertFalse(items)
                else:
                    job, = items
                    self.assertEqual(job['status'], 'unknown')
                    self.assertEqual(job['jobId'], accepted['jobId'])
                    ref = dict(jobId=job['jobId'], version=job['version'])
                    self.assertIn('error', self.call(again, 'retry', **ref, fromStart=True))
                    task = self.call(again, 'reconcile', **ref)['result']
                    event = self.finish(again, task['taskId'])[-1]
                    if stage == 'renamed':
                        self.assertEqual(event['status'], 'delivered')
                        self.assertEqual(event['path'], str(target))
                    else:
                        self.assertEqual(event['code'], 'unknown_outcome')
                    self.assertIn('error', self.call(again, 'reconcile', **ref))
                self.stop(again)
                self.assertEqual((self.dest / 'video.mp4').read_bytes(), b'original')
                with closing(sqlite3.connect(self.library / "library.sqlite")) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],
                                     int(stage in ('renamed', 'after_commit')))

    def test_pause_active_and_queued_then_cancel(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        active, params = self.submit(p, sample)
        self.assertTrue(sample.started.wait(4))
        others = []
        for i in range(3):
            params['operationId'] = str(i + 3) * 32
            others.append(self.call(p, 'download', **params)['result'])
        queued = others.pop()
        for job in (queued, active):
            self.assertTrue(self.call(p, 'pause', **job)['result']['accepted'])
            self.assertIn('error', self.call(p, 'pause', **job))
        sample.release.set()
        for job in (queued, active):
            paused = self.finish(p, job['taskId'])[-1]
            self.assertEqual(paused['status'], 'paused')
            self.assertIn('error', self.call(p, 'cancel', **job))
        for job in others:
            self.assertEqual(self.finish(p, job['taskId'])[-1]['status'], 'delivered')
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        jobs = self.call(p, 'jobs')['result']['items']
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            self.assertEqual(job['status'], 'paused')
            result = self.call(p, 'cancel', **job)['result']
            self.assertEqual(result['job']['status'], 'cancelled')
        self.assertFalse(self.call(p, 'jobs')['result']['items'])
        self.assertFalse(list((self.library / '.vd-media').iterdir()))
        self.assertEqual(len(list(self.dest.iterdir())), 2)
        self.stop(p)

    def test_intent_failure_prevents_publication(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection="""
from macos.engine.media_jobs import Jobs
from macos.engine.media_core import MediaError
def no_space(*args, **kwargs):
    raise MediaError('library_write')
Jobs.intent = no_space
""")
        self.call(p, 'openLibrary')
        accepted, _ = self.submit(p, sample, 'clip.mp4')
        reply = self.finish(p, accepted['taskId'])[-1]
        self.assertEqual(reply['status'], 'failed')
        self.assertEqual(reply['code'], 'library_write')
        self.assertEqual(list(self.dest.iterdir()), [])
        self.stop(p)

    def test_resume_is_explicit_and_selection_is_bound(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        job, params = self.submit(p, sample, basename='保留')
        self.assertTrue(sample.started.wait(4))
        self.assertTrue(self.call(p, 'pause', **job)['result']['accepted'])
        sample.release.set()
        self.assertEqual(self.finish(p, job['taskId'])[-1]['status'], 'paused')
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        item, = self.call(p, 'jobs')['result']['items']
        ref = dict(jobId=item['jobId'], version=item['version'])
        self.assertEqual(self.call(p, 'continue', **ref)['error']['code'], 'restart_required')
        self.assertEqual(self.call(p, 'continue', **ref, accessRevision='unexpected',
                                   fromStart=True)['error']['code'], 'access_denied')
        self.assertEqual(self.call(p, 'continue', **ref, url=sample.url('other.mp4'),
                                   fromStart=True)['error']['code'], 'selection_changed')
        next_job = self.call(p, 'continue', **ref, fromStart=True)['result']
        self.assertNotEqual(job['taskId'], next_job['taskId'])
        self.assertEqual(job['jobId'], next_job['jobId'])
        self.assertIn('error', self.call(p, 'continue', **ref, fromStart=True))
        event = self.finish(p, next_job['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        self.assertEqual(Path(event['path']), self.dest / '保留.mp4')
        self.assertEqual(Path(event['path']).read_bytes(), (sample.root / 'slow.mp4').read_bytes())
        self.assertFalse(list((self.library / '.vd-media').iterdir()))
        self.stop(p)

    def test_retry_needs_source_consent_and_new_folder(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        url = sample.url('clip.mp4?token=private_token_value')
        item = self.parse(p, url)
        source = sample.root / 'clip.mp4'
        original = source.read_bytes()
        source.write_bytes(b'notmedia' * 4096)
        first = self.call(p, 'download', **self.directory(), resultId=item['resultId'], basename='保留',
                          formatId=item['formats'][0]['formatId'], operationId='5' * 32)['result']
        result = self.finish(p, first['taskId'])[-1]
        self.assertEqual(result['status'], 'failed')
        self.stop(p)
        self.assertNotIn(b'private_token_value', (self.library / 'library.sqlite').read_bytes())
        source.write_bytes(original)
        p = self.engine()
        self.call(p, 'openLibrary')
        ref = dict(jobId=first['jobId'], version=result['version'])
        self.assertEqual(self.call(p, 'retry', **ref)['error']['code'], 'source_required')
        self.assertEqual(self.call(p, 'retry', **ref, url=url)['error']['code'], 'restart_required')
        self.dest.rename(self.home / 'old')
        self.dest.mkdir()
        self.assertEqual(self.call(p, 'retry', **ref, url=url, fromStart=True)['error']['code'],
                         'unsafe_destination')
        retry = self.call(p, 'retry', **ref, url='测试分享 ' + url, fromStart=True, **self.directory())['result']
        event = self.finish(p, retry['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        self.assertEqual(event['jobId'], first['jobId'])
        self.assertEqual((self.dest / '保留.mp4').read_bytes(), original)
        self.stop(p)

    def test_clear_history_is_durable_and_does_not_delete_files(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        entries = []
        for _ in range(2):
            accepted, params = self.submit(p, sample, 'clip.mp4', basename='本地记录')
            self.finish(p, accepted['taskId'])
            entries.append(accepted['jobId'])
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        rows = self.call(p, 'history')['result']['items']
        self.assertEqual([r['jobId'] for r in rows], entries[::-1])
        self.assertNotEqual(rows[0]['path'], rows[1]['path'])
        self.assertTrue(all(r['deliveredAt'] and r['sha256'] and r['identity'] for r in rows))
        self.assertTrue(self.call(p, 'removeHistory', jobId=entries[0])['result'])
        self.assertEqual(len(self.call(p, 'history')['result']['items']), 1)
        active, _ = self.submit(p, sample)
        self.assertTrue(sample.started.wait(4))
        self.call(p, 'pause', **active)
        sample.release.set()
        self.finish(p, active['taskId'])
        self.assertTrue(self.call(p, 'clearHistory')['result'])
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        self.assertFalse(self.call(p, 'history')['result']['items'])
        self.assertEqual(self.call(p, 'jobs')['result']['items'][0]['jobId'], active['jobId'])
        item = self.parse(p, sample.url('clip.mp4'))
        params.update(resultId=item['resultId'], formatId=item['formats'][0]['formatId'])
        self.assertEqual(self.call(p, 'download', **params)['error']['code'], 'stale_version')
        self.assertFalse(self.call(p, 'history')['result']['items'])
        self.stop(p)
        for row in rows:
            self.assertEqual(Path(row['path']).read_bytes(), (sample.root / 'clip.mp4').read_bytes())
        with closing(sqlite3.connect(self.library / 'library.sqlite')) as db:
            self.assertEqual(db.execute("SELECT data FROM jobs WHERE status='delivered'").fetchall(),
                             [(None,), (None,)])

    def test_shutdown_requires_persistent_confirmation_and_allows_retry(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection="""
from macos.engine.media_jobs import Jobs
from macos.engine.media_core import MediaError
original = Jobs.finish
def fault(*args, **kwargs):
    Jobs.finish = original
    raise MediaError('library_write')
Jobs.finish = fault
""")
        self.call(p, 'openLibrary')
        accepted, _ = self.submit(p, sample, 'clip.mp4')
        event = self.finish(p, accepted['taskId'])[-1]
        self.assertNotEqual(event['status'], 'delivered')
        reply = self.call(p, 'shutdown')
        self.assertEqual(reply['error']['code'], 'library_write')
        self.assertEqual(reply['error']['jobIds'], [accepted['jobId']])
        self.stop(p)
        p = self.engine()
        self.call(p, 'openLibrary')
        history, = self.call(p, 'history')['result']['items']
        self.assertEqual(history['jobId'], accepted['jobId'])
        self.assertEqual(len(list(self.dest.iterdir())), 1)
        self.stop(p)

    def test_destination_alias_cannot_enter_library(self):
        from macos.engine.media_library import Library, MediaError
        with closing(Library(self.library)) as library:
            alias = self.home / 'library'
            if not alias.exists():
                alias.symlink_to(self.library)
            st = alias.stat()
            params = dict(directory=str(alias) + '/', directoryDevice=str(st.st_dev),
                          directoryInode=str(st.st_ino), version=1, naming='quality')
            with self.assertRaisesRegex(MediaError, 'unsafe_destination'):
                library.settings(params)

    def test_resume_survives_interrupted_second_checkpoint_commit(self):
        from macos.tests.resume_samples import ResumeSamples
        from uuid import uuid4

        def pause(engine, ref):
            deadline = time.monotonic() + 8
            while self.read(engine, deadline=deadline).get('downloaded', 0) < 256 * 1024:
                pass
            self.assertTrue(self.call(engine, 'pause', **ref)['result']['accepted'])

        with ResumeSamples(parallel=False, seconds=2) as sample:
            first = self.engine()
            self.call(first, 'openLibrary')
            item = self.parse(first, sample.url)
            job = self.call(first, 'download', **self.directory(), resultId=item['resultId'],
                            formatId=item['formats'][0]['formatId'], operationId=uuid4().hex)['result']
            pause(first, job)
            paused = self.finish(first, job['taskId'])[-1]
            self.stop(first)
            original, = self.library.rglob('*.part')
            before = original.read_bytes()
            second = self.engine(injection="""
from macos.engine import media_jobs
save = media_jobs.save
def interrupt(db, job):
    if job['status'] == 'paused' and job.get('checkpoint'):
        os._exit(78)
    save(db, job)
media_jobs.save = interrupt
""")
            self.call(second, 'openLibrary')
            resumed = self.call(second, 'continue', jobId=job['jobId'], version=paused['version'])['result']
            pause(second, resumed)
            self.assertEqual(second.wait(timeout=8), 78)
            self.assertEqual(original.read_bytes(), before)
            third = self.engine()
            self.call(third, 'openLibrary')
            row, = self.call(third, 'jobs')['result']['items']
            marker = len(sample.requests)
            retried = self.call(third, 'retry', jobId=row['jobId'], version=row['version'])['result']
            result = self.finish(third, retried['taskId'])[-1]
            self.assertEqual(result['status'], 'delivered', result.get('code'))
            self.assertEqual(Path(result['path']).read_bytes(), sample.payload)
            self.assertEqual([r['start'] for r in sample.requests[marker:] if r['method'] == 'GET'], [len(before)])
            self.stop(third)

    def test_direct_resume_requests_only_missing_bytes(self):
        from macos.tests.resume_samples import ResumeSamples
        from uuid import uuid4
        # Disable progress coalescing in both layers only. Keep real clocks for
        # the protocol, sockets, file writes and the restarted engine.
        progress_clock = """
from itertools import count
from types import SimpleNamespace
from macos.engine.media_core import MediaCore
start = MediaCore.__init__
def setup(self):
    start(self)
    from app.core import manager
    from app import fastdl
    report = fastdl.FastDownloader._report
    fastdl.FastDownloader._report = lambda dl, force=False: report(dl, force=True)
    ticks = count(1.0, 0.25)
    manager.time = SimpleNamespace(monotonic=ticks.__next__, sleep=manager.time.sleep)
MediaCore.__init__ = setup
"""
        for parallel in (False, True):
            # Stop each lane well before it completes. The reported threshold
            # then proves that more than one distinct range has been written.
            gate = 256 * 1024 if parallel else 1024 * 1024
            with self.subTest(parallel=parallel), ResumeSamples(parallel=parallel, seconds=0) as sample:
                p = self.engine(injection=progress_clock)
                self.call(p, 'openLibrary')
                item = self.parse(p, sample.url)
                sample.gate_bytes = gate
                first = self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                                  formatId=item['formats'][0]['formatId'], operationId=str(uuid4()))['result']
                self.assertTrue(sample.gated.wait(5))
                # A high-offset write can grow a sparse file past the threshold
                # long before the client has actually received that many bytes.
                deadline = time.monotonic() + 5
                while True:
                    event = self.read(p, deadline=deadline)
                    self.assertEqual(event['taskId'], first['taskId'])
                    self.assertEqual(event['status'], 'progress')
                    if event.get('downloaded', 0) > 768 * 1024:
                        break
                self.assertTrue(self.call(p, 'pause', **first)['result']['accepted'])
                sample.release.set()
                end = self.finish(p, first['taskId'])[-1]
                self.assertEqual(end['status'], 'paused')
                self.stop(p)
                with closing(sqlite3.connect(self.library / 'library.sqlite')) as db:
                    record = json.loads(db.execute('SELECT data FROM jobs WHERE id=?', (first['jobId'],)).fetchone()[0])
                regions = record['checkpoint']['regions']
                self.assertGreaterEqual(len(regions), 2 if parallel else 1)
                saved = sum(hi - lo for lo, hi, _ in regions)
                self.assertGreaterEqual(saved, event['downloaded'])
                self.assertLess(saved, len(sample.payload))
                marker = len(sample.requests)
                again = self.engine()
                self.call(again, 'openLibrary')
                ref = dict(jobId=first['jobId'], version=end['version'])
                resumed = self.call(again, 'continue', **ref)['result']
                last = self.finish(again, resumed['taskId'])[-1]
                self.assertEqual(last['status'], 'delivered', last.get('code'))
                self.assertEqual(Path(last['path']).read_bytes(), sample.payload)
                self.stop(again)
                patches = [(r['start'], r['end']) for r in sample.requests[marker:]
                           if r['method'] == 'GET' and r['ifRange']]
                self.assertTrue(patches)
                self.assertFalse(any(r['method'] == 'GET' and not r['ifRange']
                                     for r in sample.requests[marker:]), 'unexpected full GET during resume')
                cursor = 0
                for lo, hi in sorted(patches + [(lo, hi) for lo, hi, _ in regions]):
                    self.assertEqual(lo, cursor)
                    cursor = hi
                self.assertEqual(cursor, len(sample.payload))

    def test_shutdown_during_validation_rechecks_whole_input(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection="""
from macos.engine import media_validation
from macos.engine.media_core import MediaError
import time
def wait(fd, *, cancelled, **kwargs):
    for _ in range(500):
        if cancelled():
            raise MediaError('interrupted')
        time.sleep(.01)
    raise RuntimeError('probe timed out')
media_validation.validate_media = wait
""")
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample, 'clip.mp4')
        while True:
            msg = self.read(p)
            self.assertEqual(msg['status'], 'progress')
            if msg.get('stage') == 'verifying':
                break
        self.stop(p)
        self.assertFalse(list(self.dest.iterdir()))
        again = self.engine()
        self.call(again, 'openLibrary')
        record, = self.call(again, 'jobs')['result']['items']
        self.assertEqual(record['status'], 'paused')
        next_job = self.call(again, 'continue', jobId=first['jobId'], version=record['version'])['result']
        event = self.finish(again, next_job['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        self.assertEqual(Path(event['path']).read_bytes(), (sample.root / 'clip.mp4').read_bytes())
        self.stop(again)

    def test_merge_exit_reuses_two_verified_inputs(self):
        import time
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        sample.dash()
        marker = self.home / 'merging'
        p = self.engine(injection=f"""
from macos.engine import media_process
original = media_process.ManagedTool
class BlockMerge(original):
    def __init__(self, args, **kwargs):
        if args.count('-i') == 2:
            open({str(marker)!r}, 'xb').close()
            args = ['/bin/sleep', '15']
        super().__init__(args, **kwargs)
media_process.ManagedTool = BlockMerge
""")
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample, 'manifest.mpd')
        deadline = time.monotonic() + 6
        while not marker.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        self.assertIn('error', self.call(p, 'pause', **first))
        self.stop(p)
        self.assertFalse(list(self.dest.iterdir()))
        # The manifest remains reachable, but no segment can be downloaded.
        for path in sample.root.glob('*.m4s'):
            path.unlink()
        again = self.engine()
        self.call(again, 'openLibrary')
        record, = self.call(again, 'jobs')['result']['items']
        self.assertEqual(record['status'], 'paused')
        next_job = self.call(again, 'continue', jobId=first['jobId'], version=record['version'])['result']
        event = self.finish(again, next_job['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        probe = subprocess.check_output([ROOT / 'ffmpeg/ffprobe', '-v', 'error', '-show_entries',
                                         'stream=codec_type', '-of', 'csv=p=0', event['path']], timeout=5)
        self.assertCountEqual(probe.splitlines(), [b'video', b'audio'])
        self.stop(again)

    def test_hls_pause_requires_fresh_confirmation_and_recounts_gaps(self):
        import time
        from macos.tests.media_samples import MediaSamples
        from macos.tests.window_samples import prepare
        sample = self.enterContext(MediaSamples())
        prepare(sample)
        marker = self.home / 'fragment'
        p = self.engine(injection=f"""
import time
from macos.engine import media_fragments
original = media_fragments._read
def hold(*args):
    open({str(marker)!r}, 'a').close()
    time.sleep(.3)
    return original(*args)
media_fragments._read = hold
""")
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample, 'sample.m3u8')
        deadline = time.monotonic() + 8
        while not marker.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        self.assertIn('result', self.call(p, 'pause', **first))
        record = self.finish(p, first['taskId'])[-1]
        self.assertEqual(record['status'], 'paused')
        self.stop(p)
        again = self.engine()
        self.call(again, 'openLibrary')
        ref = dict(jobId=first['jobId'], version=record['version'])
        self.assertEqual(self.call(again, 'continue', **ref)['error']['code'], 'restart_required')
        task = self.call(again, 'continue', **ref, fromStart=True)['result']
        event = self.finish(again, task['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        self.assertEqual(event['missingFragments'], 1)
        (sample.root / 'withheld.ts').rename(sample.root / 'sample2.ts')
        second, _ = self.submit(again, sample, 'sample.m3u8')
        complete = self.finish(again, second['taskId'])[-1]
        self.assertEqual(complete['status'], 'delivered')
        self.assertNotIn('missingFragments', complete)
        records = self.call(again, 'history')['result']['items']
        self.assertEqual([r.get('missingFragments') for r in records], [None, 1])
        self.stop(again)

    def test_changed_entity_preserves_previous_material_until_consent(self):
        from macos.tests.resume_samples import ResumeSamples
        with ResumeSamples(parallel=False, seconds=2) as sample:
            p = self.engine()
            self.call(p, 'openLibrary')
            item = self.parse(p, sample.url)
            accepted = self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                                 formatId=item['formats'][0]['formatId'], operationId='9' * 32)['result']
            while self.read(p).get('downloaded', 0) < 256 * 1024:
                pass
            self.call(p, 'pause', **accepted)
            paused = self.finish(p, accepted['taskId'])[-1]
            self.assertEqual(paused['status'], 'paused')
            part, = self.library.rglob('*.part')
            before = part.read_bytes()
            self.assertTrue(before)
            sample.tag = '"replacement"'
            ref = dict(jobId=accepted['jobId'], version=paused['version'])
            next_job = self.call(p, 'continue', **ref)['result']
            failure = self.finish(p, next_job['taskId'])[-1]
            self.assertEqual(failure['code'], 'restart_required')
            self.assertTrue(part.exists(), 'a changed entity must not erase prior progress')
            self.assertEqual(part.read_bytes(), before)
            self.assertFalse(list(self.dest.iterdir()))
            self.stop(p)
            p = self.engine()
            self.call(p, 'openLibrary')
            ref['version'] = failure['version']
            self.assertEqual(self.call(p, 'retry', **ref)['error']['code'], 'restart_required')
            self.assertTrue(part.exists())
            self.assertTrue(self.call(p, 'cancel', **ref)['result']['accepted'])
            self.assertFalse(part.exists())
            self.stop(p)

    def test_cancel_active_erases_metadata_and_large_versions_are_rejected(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample)
        self.assertTrue(sample.started.wait(5))
        self.assertIn('error', self.call(p, 'cancel', **dict(first, version=2**63)))
        self.assertTrue(self.call(p, 'cancel', **first)['result']['accepted'])
        sample.release.set()
        self.assertEqual(self.finish(p, first['taskId'])[-1]['status'], 'cancelled')
        self.stop(p)
        with closing(sqlite3.connect(self.library / 'library.sqlite')) as db:
            self.assertEqual(db.execute("SELECT data FROM jobs WHERE status='cancelled'").fetchall(), [(None,)])

    def test_same_generic_page_cannot_substitute_another_stream(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        first, params = self.submit(p, sample)
        self.assertTrue(sample.started.wait(4))
        for i in (2, 3):
            self.call(p, 'download', **dict(params, operationId=str(i) * 32))
        queued, _ = self.submit(p, sample, 'multi.html')
        self.assertTrue(self.call(p, 'pause', **queued)['result']['accepted'])
        paused = self.finish(p, queued['taskId'])[-1]
        sample.release.set()
        page = sample.root / 'multi.html'
        page.write_text(page.read_text().replace('clip.mp4', 'replacement.mp4'))
        (sample.root / 'replacement.mp4').write_bytes((sample.root / 'slow.mp4').read_bytes())
        task = self.call(p, 'continue', jobId=queued['jobId'], version=paused['version'])['result']
        terminal = self.finish(p, task['taskId'])[-1]
        self.assertEqual(terminal.get('code'), 'selection_changed')
        self.stop(p)

    def test_quit_during_committed_intent_finishes_save(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection="""
import threading
from macos.engine.media_jobs import Jobs
from macos.engine.media_core import MediaCore
intent = Jobs.intent
start = MediaCore.__init__
closing = threading.Event()
def wait(*args):
    intent(*args)
    closing.wait(6)
def setup(self):
    start(self)
    stop = self.downloads.manager.pause_for_exit
    def signal():
        stop()
        closing.set()
    self.downloads.manager.pause_for_exit = signal
Jobs.intent = wait
MediaCore.__init__ = setup
""")
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample, 'clip.mp4')
        while self.read(p).get('stage') != 'saving':
            pass
        self.stop(p)
        self.assertEqual(p.events[-1]['status'], 'delivered')
        self.assertEqual(len(list(self.dest.iterdir())), 1)

    def test_slow_reparse_exit_never_converts_pause_to_cancel(self):
        from macos.tests.media_samples import MediaSamples
        import time
        sample = self.enterContext(MediaSamples())
        p = self.engine()
        self.call(p, 'openLibrary')
        first, _ = self.submit(p, sample)
        self.assertTrue(sample.started.wait(4))
        self.call(p, 'pause', **first)
        sample.release.set()
        paused = self.finish(p, first['taskId'])[-1]
        self.stop(p)
        marker = self.home / 'parse'
        release = self.home / 'unblock'
        again = self.engine(injection=f"""
from macos.engine.media_core import MediaCore
from macos.engine.media_jobs import Jobs
import time
now = 0.0
def clock():
    return now
def virtual_join(thread, timeout):
    global now
    if os.path.exists({str(release)!r}):
        thread.join(timeout)
    else:
        now += timeout
real_init = Jobs.__init__
def init_jobs(self, library):
    real_init(self, library, monotonic=clock, join=virtual_join)
Jobs.__init__ = init_jobs
def hold(*args):
    open({str(marker)!r}, 'xb').close()
    for _ in range(800):
        if os.path.exists({str(release)!r}):
            break
        time.sleep(.01)
    return iter(())
MediaCore.parse = hold
""")
        self.call(again, 'openLibrary')
        ref = dict(jobId=first['jobId'], version=paused['version'])
        next_job = self.call(again, 'continue', **ref, fromStart=True)['result']
        deadline = time.monotonic() + 5
        while not marker.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        reply = self.call(again, 'shutdown')
        self.assertIn(first['jobId'], reply['error']['jobIds'])
        release.touch()
        event = self.finish(again, next_job['taskId'])[-1]
        self.assertEqual(event['status'], 'paused')
        self.assertTrue(list(self.library.rglob('*.part')))
        self.stop(again)

    def test_pause_sync_error_is_reported_until_saved(self):
        from macos.tests.media_samples import MediaSamples
        sample = self.enterContext(MediaSamples())
        p = self.engine(injection="""
from macos.engine import media_workspace
from macos.engine.media_core import MediaError
original = media_workspace.snapshot
def once(storage):
    media_workspace.snapshot = original
    raise MediaError('workspace_write')
media_workspace.snapshot = once
""")
        self.call(p, 'openLibrary')
        job, _ = self.submit(p, sample)
        self.assertTrue(sample.started.wait(4))
        self.assertIn('result', self.call(p, 'pause', **job))
        sample.release.set()
        event = self.finish(p, job['taskId'])[-1]
        self.assertNotEqual(event['status'], 'paused')
        self.assertIn(job['jobId'], self.call(p, 'shutdown')['error']['jobIds'])
        self.stop(p)
        again = self.engine()
        self.call(again, 'openLibrary')
        record, = self.call(again, 'jobs')['result']['items']
        self.assertEqual(record['status'], 'paused')
        self.stop(again)

    def test_shutdown_deadline_uses_three_second_boundary(self):
        import threading
        from types import SimpleNamespace
        from app import core
        from macos.engine.media_download import Downloads
        from macos.engine.media_jobs import Jobs, Stop
        from macos.engine.media_library import Library

        class FakeTask:
            def __init__(self):
                self._settled = threading.Event()
                self._stop = False
                self.jobs = None
                self.status = core.PAUSED
                self.files = SimpleNamespace(storage=SimpleNamespace(attempted=False))

        def fake_task():
            return FakeTask()

        # Downloads.close(): still waits before 3.0s, succeeds when settled before 3.0s.
        now = 50.0
        waits = []
        events = []

        def clock():
            return now

        downloads = Downloads(SimpleNamespace(), monotonic=clock)
        downloads.manager.pause_for_exit = lambda: None
        t1, t2 = fake_task(), fake_task()
        fin = threading.Event()
        downloads.active[t1] = ('t1', events.append)
        downloads.active[t2] = ('t2', events.append)
        downloads.finishing[object()] = fin

        def wait_before_deadline(event, timeout):
            nonlocal now
            waits.append(timeout)
            if event is t1._settled:
                now = 52.5
            elif event is t2._settled:
                now = 52.875
            else:
                now = 52.9375
            event.set()
            return True

        downloads.close(wait=wait_before_deadline)
        self.assertEqual(waits, [3.0, 0.5, 0.125])
        self.assertEqual([e['taskId'] for e in events], ['t1', 't2'])

        # Downloads.close(): stops waiting and raises once virtual time reaches 3.0s.
        now = 50.0
        waits.clear()
        downloads = Downloads(SimpleNamespace(), monotonic=clock)
        downloads.manager.pause_for_exit = lambda: None
        t1, t2 = fake_task(), fake_task()
        downloads.active[t1] = ('t1', lambda _: None)
        downloads.active[t2] = ('t2', lambda _: None)

        def wait_worker_timeout(event, timeout):
            nonlocal now
            waits.append(timeout)
            if event is t1._settled:
                now = 52.875
                event.set()
                return True
            now += timeout
            return False

        with self.assertRaisesRegex(TimeoutError, 'Media worker did not stop'):
            downloads.close(wait=wait_worker_timeout)
        self.assertEqual(waits, [3.0, 0.125])
        self.assertEqual(now, 53.0)

        # Downloads.close(): finalizer at exact 3.0s gets 0 remaining and raises.
        now = 50.0
        waits.clear()
        downloads = Downloads(SimpleNamespace(), monotonic=clock)
        downloads.manager.pause_for_exit = lambda: None
        t1 = fake_task()
        fin = threading.Event()
        downloads.active[t1] = ('t1', lambda _: None)
        downloads.finishing[object()] = fin

        def wait_finalizer_timeout(event, timeout):
            nonlocal now
            waits.append(timeout)
            if event is t1._settled:
                now = 53.0
                event.set()
                return True
            return False

        with self.assertRaisesRegex(TimeoutError, 'Media checkpoint not saved'):
            downloads.close(wait=wait_finalizer_timeout)
        self.assertEqual(waits, [3.0, 0.0])

        # Jobs.stop_checks(): still waits before 3.0s, raises once virtual time reaches 3.0s.
        class FakeThread:
            def __init__(self):
                self.alive = True

            def is_alive(self):
                return self.alive

        with closing(Library(self.library)) as library:
            jobs = Jobs(library, monotonic=clock)

            now = 20.0
            joins = []
            th1, th2 = FakeThread(), FakeThread()
            s1, s2 = Stop(), Stop()
            jobs.checks['c1'] = ({'jobId': 'j1'}, th1, s1)
            jobs.checks['c2'] = ({'jobId': 'j2'}, th2, s2)

            def join_before_deadline(thread, timeout):
                nonlocal now
                joins.append(timeout)
                now = 22.5 if thread is th1 else 22.9375
                thread.alive = False

            jobs.stop_checks(join=join_before_deadline)
            self.assertEqual(joins, [3.0, 0.5])
            self.assertEqual((s1.reason, s2.reason), ('paused', 'paused'))

            now = 20.0
            joins.clear()
            th1, th2 = FakeThread(), FakeThread()
            jobs.checks = {'c1': ({'jobId': 'j1'}, th1, Stop()), 'c2': ({'jobId': 'j2'}, th2, Stop())}

            def join_reaches_deadline(thread, timeout):
                nonlocal now
                joins.append(timeout)
                if thread is th1:
                    now = 22.875
                    thread.alive = False
                else:
                    now += timeout

            with self.assertRaisesRegex(TimeoutError, 'Inspection has not stopped'):
                jobs.stop_checks(join=join_reaches_deadline)
            self.assertEqual(joins, [3.0, 0.125])
            self.assertEqual(now, 23.0)

            now = 20.0
            joins.clear()
            th1, th2 = FakeThread(), FakeThread()
            jobs.checks = {'c1': ({'jobId': 'j1'}, th1, Stop()), 'c2': ({'jobId': 'j2'}, th2, Stop())}

            def join_at_exact_deadline(thread, timeout):
                nonlocal now
                joins.append(timeout)
                if thread is th1:
                    now = 23.0
                    thread.alive = False

            with self.assertRaisesRegex(TimeoutError, 'Inspection has not stopped'):
                jobs.stop_checks(join=join_at_exact_deadline)
            self.assertEqual(joins, [3.0, 0.0])

    def test_member_resume_rechecks_grant_and_retains_checkpoint_after_denial(self):
        import socket
        from uuid import uuid4
        from macos.engine.media_selection import fingerprint
        from macos.tests.resume_samples import ResumeSamples

        def open_session(injection=None):
            parent, child = socket.socketpair()
            self.enterContext(parent)
            parent.settimeout(5)
            with child:
                p = self.engine(channel=child, injection=injection)
            self.assertIn('result', self.call(p, 'openLibrary'))
            return p, parent

        def send(**fields):
            channel.sendall(json.dumps(fields).encode() + b'\n')
            self.assertEqual(channel.recv(1), b'\1')

        def install(account):
            revision = str(uuid4())
            send(site='loopback', revision=revision, identity=account,
                 cookies=[dict(name='fixture', value='syntheticMember', domain='127.0.0.1',
                               path='/', hostOnly=True, secure=False)])
            return revision

        sample = self.enterContext(ResumeSamples(parallel=False, seconds=2))
        sample.member = 'fixture=syntheticMember'
        first, channel = open_session()
        identity = str(uuid4())
        original = install(identity)
        item = self.parse(first, sample.url, accessRevision=original)
        accepted = self.call(first, 'download', **self.directory(), resultId=item['resultId'],
                             formatId=item['formats'][0]['formatId'], operationId=str(uuid4()), subtitles=True)['result']
        deadline = time.monotonic() + 8
        while self.read(first, deadline=deadline).get('downloaded', 0) < 256 * 1024:
            pass
        self.assertTrue(self.call(first, 'pause', **accepted)['result']['accepted'])
        paused = self.finish(first, accepted['taskId'])[-1]
        self.assertEqual(paused['status'], 'paused')
        self.stop(first)
        part, = self.library.rglob('*.part')
        before = part.read_bytes()
        self.assertTrue(before)
        path = self.library / 'library.sqlite'
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (1,))
            record = json.loads(db.execute('SELECT data FROM jobs').fetchone()[0])
        self.assertNotEqual(record['sourceKey'], fingerprint(sample.url), 'old anonymous engine would accept')
        self.assertTrue(record['checkpoint']['regions'])
        self.assertNotIn(b'syntheticMember', path.read_bytes())
        self.assertNotIn(original.encode(), path.read_bytes())
        marker = len(sample.requests)
        second, channel = open_session()
        row, = self.call(second, 'jobs')['result']['items']
        self.assertEqual(row['accessSite'], 'loopback')
        self.assertNotIn(identity, json.dumps(row))
        self.assertTrue(row['subtitles'])
        ref = dict(jobId=row['jobId'], version=row['version'])
        self.assertEqual(self.call(second, 'continue', **ref)['error']['code'], 'access_expired')
        switched = install(str(uuid4()))
        self.assertEqual(self.call(second, 'continue', **ref, accessRevision=switched)['error']['code'],
                         'access_expired')
        current = install(identity)
        self.assertIn('error', self.call(second, 'continue', **ref, accessRevision=original))
        send(revoke='loopback')
        self.assertIn('error', self.call(second, 'continue', **ref, accessRevision=current))
        self.assertEqual(len(sample.requests), marker)
        self.assertEqual(part.read_bytes(), before)
        sample.member = 'denied'
        denied = self.call(second, 'continue', **ref, accessRevision=install(identity))['result']
        event = self.finish(second, denied['taskId'])[-1]
        self.assertEqual(event['code'], 'access_denied')
        self.assertEqual(part.read_bytes(), before)
        self.assertFalse(list(self.dest.iterdir()))
        self.stop(second)
        sample.member = 'fixture=syntheticMember'
        third, channel = open_session()
        for status, expected in ((503, 'network_failed'), (412, 'site_restricted'), (429, 'site_restricted')):
            sample.head_error = status
            ref.update(version=event['version'], accessRevision=install(identity))
            retry = self.call(third, 'retry', **ref)['result']
            event = self.finish(third, retry['taskId'])[-1]
            self.assertEqual(event['code'], expected)
            self.assertEqual(part.read_bytes(), before)
        sample.head_error = None
        for status, code in ((401, 'access_expired'), (403, 'access_denied'),
                             (412, 'site_restricted'), (429, 'site_restricted')):
            sample.range_error = status
            mark = len(sample.requests)
            ref.update(version=event['version'], accessRevision=install(identity))
            retry = self.call(third, 'retry', **ref)['result']
            event = self.finish(third, retry['taskId'])[-1]
            self.assertTrue(any(r['method'] == 'HEAD' and r['status'] == 200 for r in sample.requests[mark:]))
            self.assertEqual([r for r in sample.requests[mark:] if r['method'] == 'GET'],
                             [dict(method='GET', status=status, ifRange=True)])
            self.assertEqual(event['code'], code)
            self.assertEqual(part.read_bytes(), before)
        self.stop(third)
        # Refused attempts must not each leave another full copy of the same partial.
        self.assertEqual(list(self.library.rglob('*.part')), [part])
        sample.range_error = None
        limited, channel = open_session('''
from macos.engine.media_core import MediaCore
parse = MediaCore.parse
def downgrade(self, *args):
    for item, video, choices in parse(self, *args):
        for fmt in video.info.get('formats') or [video.info]:
            fmt['height'] = 90
        yield item, video, choices
MediaCore.parse = downgrade
''')
        ref.update(version=event['version'], accessRevision=install(identity))
        retry = self.call(limited, 'retry', **ref)['result']
        event = self.finish(limited, retry['taskId'])[-1]
        self.assertEqual(event['code'], 'selection_changed')
        self.assertEqual(part.read_bytes(), before)
        self.assertFalse(list(self.dest.iterdir()))
        self.stop(limited)
        final, channel = open_session()
        ref.update(version=event['version'], accessRevision=install(identity))
        reply = self.call(final, 'retry', **ref)
        self.assertIn('result', reply, reply.get('error'))
        task = reply['result']
        self.assertEqual(task['jobId'], row['jobId'])
        self.assertIn('error', self.call(final, 'retry', **ref))
        event = self.finish(final, task['taskId'])[-1]
        self.assertEqual(event['status'], 'delivered', event.get('code'))
        self.assertEqual(Path(event['path']).read_bytes(), sample.payload)
        self.assertTrue(event['subtitles'])
        self.assertFalse(any(r['method'] == 'GET' and not r.get('ifRange') for r in sample.requests[marker:]))
        self.assertFalse(list((self.library / '.vd-media').iterdir()))
        self.stop(final)
        self.assertNotIn(b'syntheticMember', path.read_bytes())

    def test_member_resume_pins_grant_and_work_without_persisting_signed_links(self):
        from queue import Queue
        from threading import Event
        from types import SimpleNamespace
        from uuid import uuid4
        from macos.engine.media_access import AccessStore
        from macos.engine.media_jobs import Jobs
        from macos.engine.media_library import Library, MediaError

        store = AccessStore()
        identity, revision = str(uuid4()), str(uuid4())
        page = 'https://www.bilibili.com/video/BV0123456789?p=2'
        signed = page + '&signature=private-signature-fixture'
        cookie = dict(name='SESSDATA', value='private-cookie-fixture', domain='bilibili.com',
                      hostOnly=False, secure=True, path='/')
        store.install('bilibili', revision, [cookie], identity)
        access = store.lookup(page, revision)
        video = SimpleNamespace(url=signed, title='fixture', access=access,
                                info=dict(url=signed, id='work', format_id='v', width=1080, episode_number=2))
        option = SimpleNamespace(kind='video', format='v', streams=[('v', 0)], size=0, variant='', label='1080p')
        with closing(Library(self.library)) as library:
            jobs = Jobs(library)
            params = dict(self.directory(), operationId=str(uuid4()))
            with self.assertRaisesRegex(MediaError, 'access_denied'):
                jobs.accept(video, option, params, cookie['value'], uuid4().hex)
            job = jobs.accept(video, option, params, 'fixture', uuid4().hex)
            jobs.finish(job, dict(status='paused'))
            row, = jobs.page({})['items']
            self.assertEqual(row['accessSite'], 'bilibili')
            self.assertNotIn(identity, json.dumps(row))
            self.assertEqual(job['page'], page)
            with closing(sqlite3.connect(self.home / 'backup.sqlite')) as backup:
                library.db.backup(backup)
            for source in (library.path, self.home / 'backup.sqlite'):
                data = source.read_bytes()
                for forbidden in (b'private-cookie-fixture', b'private-signature-fixture', revision.encode()):
                    self.assertTrue(forbidden not in data)
            started, release, events = Event(), Event(), Queue()

            def parse(url, network):
                started.set()
                if not release.wait(5):
                    raise TimeoutError
                network.access.check()
                yield None, video, {'v': option}

            core = SimpleNamespace(access=store, parse=parse)
            ref = dict(jobId=job['jobId'], version=row['version'], accessRevision=revision)
            with self.assertRaisesRegex(MediaError, 'selection_changed'):
                jobs.resume(core, dict(ref, url=page[:-1] + '3'), 'continue', events.put)
            self.assertFalse(started.is_set())
            response = jobs.resume(core, ref, 'continue', events.put)
            try:
                self.assertTrue(started.wait(3))
                with self.assertRaisesRegex(MediaError, 'stale_version'):
                    jobs.resume(core, ref, 'continue', events.put)
                replacement = str(uuid4())
                store.install('bilibili', replacement, [cookie], identity)
            finally:
                release.set()
            expired = events.get(timeout=5)
            self.assertEqual(expired['taskId'], response['taskId'])
            self.assertEqual(expired['code'], 'access_expired')
            video.access = store.lookup(page, replacement)
            for field, value in [('id', 'other'), ('episode_number', 3), ('width', 720)]:
                old = video.info[field]
                video.info[field] = value
                ref.update(version=expired['version'], accessRevision=replacement)
                jobs.resume(core, ref, 'retry', events.put)
                expired = events.get(timeout=5)
                self.assertEqual(expired['code'], 'selection_changed')
                video.info[field] = old
            jobs.stop_checks()

    def test_bilibili_episode_identity_without_subtitle_download(self):
        from uuid import uuid4
        from macos.tests.media_samples import MediaSamples

        sample = self.enterContext(MediaSamples())
        page = 'https://www.bilibili.com/video/BV1234567890'
        state = sample.root / 'pages.json'
        quality = sample.root / 'quality'
        quality.write_text('64')
        video = sample.root / 'clip.mp4'
        original = video.read_bytes()
        revision = str(uuid4())
        # Exercise the pinned BiliBiliIE's own page -> id/cid mapping. All
        # episodes have the same title, duration, format, media URL and bytes.
        setup = f"""
import json
from pathlib import Path
from types import SimpleNamespace
from yt_dlp.extractor.bilibili import BiliBiliIE
from macos.engine.media_core import MediaCore
from macos.engine.media_access import AccessStore
init = MediaCore.__init__
def setup(core):
    init(core)
    core.access = AccessStore()
    cookie = dict(name='SESSDATA', value='synthetic-episode', domain='bilibili.com',
                  path='/', secure=True, hostOnly=False)
    core.access.install('bilibili', {revision!r}, [cookie], {str(uuid4())!r})
MediaCore.__init__ = setup

def pages():
    return [dict(page=i, cid=cid, part='Part') for i, cid in
            enumerate(json.loads(Path({str(state)!r}).read_text()), 1)]

def webpage(self, url, *args, **kwargs):
    data = dict(title='Fixture', bvid='BV1234567890', cid=101, pages=pages())
    return 'window.__INITIAL_STATE__=' + json.dumps(dict(videoData=data)), SimpleNamespace(url=url)
BiliBiliIE._download_webpage_handle = webpage
BiliBiliIE._download_json = lambda *a, **kw: dict(data=pages())
BiliBiliIE._download_playinfo = lambda *a, **kw: dict(dash=True, timelength=2000)
BiliBiliIE.extract_formats = lambda *a: [dict(url={sample.url('clip.mp4')!r}, ext='mp4', format_id='1',
                                             quality=int(Path({str(quality)!r}).read_text()))]
"""

        def start(p, item):
            receipt = self.call(p, 'download', **self.directory(), resultId=item['resultId'],
                                formatId=item['formats'][0]['formatId'], operationId=str(uuid4()),
                                subtitles=False)['result']
            return self.finish(p, receipt['taskId'])[-1]

        def retry(p, event):
            receipt = self.call(p, 'retry', jobId=event['jobId'], version=event['version'],
                                fromStart=True, accessRevision=revision)['result']
            return self.finish(p, receipt['taskId'])[-1]

        state.write_text('[101]')
        p = self.engine(injection=setup)
        self.call(p, 'openLibrary')
        single = self.parse(p, page, accessRevision=revision)
        video.write_bytes(b'broken' * 5000)
        failed = start(p, single)
        self.assertEqual(failed['status'], 'failed')
        self.stop(p)
        video.write_bytes(original)
        p = self.engine(injection=setup)
        self.call(p, 'openLibrary')
        with self.subTest(case='lower tier after restart with identical stream ID and dimensions'):
            quality.write_text('32')
            failed = retry(p, failed)
            self.assertEqual(failed.get('code'), 'selection_changed')
            self.assertFalse(list(self.dest.iterdir()))
        with self.subTest(case='single without explicit page'):
            quality.write_text('64')
            restored = retry(p, failed)
            self.assertEqual(restored['status'], 'delivered', restored.get('code'))
            self.assertEqual(Path(restored['path']).read_bytes(), original)

        state.write_text('[101,202]')
        second = self.parse(p, page + '?p=2', accessRevision=revision)
        state.write_text('[101,303]')
        prior = set(self.dest.iterdir())
        with self.subTest(case='replacement before first transfer'):
            changed = start(p, second)
            self.assertEqual(changed.get('code'), 'selection_changed')
            self.assertEqual(set(self.dest.iterdir()), prior)

        state.write_text('[101,202]')
        video.write_bytes(b'broken' * 5000)
        failed = start(p, second)
        self.assertEqual(failed['status'], 'failed')
        self.stop(p)
        video.write_bytes(original)
        state.write_text('[101,303]')
        p = self.engine(injection=setup)
        self.call(p, 'openLibrary')
        with self.subTest(case='replacement across restart'):
            changed = retry(p, failed)
            self.assertEqual(changed.get('code'), 'selection_changed')
            self.assertEqual(set(self.dest.iterdir()), prior)
            state.write_text('[101,202]')
            restored = retry(p, changed)
            self.assertEqual(restored['status'], 'delivered', restored.get('code'))
            self.assertEqual(Path(restored['path']).read_bytes(), original)
        self.assertFalse(list(self.dest.glob('*.srt')))
        self.stop(p)

    def test_legacy_bilibili_record_without_episode_proof_keeps_task(self):
        from queue import Queue
        from types import SimpleNamespace
        from unittest.mock import Mock
        from uuid import uuid4
        from macos.engine.media_jobs import Jobs
        from macos.engine.media_library import Library
        from macos.engine.media_selection import fingerprint

        # v1 BiliBiliIE job before the cid was part of selection. A page index
        # alone cannot establish that a later extraction is the same episode.
        url = 'https://www.bilibili.com/video/BV1234567890?p=2'
        info = dict(extractor_key='BiliBili', id='BV1234567890_p2', duration=2, format_id='v',
                    subtitles={'bili-cc': [dict(cid='202')]})
        video = SimpleNamespace(url=url, title='fixture', info=info)
        option = SimpleNamespace(kind='video', format='v', streams=[('v', 0)], size=0, variant='', label='video')
        with closing(Library(self.library)) as library:
            jobs = Jobs(library)
            row = jobs.accept(video, option, dict(self.directory(), operationId=str(uuid4())), 'test', uuid4().hex)
            work = ['BiliBili', 'BV1234567890_p2', None, None, None, None, 2]
            row.update(status='paused', selection=fingerprint([work, 'video', '', 'v', [['v'] + [None] * 12]]))
            with library.transaction() as db:
                db.execute("UPDATE jobs SET status='paused',data=?", (json.dumps(row),))
        with closing(Library(self.library)) as library:
            jobs = Jobs(library)
            saved, = jobs.page({})['items']
            self.assertEqual(saved['jobId'], row['jobId'])
            self.assertEqual(saved['status'], 'paused')
            self.assertNotIn('accessSite', saved)
            events = Queue()
            start = Mock(side_effect=AssertionError('missing original cid'))
            core = SimpleNamespace(parse=lambda *args: [(None, video, {'v': option})],
                                   downloads=SimpleNamespace(start=start))
            for have_cid in (True, False):
                if not have_cid:
                    info.pop('subtitles')
                args = dict(jobId=saved['jobId'], version=saved['version'])
                jobs.resume(core, args, 'continue' if have_cid else 'retry', events.put)
                saved = events.get(timeout=5)
                start.assert_not_called()
                self.assertEqual(saved['code'], 'selection_changed')
                self.assertEqual(len(jobs.page({})['items']), 1)
            jobs.stop_checks()
        self.assertFalse(list(self.dest.iterdir()))
