"""Window requests through the real Swift client, Python adapter and local media."""
import unittest

from macos import test_media_cli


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
        engine = root / 'macos/media_engine.py'
        setup = """
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macos.media_core import MediaCore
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
        info.update(title='示例一', duration=2, uploader='测试作者')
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
