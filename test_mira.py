import unittest,subprocess,json
from unittest.mock import patch
import direct as d
class Mira(unittest.TestCase):
    def setUp(self):
        self.groups={'AGE':[{1:'a',2:'b'},{1:'c'}],'DM84':[{2:'d'}]}
        for fn,value in [('subject',dict(id=1,name='demo')),('routes',self.groups),('queue',None),('played',None),('auto_save',None)]:
            p=patch.object(d,fn,return_value=value)
            setattr(self,fn,p.start())
            self.addCleanup(p.stop)
        d.resolve.cache_clear()
        self.addCleanup(d.resolve.cache_clear)
    def tearDown(self):
        for m in (self.queue,self.played,self.auto_save):m.assert_not_called()
    def test_groups(self):
        data=d.mira_detail(1)
        self.assertNotIn('mira_lines',d.response('ids=1')['list'][0])
        subprocess.run(['node','test.js'],input=json.dumps(data).encode(),check=True)
    def test_select(self):
        with patch.object(d,'probe',side_effect=[ValueError(),('good',b'avc1')]) as probe:
            self.assertEqual(d.mira_target(1,1,d.mira_key('AGE'),0),'good')
            self.assertEqual([c.args[:2] for c in probe.call_args_list],[('AGE','a'),('AGE','c')])
    def test_fail_closed(self):
        with patch.object(d,'probe',side_effect=ValueError()) as probe:
            for k in ('DM84','unknown'):
                with self.assertRaises(LookupError):d.mira_target(1,1,d.mira_key(k),0)
            probe.assert_not_called()
            with self.assertRaises(LookupError):d.mira_target(1,2,d.mira_key('DM84'),0)
            self.assertEqual(probe.call_count,1)
