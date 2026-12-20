import unittest,threading,http.client
from unittest.mock import patch
import direct as d
from io import BytesIO
ip='192.0.2.55'
class Sample(BytesIO):
    status=206
    def __init__(self):
        super().__init__(b'a'*2048)
        self.headers={'Content-Range':'bytes 100-2147/20000000','Content-Length':'2048'}
class Modes(unittest.TestCase):
    def setUp(self):
        d.setup('test',dict(op='configure',mode='off',confirm=True))
        self.a=d.setup('test',dict(op='configure',mode='watch',confirm=True))
    def test_television(self):
        for ua in ['CineChase/1.0','AppleCoreMedia/1.0 (AppleTV; U; CPU OS 17)','tvOS 18']:
            self.assertTrue(d.television(ua))
        for ua in ['','AppleCoreMedia/1.0 (iPhone)','Mozilla/5.0','curl','Macintosh','CineChase/1 iPad']:
            self.assertFalse(d.television(ua))
        d.setup('test',dict(op='configure',mode='off',confirm=True))
        self.assertFalse(d.enabled())
    def test_watch(self):
        with patch.object(d,'api',return_value={'items':[{'type':1,'bangumiId':3},{'type':2,'bangumiId':4}]}):
            self.assertTrue(d.watching(3))
            self.assertFalse(d.watching(4))
        with patch.object(d,'api',side_effect=TimeoutError):
            self.assertFalse(d.watching(3))
    def test_prefetch(self):
        with patch.object(d.auto_pool,'submit') as mock:
            for a,b,t in [(0,2,0),(0,6,2),(0,6,14),(0,6,15)]:
                d.record(ip,42,1,a*d.MIB,b*d.MIB,20*d.MIB,t)
            mock.assert_not_called()
            for t in [17,18,30]:
                d.record(ip,42,1,6*d.MIB,9*d.MIB,20*d.MIB,t)
            mock.assert_called_once_with(d.auto_save,ip,42,1)
    def test_auto(self):
        with patch.object(d,'watching',return_value=False) as watch,patch.object(d,'match_episode',return_value=('example','100-2-1')),patch.object(d,'queue',return_value={'tasks':{}}) as q:
            d.auto_save(ip,42,1)
            q.assert_not_called()
            watch.return_value=True
            d.auto_save(ip,42,1)
            q.assert_called_with('test','100-2-1')
            q.reset_mock()
            q.return_value={'tasks':{'100-1':'已保存'}}
            d.auto_save(ip,42,1)
            q.assert_called_once_with('test')
    def test_range(self):
        with d.Server(('127.0.0.1',0),d.Handler) as srv,patch.object(d,'resolve',return_value=d.LAN+'/proxy/example'),patch.object(d,'enabled',return_value=True),patch.object(d,'watching',return_value=True),patch.object(d,'build_opener') as op,patch.object(d,'record') as meter:
            op.return_value.open.return_value=Sample()
            t=threading.Thread(target=srv.handle_request,daemon=True);t.start()
            conn=http.client.HTTPConnection(*srv.server_address,timeout=4)
            conn.request('GET','/play/42/1.mp4',headers={'Range':'bytes=100-2147','User-Agent':'AppleTV'})
            res=conn.getresponse()
            self.assertEqual(res.status,206)
            self.assertEqual(res.getheader('Content-Range'),'bytes 100-2147/20000000')
            self.assertEqual(res.read(),b'a'*2048)
            conn.close();t.join()
            meter.assert_not_called()
