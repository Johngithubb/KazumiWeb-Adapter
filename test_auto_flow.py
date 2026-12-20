"""Exercise the real playback meter, scheduler, worker and disk journal in isolation."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from contextlib import ExitStack
from collections import OrderedDict
import direct as d
import vod

class AutoFlow(unittest.TestCase):
    def test_complete_and_replay(self):
        payload=b'0000ftyp'+bytes(8*d.MIB-8)
        token='29255-2-1'
        class Video(io.BytesIO):
            status=200
            headers={'Content-Length':str(len(payload)), 'Content-Type':'video/mp4'}
        with ExitStack() as stack:
            def replace(obj,attr,val):
                return stack.enter_context(patch.object(obj,attr,val))
            folder=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            replace(vod,'ROOT',folder)
            replace(vod,'pending',{})
            replace(vod,'active',set())
            replace(vod,'authorized',lambda key:key=='fixture')
            replace(vod,'roads',lambda *a:['第01集$'+vod.PUBLIC+'/stream/'+token+'.mp4'])
            source=replace(vod,'open_media',Mock(side_effect=lambda *a:Video(payload)))
            replace(d,'policy',{'key':'fixture'})
            replace(d,'traffic',OrderedDict())
            replace(d,'notices',OrderedDict())
            replace(d,'api',lambda *a,**kw:{'items':[{'bangumiId':42,'type':1}]})
            replace(d,'match_episode',lambda i,n:('fixture',token))
            opener=Mock()
            opener.open.side_effect=lambda *a,**kw:Video(payload)
            replace(d,'build_opener',lambda *a:opener)
            def play(ip,agent):
                h=Mock(client_address=(ip,9999),headers={'User-Agent':agent})
                h.wfile=io.BytesIO()
                ticks=iter(range(64))
                with patch.object(d,'time',Mock(monotonic=lambda:next(ticks))):
                    d.serve_media(h,d.LAN+'/proxy/test',42,1,meter=True)
                d.auto_pool.submit(lambda:None).result(10)
                vod.jobs.submit(lambda:None).result(10)
                return h
            play('192.0.2.7','iPhone').send.assert_called_once()
            source.assert_not_called()
            self.assertEqual(play('192.0.2.8','AppleTV').wfile.getvalue(),payload)
            file=vod.location(token)
            self.assertEqual(file.read_bytes(),payload)
            self.assertEqual((folder/'.kazumi-queue.json').read_text(),'[]')
            self.assertFalse(list(folder.rglob('*.part')))
            vod.pending.clear()
            vod.restore()
            play('192.0.2.9','CineChase')
            self.assertEqual(source.call_count,1)
            self.assertIn('已保存或已在队列',d.notices[42,1])
