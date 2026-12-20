import unittest,tempfile,threading
from unittest.mock import patch
from pathlib import Path
from check_flow import Synthetic,payload
import direct as d,vod

class History(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  root=Path(tmp.name)
  self.token='29255-2-1';self.tag='29255-1'
  self.path=root/'private'/'source-29255-1.json'
  for mod,k,v in [(d,'storage',str(root/'private')),(d,'job_tokens',{}),(d,'source_live',{}),(d,'download_plans',{}),(vod,'ROOT',root),(vod,'active',set()),(vod,'pending',{}),(vod,'commit',d.traced_commit),(vod,'connect_media',d.traced_connect),(vod,'fetch_episode',d.next_download),(vod,'delays',(0,0)),(d,'primary_fetch',lambda t:vod.connect_media(t,''))]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
  p=patch('socket.socket.connect',side_effect=AssertionError)
  p.start();self.addCleanup(p.stop)
 def job(self):
  vod.active.add(self.token)
  d.record_job(self.token,self.tag)
  self.assertFalse(vod.active)
  self.assertFalse(d.source_live)
  return d.manage_detail('T'+self.tag,'127.0.0.1')['list'][0]['vod_content']
 def test_cross(self):
  d.download_plans[self.token]=(d.time.monotonic()+120,vod.series['29255'],True,[('AGE','private-url')])
  with patch.object(d,'base_connect',side_effect=TimeoutError('sensitive-payload')),patch.object(d,'open_backup',return_value=Synthetic(payload)):
   result=self.job()
  self.assertIn('已保存 · AGE · 已换源',result)
  self.assertIn('7sefun 连接超时',result)
  self.assertNotIn('private-url',self.path.read_text())
  self.assertNotIn('sensitive-payload',self.path.read_text())
  self.assertEqual(self.path.stat().st_mode&0o777,0o600)
  self.assertEqual(d.manage_page('11',1)['list'][0]['vod_remarks'],'已保存 · AGE')
  vod.location(self.token).write_bytes(b'new')
  self.assertIn('来源未记录',d.source_text(self.tag,'已保存')[1])
 def test_short(self):
  with patch.object(d,'base_connect',side_effect=[Synthetic(payload[:200]),Synthetic(payload)]):
   result=self.job()
  self.assertIn('同站重试',result)
  self.assertIn('传输不完整',result)
 def test_actual_candidate(self):
  with patch.object(d,'primary_fetch',lambda t:vod.connect_media('29255-3-1','')),patch.object(d,'base_connect',return_value=Synthetic(payload)):
   self.assertIn('已保存 · DM84 · 未换源',self.job())
 def test_unavailable(self):
  with patch.object(d,'base_connect',side_effect=TimeoutError):
   result=self.job()
  self.assertIn('连接超时',result)
  self.assertNotIn('已保存',result)
  self.assertNotIn('file',d.source_read(self.tag))
  with patch.object(d,'base_connect',return_value=Synthetic(payload)):
   self.assertIn('同站重试',self.job())
 def test_concurrent_play(self):
  d.begin_source(self.tag)
  try:
   with patch.object(d,'base_connect',return_value=None):
    th=threading.Thread(target=vod.connect_media,args=(self.token,'bytes=0-1'))
    th.start();th.join()
   self.assertFalse(d.source_live[self.tag]['steps'])
  finally:d.finish_source(self.tag)
 def test_no_history(self):
  self.assertIn('来源未记录',d.source_text(self.tag,'已保存')[1])
  with patch.object(d,'base_connect',return_value=Synthetic(payload)),patch.object(d,'source_file',side_effect=PermissionError):
   self.assertIn('已保存',self.job())
  self.assertEqual(vod.location(self.token).stat().st_size,len(payload))
