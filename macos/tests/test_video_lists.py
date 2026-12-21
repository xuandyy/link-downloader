"""List protocol tests use no station credentials or external network."""
import threading
import unittest
from unittest.mock import Mock
from macos.engine.media_lists import VideoLists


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

    def test_page_only_advances_after_client_commits(self):
        events, reader = Mock(), Mock()
        end = threading.Event()
        events.update.side_effect = lambda m: end.set() if m['event'] == 'list_end' else None
        reader.read.side_effect = lambda *args, **kw: dict(
            source=dict(key='up:1', label='投稿'), entries=[dict(url='a')], more=True)
        lists = VideoLists(None, events, reader_factory=lambda *args: reader)
        params = dict(url='https://space.bilibili.com/1', handle='a')
        lists.start(1, params)
        self.assertTrue(end.wait(3))
        lists.stop()
        end.clear()
        lists.start(2, params)
        self.assertTrue(end.wait(3))
        lists.confirm(2)
        end.clear()
        lists.start(3, dict(params, key='up:1'))
        self.assertTrue(end.wait(3))
        self.assertEqual([call.args[1] for call in reader.read.call_args_list], [1, 1, 2])
        self.assertEqual(reader.read.call_args.args[2], {'a'})

    def test_multi_result_overflow_keeps_existing_slots(self):
        from macos.engine.media_engine import parse_items
        core, events = Mock(), Mock()
        core.parse.return_value = [(dict(resultId=str(i)), None, {}) for i in range(2)]
        parse_items(core, 'url', 1, events, Mock(), list_limit=1)
        core.retain.assert_not_called()
        events.update.assert_called_once_with(dict(id=1, event='parse_end', count=0, code='list_capacity'))

    def test_directory_can_open_after_initial_denial(self):
        events, reader = Mock(), Mock()
        end = threading.Event()
        events.update.side_effect = lambda m: end.set() if m['event'] == 'list_end' else None
        reader.read.return_value = dict(entries=[], sources=[dict(key='up:1', label='投稿')], note='')
        lists = VideoLists(None, events, reader_factory=lambda *args: reader)
        lists.start(1, dict(handle='a', url='https://space.bilibili.com/1', key='@sources'))
        self.assertTrue(end.wait(3))
        self.assertEqual(events.update.call_args.args[0]['sources'][0]['key'], 'up:1')
        lists.confirm(1)
        self.assertEqual(lists.cursors, {})
        from macos.engine.media_core import MediaError
        with self.assertRaisesRegex(MediaError, 'access_expired'):
            lists.start(2, dict(handle='a', url='https://space.bilibili.com/1', key='up:1', accessRevision='new'))

    def test_unconfirmed_replacement_does_not_steal_handle(self):
        events, reader = Mock(), Mock()
        end = threading.Event()
        events.update.side_effect = lambda m: end.set() if m['event'] == 'list_end' else None
        reader.read.side_effect = lambda *a, **k: dict(source={'key': 'up:1'}, entries=[], more=True)
        lists = VideoLists(None, events, reader_factory=lambda *args: reader)
        for rid, handle in enumerate(('first', 'second')):
            end.clear()
            lists.start(rid, dict(handle=handle, url='https://space.bilibili.com/1'))
            self.assertTrue(end.wait(3))
            if rid == 0:
                lists.confirm(rid)
        lists.stop()
        self.assertEqual(lists.handle[0], 'first')
        self.assertEqual(lists.cursors['up:1'][0], 2)
