import unittest,threading,tempfile,io,json
from unittest.mock import patch
from pathlib import Path
from urllib.request import build_opener,ProxyHandler
from urllib.error import HTTPError
import direct as d,vod
class Unified(unittest.TestCase):
    def test_shared(self):
        self.assertIs(vod,d.vod)
        with self.assertRaises(HTTPError) as exc:d.queue('bad')
        exc.exception.close()
        self.assertEqual(exc.exception.code,403)
        with patch.object(vod,'authorized',return_value=True),patch.dict(vod.pending,{'29255-1':'已保存'}):
            self.assertEqual(d.queue('test')['tasks']['29255-1'],'已保存')
    def test_one_queue(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(vod,'ROOT',Path(tmp)),patch.dict(vod.pending,{},clear=True),patch.object(vod,'active',set()),patch.object(vod,'authorized',return_value=True),patch.object(vod.jobs,'submit') as submit:
            d.queue('test','29255-2-1')
            vod.queue_command('test','29255-1-1')
            self.assertEqual(submit.call_count,1)
            self.assertEqual(json.loads((Path(tmp)/'.kazumi-queue.json').read_text()),['29255-2-1'])
    def test_local_stream(self):
        class Media(io.BytesIO):
            status=200
            headers={'Content-Length':'2000000'}
        with tempfile.TemporaryDirectory() as tmp,patch.object(vod,'ROOT',Path(tmp)),patch.dict(vod.pending,{},clear=True),patch.object(vod,'active',{'29255-2-1'}),patch.object(vod,'roads',return_value=['第01集$http://localhost/stream/29255-2-1.mp4']),patch.object(vod,'open_media',return_value=Media(b'0000ftyp'+bytes(1999992))):
            vod.save_job('29255-2-1','29255-1')
            self.assertEqual(vod.location('29255-2-1').stat().st_size,2000000)
            vod.pending.clear()
            vod.restore()
            self.assertEqual(vod.pending['29255-1'],'已保存')
    def test_endpoints(self):
        with d.Server(('127.0.0.1',0),d.Handler) as srv:
            def request(path):
                threading.Thread(target=srv.handle_request,daemon=True).start()
                return build_opener(ProxyHandler({})).open('http://127.0.0.1:'+str(srv.server_port)+path,timeout=4)
            with request('/healthz') as r:
                self.assertEqual(json.load(r)['ports'],[8336])
            for path in ('/v5','/save','/v13'):
                with self.assertRaises(HTTPError) as exc:request(path)
                exc.exception.close()
                self.assertEqual(exc.exception.code,404)

    def test_single_port(self):
        import re
        config=Path(__file__).with_name('docker-compose.yml').read_text()
        self.assertEqual(re.findall(r':(\d+):(\d+)/tcp',config),[('8336','8336')])
        self.assertFalse(hasattr(vod,'Handler'))
