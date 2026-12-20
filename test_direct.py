import direct as d
import unittest
from unittest.mock import patch
class Test(unittest.TestCase):
    def test_episodes(self):
        def eps(*labels):
            return d.road([dict(name=x,src=x) for x in labels])
        self.assertEqual(sorted(eps('第02集完结','SP','第01集','第1.5集')), [1,2])
        self.assertFalse(eps('01','第1集'))
    def test_seasons(self):
        with patch.object(d,'api',return_value={'items':[dict(name='迷宫饭 第二季',src='2')]}):
            self.assertEqual(d.find('test','迷宫饭'),[])
        with patch.object(d,'api',return_value={'items':[dict(name='迷宫饭',src=x) for x in ('a','b')]}):
            self.assertEqual(d.find('test','迷宫饭'),[])
    def test_one(self):
        with patch.object(d,'listing',return_value=[dict(name='a'),dict(name='b')]),patch.object(d,'find',side_effect=lambda p,n: [{1:'a',2:'b'}] if p=='a' else []):
            self.assertEqual(list(d.discover(1,'sample',1)),['a'])
    def test_many(self):
        with patch.object(d,'routes',return_value={s:[dict.fromkeys(range(1,25))] for s in 'abc'}):
            x=d.row(dict(id=1,name='sample'),1,True)
            self.assertEqual(len(x['vod_play_url'].split('#')),24)
            self.assertNotIn('$$$',x['vod_play_url'])
if __name__=='__main__':
    unittest.main()
