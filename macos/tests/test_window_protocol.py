"""Window requests through the real Swift client, Python adapter and local media."""
import base64
import hashlib
from pathlib import Path
import unittest

from macos.tests import test_media_cli
from macos.tests.test_media_engine import SAMPLES


class WindowProtocolTest(unittest.TestCase):
    def setUp(self):
        self.client = test_media_cli.CLITest()
        self.addCleanup(self.client.doCleanups)
        self.client.setUp()

    def test_resolve_share(self):
        c = self.client
        target = 'https://example.invalid/watch?v=1'
        for text, url in [('来看 ' + target + '。 ' + target, target),
                          ('BV1xx411c7mD', 'https://www.bilibili.com/video/BV1xx411c7mD')]:
            rid = c.send('resolve', text=text)
            self.assertEqual(c.receive(), dict(id=rid, result=dict(url=url)))
        for text, code in [('没有网址', 'no_link'), ('ftp://example.invalid/file', 'unsupported_url'),
                           ('http://fake:example@example.invalid/', 'unsupported_url'),
                           (target + ' ' + target + '2', 'multiple_links')]:
            rid = c.send('resolve', text=text)
            self.assertEqual(c.receive(), dict(id=rid, error=dict(code=code)))

    def extractor(self, body):
        # Keep the real CLI, isolation, selection builder and protocol. Supply
        # site metadata that a raw local DASH manifest cannot advertise.
        c = self.client
        root = c.isolated_tools()
        engine = root / 'macos/engine/media_engine.py'
        setup = """
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from macos.engine.media_core import MediaCore
initialize = MediaCore.__init__
def wrapped(self):
    initialize(self)
    from app import core
    original = core.extract
""" + body + """
    core.extract = extract
MediaCore.__init__ = wrapped
"""
        engine.write_text(engine.read_text().replace("if __name__ == '__main__':", setup + "\nif __name__ == '__main__':"))
        c.start(root)

    def test_display_choices(self):
        c = self.client
        s = c.samples()
        self.extractor("""
    def extract(options, url):
        info = original(options, url)
        info.update(title='示例一', duration=2, uploader='测试作者', channel='测试频道')
        if url.endswith('/clip.mp4'):
            info.update(title=None, id=None, uploader=None)
        return info
""")
        item, = c.parse(s.dash())
        self.assertEqual((item['title'], item['author'], item['duration']), ('示例一', '测试作者', 2))
        self.assertTrue(item['platform'])
        self.assertFalse(item['hasCover'])
        self.assertEqual({o['kind'] for o in item['formats']}, {'audio', 'video'})
        self.assertTrue(item['formats'][0]['codec'])
        self.assertGreater(item['formats'][0]['bitrate'], 0)
        self.assertGreater(item['formats'][0]['size'], 0)
        self.assertNotIn(s.url(''), str(item))
        item, = c.parse(s.url('clip.mp4'))
        self.assertEqual((item['author'], item['title']), ('测试频道', 'Media'))
        self.assertNotIn(s.url(''), str(item))

    def test_cover_is_separate(self):
        c = self.client
        s = c.samples()
        sample = SAMPLES['cover']
        request = sample['request']
        event, = sample['events']
        self.assertEqual(request['params'], {'resultId': event['resultId']})
        self.assertEqual(request['id'], sample['reply']['id'])
        self.assertEqual(request['id'], event['id'])
        cover = s.root / 'cover.png'
        cover.write_bytes(base64.b64decode(event['data'], validate=True))
        self.extractor("""
    def extract(options, url):
        info = original(options, url)
        info.update(title='示例二', uploader='另一作者', thumbnail=url.rsplit('/', 1)[0] + '/cover.png')
        return info
""")
        item, = c.parse(s.url('clip.mp4'))
        self.assertEqual((item['title'], item['author']), ('示例二', '另一作者'))
        self.assertTrue(item['hasCover'])
        self.assertNotIn(cover.name, str(item))
        for value in (event['data'], None):
            rid = c.send(request['method'], resultId=item['resultId'])
            self.assertEqual(c.receive(), dict(sample['reply'], id=rid))
            self.assertEqual(c.receive(), dict(event, id=rid, resultId=item['resultId'], data=value))
            cover.write_bytes(bytes(2**20))

    def test_timeout_frees_parser_and_discards_late_result(self):
        import time
        c = self.client
        s = c.samples()
        release = c.home / 'release'
        late_done = c.home / 'late_done'
        self.extractor(f"""
    import __main__, os, threading, time
    entered = threading.Event()
    late_ok = False
    real_parse_items = __main__.parse_items
    def tracked_parse_items(core, url, rid, events, slots, *, access_revision=None, list_limit=None):
        assert access_revision is None and list_limit is None
        if 'other.mp4' not in url:
            return real_parse_items(core, url, rid, events, slots)
        class SignalTimer:
            def __init__(self, interval, callback, args=()):
                assert interval == __main__.PARSE_TIMEOUT == 90
                self.callback = callback
                self.args = args
                self.cancelled = False
            def start(self):
                def run():
                    if entered.wait(5) and not self.cancelled:
                        self.callback(*self.args)
                threading.Thread(target=run, daemon=True).start()
            def cancel(self):
                self.cancelled = True
        try:
            return real_parse_items(core, url, rid, events, slots, timer_factory=SignalTimer)
        finally:
            if late_ok:
                open({str(late_done)!r}, 'xb').close()
    __main__.parse_items = tracked_parse_items
    def extract(options, url):
        nonlocal late_ok
        if 'other.mp4' in url:
            entered.set()
            deadline = time.monotonic() + 5
            while not os.path.exists({str(release)!r}) and time.monotonic() < deadline:
                time.sleep(0.01)
            result = original(options, url)
            late_ok = bool(result)
            return result
        return original(options, url)
""")
        rid = c.send('parse', url=s.url('other.mp4'))
        self.assertTrue(c.receive()['result']['accepted'])
        self.assertEqual(c.receive(), dict(id=rid, event='parse_end', count=0, code='timeout'))
        item, = c.parse(s.url('clip.mp4'))
        release.touch()
        deadline = time.monotonic() + 5
        while not late_done.exists():
            self.assertLess(time.monotonic(), deadline, 'timed-out parser did not finish unwinding')
            time.sleep(0.01)
        rid = c.send('release', resultId=item['resultId'])
        self.assertEqual(c.receive(), dict(id=rid, result=True))

    def test_slow_transfer_reports_rate_and_verification(self):
        c = self.client
        s = c.samples()
        item, = c.parse(s.url('slow.mp4'))
        task = c.download(item, c.home)
        self.assertTrue(s.started.wait(5))
        stages = set()
        rates = []
        s.release.set()
        while True:
            event = c.receive()
            self.assertEqual(event['taskId'], task)
            if event['status'] != 'progress':
                self.assertEqual(event['status'], 'delivered')
                break
            stages.add(event.get('stage'))
            if event.get('speed') and event.get('eta') is not None:
                rates.append(event)
        self.assertIn('verifying', stages)
        verified = SAMPLES['downloadVerified']['events'][-1]
        self.assertEqual(event['status'], verified['status'])
        self.assertEqual(base64.b64decode(event['sha256'], validate=True),
                         hashlib.sha256((s.root / 'slow.mp4').read_bytes()).digest())
        stamp = Path(event['path']).stat()
        self.assertEqual(set(event['identity']), set(verified['identity']))
        self.assertEqual(event['identity'], dict(device=stamp.st_dev, inode=stamp.st_ino, size=stamp.st_size,
                                                modified=stamp.st_mtime_ns, changed=stamp.st_ctime_ns))
        self.assertIn('downloading', stages)
        self.assertTrue(rates)
        rate = rates[0]
        self.assertGreater(rate['downloaded'], 0)
        self.assertEqual(rate['total'], (s.root / 'slow.mp4').stat().st_size)
        self.assertAlmostEqual(rate['eta'], (rate['total'] - rate['downloaded']) / rate['speed'], delta=1)

    def test_resolve_does_not_truncate_authority(self):
        c = self.client
        for text in ('https://synthetic.invalid:中文@media.invalid/path',
                     '示例 https://example.invalid：中文@media.invalid/path'):
            rid = c.send('resolve', text=text)
            self.assertEqual(c.receive(), dict(id=rid, error=dict(code='unsupported_url')))
        rid = c.send('resolve', text='https://example.invalid/音乐.mp4')
        self.assertEqual(c.receive(), dict(id=rid, result=dict(url='https://example.invalid/%E9%9F%B3%E4%B9%90.mp4')))

    def test_unspaced_links_in_share_are_not_forwarded(self):
        c = self.client
        rid = c.send('resolve', text='分享https://first.invalid/x以及https://second.invalid/y两个视频')
        self.assertEqual(c.receive(), dict(id=rid, error=dict(code='multiple_links')))

    def test_punctuation_separates_links_but_not_nested_parameters(self):
        c = self.client
        first = 'https://first.invalid/video'
        second = 'https://second.invalid/watch?token=example'
        for separator in (',', ';', '，', '；', '、'):
            with self.subTest(separator=separator):
                rid = c.send('resolve', text='分享 ' + first + separator + second)
                self.assertEqual(c.receive(), dict(id=rid, error=dict(code='multiple_links')))
                rid = c.send('resolve', text=first + separator + first)
                self.assertEqual(c.receive(), dict(id=rid, result=dict(url=first)))
        nested = first + '?list=a,b;c&next=' + second
        rid = c.send('resolve', text='分享 ' + nested)
        self.assertEqual(c.receive(), dict(id=rid, result=dict(url=nested)))

    def test_share_preserves_unicode_paths(self):
        c = self.client
        link = 'https://first.invalid/音乐.mp4'
        target = 'https://first.invalid/%E9%9F%B3%E4%B9%90.mp4'
        for text in ('分享 ' + link + ' 请看', link + '。', '【' + link + '】', link + ';' + link):
            with self.subTest(text=text):
                rid = c.send('resolve', text=text)
                self.assertEqual(c.receive(), dict(id=rid, result=dict(url=target)))

    def test_directory_replaced_before_acceptance(self):
        c = self.client
        item, = c.parse(c.samples().url('clip.mp4'))
        folder = c.home / 'chosen'
        folder.mkdir()
        selected = folder.stat()
        folder.rename(c.home / 'moved')
        folder.mkdir()
        for expected in (selected, folder.stat()):
            rid = c.send('download', formatId=item['formats'][0]['formatId'], resultId=item['resultId'],
                         directory=str(folder), directoryDevice=str(expected.st_dev), directoryInode=str(expected.st_ino))
            if expected == selected:
                self.assertEqual(c.receive(), dict(id=rid, error=dict(code='unsafe_destination')))
                self.assertFalse(list(folder.iterdir()))
            else:
                self.assertEqual(c.completed(c.receive()['result']['taskId']).parent, folder)
        self.assertFalse(list((c.home / 'moved').iterdir()))
