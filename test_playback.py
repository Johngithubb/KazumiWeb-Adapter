import unittest
from unittest.mock import patch
import direct as d

class Playback(unittest.TestCase):
    def setUp(self):
        d.resolve.cache_clear()
        d.discover.cache_clear()

    def test_partial(self):
        full=dict.fromkeys(range(1,13),'full')
        partial=dict.fromkeys(range(1,12),'partial')
        with patch.object(d,'listing',return_value=[dict(name='test')]),patch.object(d,'find',return_value=[partial,full]):
            groups=d.discover(99,'test',1)
            self.assertEqual(len(groups['test']),2)
            with patch.object(d,'routes',return_value=groups):
                data=d.row(dict(id=99,name='test'),1,True)
                self.assertEqual(len(data['vod_play_url'].split('#')),12)
                self.assertIn('第12集$',data['vod_play_url'])

    def test_compatibility(self):
        groups={'DM84':[{2:'hevc',12:'last'}],'7sefun':[{2:'other'},{2:'/vodplay/1-2-2.html'}]}
        def probe(key,src,timeout):
            return (src,b'avc1' if key=='7sefun' else b'hev1')
        with patch.object(d,'routes',return_value=groups),patch.object(d,'subject'),patch.object(d,'probe',side_effect=probe):
            self.assertEqual(d.resolve(1,2,1),'/vodplay/1-2-2.html')
            self.assertEqual(d.resolve(1,12,1),'last')
