import json
import os
import shutil
import sys
import tempfile
import unittest
test = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(test, '..', 'plugin'))
from utils import ChannelDelayStore  # noqa: E402

CHANNEL = '1:0:19:283D:3FB:1:C00000:0:0:0:'


class TestChannelDelayStore(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, 'sub', 'subsdvbdelay.json')

    def tearDown(self):
        shutil.rmtree(self.tmpdir)

    def test_event_and_channel(self):
        store = ChannelDelayStore(self.path)
        self.assertEqual(store.get(CHANNEL, 'Movie'), (None, False))
        self.assertTrue(store.set(CHANNEL, 'Movie', -4500.7, 25.0))
        self.assertTrue(os.path.isfile(self.path))  # folder created
        entry, ofEvent = store.get(CHANNEL, 'Movie')
        self.assertTrue(ofEvent)
        self.assertEqual((entry['delay'], entry['fps']), (-4500, 25.0))
        # another event of the channel falls back to the last saved delay of the channel
        entry, ofEvent = ChannelDelayStore(self.path).get(CHANNEL, 'Other movie')
        self.assertFalse(ofEvent)
        self.assertEqual(entry['delay'], -4500)
        store.set(CHANNEL, 'Other movie', 120000)
        self.assertEqual(store.get(CHANNEL, 'Movie')[0]['delay'], -4500)
        self.assertEqual(store.get(CHANNEL, None)[0]['delay'], 120000)
        self.assertEqual(store.get(None, 'Movie'), (None, False))
        self.assertFalse(store.set(None, 'Movie', 1))

    def test_event_name_changes(self):
        store = ChannelDelayStore(self.path)
        store.set(CHANNEL, 'Watzmann ermittelt', -1328)
        # the EPG adds the episode number later
        entry, ofEvent = store.get(CHANNEL, 'Watzmann ermittelt (29)')
        self.assertTrue(ofEvent)
        self.assertEqual(entry['delay'], -1328)
        self.assertTrue(store.get(CHANNEL, 'WATZMANN ERMITTELT ')[1])
        # an entry saved with the raw name is found and replaced
        data = store._load()
        data[CHANNEL]['events'] = {'Tatort (Wh.)': {'delay': 5, 'fps': None, 'time': 1}}
        with open(self.path, 'w') as f:
            json.dump(data, f)
        self.assertEqual(store.get(CHANNEL, 'Tatort')[0]['delay'], 5)
        store.set(CHANNEL, 'Tatort (12)', 7)
        self.assertEqual(list(store._load()[CHANNEL]['events']), ['tatort'])
        self.assertFalse(store.get(CHANNEL, 'Other')[1])

    def test_edit_and_remove(self):
        store = ChannelDelayStore(self.path)
        self.assertFalse(store.edit(CHANNEL, None, 1))
        self.assertFalse(store.remove(CHANNEL))
        store.set(CHANNEL, 'Tatort', 100, 25.0)
        store.set(CHANNEL, 'Movie', 200)
        # the event entry only, the channel entry stays
        self.assertTrue(store.edit(CHANNEL, 'Tatort (3)', -50.6))
        self.assertEqual(store.get(CHANNEL, 'Tatort')[0]['delay'], -50)
        self.assertEqual(store.get(CHANNEL, 'Tatort')[0]['fps'], 25.0)
        self.assertEqual(store.get(CHANNEL)[0]['delay'], 200)
        self.assertTrue(store.edit(CHANNEL, None, 300))
        self.assertEqual(store.get(CHANNEL, 'Movie')[0]['delay'], 200)
        self.assertEqual(store.get(CHANNEL, 'Other')[0]['delay'], 300)
        self.assertFalse(store.edit(CHANNEL, 'Other', 1))
        self.assertFalse(store.remove(CHANNEL, 'Other'))
        self.assertTrue(store.remove(CHANNEL, 'TATORT'))
        self.assertEqual(sorted(store.entries()[CHANNEL]['events']), ['movie'])
        self.assertTrue(store.remove(CHANNEL))
        self.assertEqual(store.entries(), {})

    def test_limits(self):
        store = ChannelDelayStore(self.path, channelLimit=2, eventLimit=2)
        for i, name in enumerate(('a', 'b', 'c')):
            store.set(CHANNEL, name, i)
        events = store._load()[CHANNEL]['events']
        self.assertEqual(len(events), 2)
        for i in range(3):
            store.set('channel%d' % i, None, i)
        self.assertEqual(len(store._load()), 2)

    def test_broken_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:
            f.write('{broken')
        store = ChannelDelayStore(self.path)
        self.assertEqual(store.get(CHANNEL), (None, False))
        self.assertTrue(store.set(CHANNEL, 'Movie', 1000))
        self.assertEqual(store.get(CHANNEL, 'Movie')[0]['delay'], 1000)


if __name__ == '__main__':
    unittest.main()
