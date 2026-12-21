"""List protocol tests use no station credentials or external network."""
import threading
import unittest
from unittest.mock import Mock
from macos.engine.video_lists import VideoLists


class VideoListTests(unittest.TestCase):
    def test_cancel_drops_late_success(self):
        started, resume, done = threading.Event(), threading.Event(), threading.Event()
        events = Mock()
        def read(*args, **kwargs):
            started.set()
            self.assertTrue(resume.wait(3))
            done.set()
            return dict(entries=[], source=dict(key='fav:1', label='收藏夹'), sources=[], more=False)
        reader = Mock()
        reader.read.side_effect = read
        lists = VideoLists(None, events, reader_factory=lambda *a: reader)
        lists.start(1, dict(url='https://www.bilibili.com/list/ml1', handle='a'))
        self.assertTrue(started.wait(3))
        lists.stop(release=True)
        resume.set()
        self.assertTrue(done.wait(3))
        self.assertTrue(lists.slots.acquire(timeout=2))
        self.assertTrue(lists.slots.acquire(timeout=2))
        self.assertEqual([m.args[0].get('code') for m in events.update.call_args_list], ['cancelled'])
