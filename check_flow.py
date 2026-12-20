"""Offline integration check. No network clients, no LAN, synthetic data only."""
import io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
import direct as d, vod

class Synthetic(io.BytesIO):
    status=200
    headers={'Content-Length':'2000000'}
payload=b'0000ftyp'+bytes(1999992)

class Flow(unittest.TestCase):
    def test_isolated(self):
        with ExitStack() as st:
            def put(module,name,value):st.enter_context(patch.object(module,name,value))
            with patch('socket.socket.connect',side_effect=AssertionError('No network in this test')):
                tmp=Path(st.enter_context(tempfile.TemporaryDirectory()))
                put(d,'storage',str(tmp/'private'))
                put(d,'policy',{'key':'fixture'})
                put(d,'following',{})
                put(d,'follow_ready',False)
                put(d,'tickets',d.OrderedDict())
                for name in ('follow_due','follow_notes','follow_fail','follow_cache'):
                    put(d,name,{})
                put(vod,'authorized',lambda key:key=='fixture')
                put(vod,'ROOT',tmp)
                put(vod,'active',set())
                put(vod,'pending',{})
                put(vod,'fetch_episode',lambda token:Synthetic(payload))
                put(d,'verified_tokens',lambda i,title:['29255-2-1','29255-2-2','29255-2-3'])
                d.load_follows()
                old=vod.location('29255-2-1',True)
                old.write_bytes(b'existing')
                def click(kind):
                    row=dict(vod_id=395378,vod_name='迷宫饭',vod_play_url='fixture')
                    d.follow_menu(row,'127.0.0.1')
                    key=row['follow']['id']
                    self.assertEqual(key.split('/')[2],kind)
                    self.assertTrue(d.change_follow('127.0.0.1',key))
                click('start')
                d.following.clear()
                d.load_follows()
                self.assertEqual(d.following,{395378:'迷宫饭'})
                d.follow_one(395378)
                vod.jobs.submit(lambda:None).result(10)
                self.assertEqual(vod.location('29255-2-2').read_bytes(),payload)
                self.assertEqual(old.read_bytes(),b'existing')
                self.assertFalse(list(tmp.rglob('*.part')))
                self.assertEqual(json.loads((tmp/'.kazumi-queue.json').read_text()),[])
                click('stop')
                d.load_follows()
                d.follow_one(395378)
                self.assertFalse(d.following or vod.active)
                self.assertEqual(len(list(tmp.rglob('*.mp4'))),2)
if __name__=='__main__':unittest.main()
