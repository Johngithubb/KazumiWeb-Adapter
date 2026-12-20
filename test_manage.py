import unittest, tempfile, threading, subprocess
from unittest.mock import patch
from pathlib import Path
from check_flow import Synthetic,payload
import direct as d, vod
ip='127.0.0.1'
token='29255-2-2'
tag='29255-2'
def show(i):
 return dict(list=[dict(vod_id=i,vod_name='迷宫饭',vod_play_url='#'.join(f'第{n:02}集${d.BASE}/play/{i}/{n}.mp4' for n in (1,2)))])
class Manage(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  root=Path(tmp.name)
  for mod,k,v in [(d,'storage',str(root/'private')),(d,'following',{}),(d,'policy',{'key':'fixture'}),(d,'cover_ids',{}),(d,'job_tokens',{}),(d,'action_keys',d.OrderedDict()),(d,'follow_cache',{}),(d,'follow_ready',True),(d,'verified_tokens',lambda i,name:[token]),(d,'local_detail',show),(vod,'ROOT',root),(vod,'pending',{}),(vod,'active',set()),(vod,'authorized',lambda key:key=='fixture'),(vod,'save_job',d.record_job),(vod,'delays',()),(vod,'fetch_episode',lambda t:Synthetic(payload))]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
  self.addCleanup(self.wait)
 def wait(self):vod.jobs.submit(lambda:None).result(5)
 def action(self,n=2):return d.grant(ip,'save',(395378,n,'迷宫饭'))
 def test_offline(self):
  with patch('socket.socket.connect',side_effect=AssertionError):
   with patch.object(vod,'fetch_episode',side_effect=OSError(28,'full')):
    self.assertIn('加入队列',d.perform(ip,self.action()))
    self.wait()
   self.assertIn('空间不足',vod.pending[tag])
   d.job_tokens.clear();vod.pending.clear();d.load_failures()
   self.assertIn('空间不足',d.manage_detail('T'+tag,ip)['list'][0]['vod_content'])
   retry=d.manage_detail('T'+tag,ip)['list'][0]['vod_play_url'].split('$')[1]
   self.assertIn('加入队列',d.perform(ip,retry))
   self.wait()
   self.assertEqual(vod.location(token).read_bytes(),payload)
   self.assertIn('重新进入',d.perform(ip,retry))
   self.assertIn('已保存',d.perform(ip,self.action()))
   vod.pending.clear();vod.restore();d.load_failures()
   self.assertEqual(vod.pending,{tag:'已保存'})
   d.following.clear()
   self.assertEqual(d.manage_page('12',1)['total'],1)
   vod.location(token).unlink()
   self.assertEqual(d.manage_page('12',1)['total'],0)
 def test_guard(self):
  key=self.action()
  self.assertIn('重新进入',d.perform('wrong',key))
  self.assertIn('重新进入',d.perform(ip,key.replace('save','retry')))
  with patch.object(d.time,'monotonic',return_value=d.time.monotonic()+1900):
   self.assertIn('重新进入',d.perform(ip,key))
  self.assertIn('没有匹配',d.perform(ip,self.action(1)))
  d.policy['key']=''
  self.assertIn('关闭',d.perform(ip,self.action()))
  self.assertFalse(vod.pending)
 def test_real_js(self):
  with d.Server((ip,0),d.Handler) as server:
   threading.Thread(target=server.serve_forever,daemon=True).start()
   try:
    subprocess.run(['node','--require','./local-only.cjs','manage_test.js',str(server.server_port)],timeout=10,check=True)
    self.assertEqual(vod.pending,{tag:'已保存'})
    self.assertFalse(d.following)
   finally:server.shutdown()
