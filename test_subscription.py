import unittest,tempfile,threading,subprocess,time,json,http.client
from unittest.mock import patch
from pathlib import Path
import direct as d
import vod
I=395378
ip='127.0.0.1'
def detail(i):
 return {'list':[dict(vod_id=i,vod_name='迷宫饭',vod_play_from='自动选源',vod_play_url='第01集$'+d.BASE+'/play/395378/1.mp4')]}
class Subscription(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  for mod,k,v in [(d,'storage',tmp.name),(d,'follow_ready',False),(d,'following',{}),(d,'tickets',d.OrderedDict()),(d,'follow_cache',{}),(d,'follow_due',{}),(d,'follow_notes',{}),(d,'follow_fail',{}),(d,'policy',{'key':'test'}),(vod,'ROOT',Path(tmp.name)),(vod,'active',set()),(vod,'pending',{})]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
  d.load_follows()
 def menu(self):
  row=detail(I)['list'][0]
  d.follow_menu(row,ip)
  return row['follow']['id']
 def test_permissions(self):
  key=self.menu()
  self.assertFalse(d.change_follow('wrong',key))
  self.assertFalse(d.change_follow(ip,key.replace('start','stop')))
  self.assertFalse(d.change_follow(ip,'follow-preview/395378'))
  with patch.object(d.time,'monotonic',return_value=time.monotonic()+2000):
   self.assertFalse(d.change_follow(ip,key))
  self.assertFalse(d.following)
 def test_restart_cancel(self):
  first=self.menu()
  stale=self.menu()
  self.assertTrue(d.change_follow(ip,first))
  self.assertFalse(d.change_follow(ip,first))
  self.assertFalse(d.change_follow(ip,stale))
  d.following.clear();d.load_follows()
  self.assertIn(I,d.following)
  self.assertEqual((d.private_dir()/'subscriptions.json').stat().st_mode&0o777,0o600)
  self.assertTrue(d.change_follow(ip,self.menu()))
  d.load_follows()
  self.assertFalse(d.following)
  self.assertFalse(d.change_follow(ip,first))
 def test_backfill_and_update(self):
  tokens=[f'29255-2-{n}' for n in range(1,25)]
  old=vod.location(tokens[0],True);old.write_bytes(b'existing')
  with patch.object(d,'verified_tokens',return_value=tokens),patch.object(vod,'authorized',return_value=True),patch.object(vod.jobs,'submit') as submit:
   d.follow_one(I)
   submit.assert_not_called()
   d.change_follow(ip,self.menu())
   for token in tokens[1:]:
    d.follow_one(I)
    d.follow_one(I)
    self.assertEqual(vod.active,{token})
    vod.location(token,True).touch()
    vod.active.clear()
   d.follow_one(I)
   self.assertEqual(submit.call_count,23)
   self.assertEqual(old.read_bytes(),b'existing')
   tokens.append('29255-2-25');d.follow_cache.clear()
   d.follow_one(I)
   self.assertEqual(vod.active,{'29255-2-25'})
   d.change_follow(ip,self.menu())
   vod.active.clear()
   tokens.append('29255-2-26')
   d.follow_one(I)
   self.assertEqual(submit.call_count,24)
 def test_cancel_during_lookup(self):
  d.change_follow(ip,self.menu())
  def cancel(*a):
   d.change_follow(ip,self.menu())
   return ['29255-2-2']
  with patch.object(d,'verified_tokens',side_effect=cancel),patch.object(d,'queue') as q:
   d.follow_one(I)
   q.assert_not_called()
 def test_real_http_script(self):
  with patch.object(d,'mira_detail',side_effect=detail),patch.object(d,'queue') as q,d.Server((ip,0),d.Handler) as server:
   threading.Thread(target=server.serve_forever,daemon=True).start()
   try:
    c=http.client.HTTPConnection(ip,server.server_port,timeout=5)
    c.request('POST','/mira/follow',b'{}',headers={'Origin':'https://invalid.example','Host':'192.0.2.10:8336','Content-Type':'application/json','X-Mira-Action':'follow-v1'})
    self.assertEqual(c.getresponse().status,403);c.close()
    subprocess.run(['node','--require','./local-only.cjs','subscription.js',str(server.server_port)],check=True,timeout=12)
    self.assertFalse(d.following)
    q.assert_not_called()
   finally:server.shutdown()
