import direct as d, unittest
from unittest.mock import patch
class Save(unittest.TestCase):
    def setUp(self):
        d.plays.clear()
    def test_preview(self):
        with patch.object(d,'queue',return_value={'tasks':{}}) as q,patch.object(d,'match_episode',return_value=('X','1-2-2')):
            d.played(1,2)
            self.assertFalse(q.called)
            self.assertEqual(d.action('key',dict(op='check',id=1,n=2))['token'],'1-2-2')
            q.assert_called_once_with('key')
    def test_wrong(self):
        with patch.object(d,'queue',return_value={'tasks':{}}) as q,patch.object(d,'match_episode',return_value=('X','1-2-2')):
            for token,confirm in [('1-2-1',True),('1-2-2',False)]:
                with self.assertRaises(LookupError):
                    d.action('key',dict(op='save',id=1,n=2,name='X',token=token,confirm=confirm))
            self.assertTrue(all(len(c.args)==1 for c in q.call_args_list))
    def test_duplicate(self):
        with patch.object(d,'queue',side_effect=[{'tasks':{'1-2':'已保存'}},{'1-2':'已保存'}]),patch.object(d,'match_episode',return_value=('X','1-2-2')):
            self.assertEqual(d.action('key',dict(op='save',id=1,n=2,name='X',token='1-2-2',confirm=True))['status'],'已保存')
