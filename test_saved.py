import unittest, threading, tempfile, subprocess, http.client
from pathlib import Path
from unittest.mock import patch
import direct as d, vod
class Saved(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.token='29255-2-1'
  for mod,k,v in [(d,'follow_cache',{15:(100,[self.token])}),(vod,'ROOT',Path(tmp.name))]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
  self.path=vod.location(self.token,True)
  self.data=b'0000ftyp'+bytes(range(256))*5000
  self.path.write_bytes(self.data)
 def test_invalid(self):
  self.assertIsNone(d.saved_link(15,2))
  self.path.write_bytes(b'0000ftyp')
  self.assertIsNone(d.saved_link(15,1))
  self.path.write_bytes(bytes(len(self.data)))
  self.assertIsNone(d.saved_link(15,1))
  self.path.unlink()
  self.assertIsNone(d.saved_link(15,1))
  dst=vod.ROOT/'other'
  dst.write_bytes(self.data)
  self.path.symlink_to(dst)
  self.assertIsNone(d.saved_link(15,1))
  self.path.unlink()
  self.path.write_bytes(self.data)
  self.path.parent.rename(vod.ROOT/'moved')
  self.path.parent.symlink_to(vod.ROOT/'moved')
  self.assertIsNone(d.saved_link(15,1))
 def test_other(self):
  with patch.object(d,'subject',return_value={'name':vod.series['29255']}),patch.object(d,'routes',return_value={'7sefun':[{1:'/vodplay/29255-2-1.html'}]}) as routes:
   self.assertTrue(d.saved_link(20,1))
   routes.return_value['7sefun'].append({1:'/vodplay/29256-1-1.html'})
   self.assertIsNone(d.saved_link(20,1))
 def test_http(self):
  ip='127.0.0.1'
  with patch.object(d,'resolve',return_value=d.LAN+'/proxy/test') as online,patch.object(d,'queue') as queue,d.Server((ip,0),d.Handler) as server:
   threading.Thread(target=server.serve_forever,daemon=True).start()
   try:
    def get(path,method='GET',**headers):
     c=http.client.HTTPConnection(ip,server.server_port,timeout=5)
     c.request(method,path,headers={'Host':'192.0.2.10:8336',**headers})
     r=c.getresponse()
     data=r.read()
     c.close()
     return r.status,r.headers,data
    url='/play/15/1.mp4'
    h={'X-Mira-Local':'v1'}
    link=get(url,'HEAD',**h)[1]['Location']
    self.assertTrue(link.startswith(d.BASE+'/mira/local/'))
    path=link[len(d.BASE):]
    self.assertEqual(get(path)[2],self.data)
    self.assertEqual(get(path,'HEAD')[1]['Content-Length'],str(len(self.data)))
    for rg,slice_ in [('0-1',slice(2)),('500-',slice(500,None)),('-100',slice(-100,None)),('1234-2048',slice(1234,2049))]:
     status,headers,data=get(path,Range='bytes='+rg)
     self.assertEqual(status,206)
     self.assertEqual(data,self.data[slice_])
    for rg in ['-0','2-1','9999999-','1-2,4-5']:
     self.assertEqual(get(path,Range='bytes='+rg)[0],416)
    online.assert_not_called()
    self.assertEqual(get(url,'HEAD')[1]['Location'],online.return_value)
    subprocess.run(['node','--require','./local-only.cjs','saved.js',str(server.server_port)],check=True,timeout=12)
    self.path.unlink()
    self.assertEqual(get(path)[0],404)
    self.assertEqual(get(url,'HEAD',**h)[1]['Location'],online.return_value)
    queue.assert_not_called()
   finally:server.shutdown()
 def test_outage(self):
  with patch.object(d,'following',{15:'示例'}),patch.object(d,'subject',side_effect=OSError):
   item=d.local_detail(15)['list'][0]
   self.assertEqual(item['vod_play_url'],'第01集$'+d.BASE+'/play/15/1.mp4')
   self.assertTrue(d.saved_link(15,1))
   self.path.unlink()
   with self.assertRaises(LookupError):d.local_detail(15)
