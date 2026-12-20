import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import direct as d
import vod

class Progress(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.tokens=['29255-2-1','29255-2-2']
  for mod,k,v in [(d,'following',{15:'示例'}),(d,'follow_cache',{15:(100,self.tokens)}),(d,'follow_notes',{15:'下载第2集'}),(d,'policy',{'key':'test'}),(vod,'ROOT',Path(tmp.name)),(vod,'active',set()),(vod,'pending',{})]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
 def test_files(self):
  a,b=self.tokens
  vod.pending[vod.tagof(a)]='已保存'
  self.assertTrue(d.progress_for(15).startswith('0/2'))
  vod.location(a,True).write_bytes(b'video')
  vod.active.add(b)
  vod.pending[vod.tagof(b)]='下载中 82% · 378.3 / 459.8 MB'
  self.assertEqual(d.follow_page(1)['list'][0]['vod_remarks'],'1/2 · 82%')
  vod.active.clear()
  self.assertEqual(d.progress_for(15),'1/2 · 等待下一集')
  vod.location(b,True).write_bytes(b'video')
  self.assertEqual(d.progress_for(15),'2/2 · 已存齐')
 def test_pages(self):
  d.following.update({i:str(i) for i in range(20,44)})
  self.assertEqual(len(d.follow_page(1)['list']),24)
  self.assertEqual(d.follow_page(2)['list'][0]['vod_id'],'15')
  self.assertFalse(d.follow_page(3)['list'])
  d.policy['key']=''
  self.assertEqual(d.progress_for(15),'已暂停')
  d.following.clear()
  self.assertEqual(d.progress_for(15),'')
 def test_warm(self):
  d.follow_cache.clear()
  with patch.object(d,'verified_tokens',return_value=self.tokens),patch.object(d,'queue') as submit:
   d.warm_status()
   submit.assert_not_called()
  self.assertTrue(d.progress_for(15).startswith('0/2'))
 def test_waiting_states(self):
  d.follow_notes.clear()
  vod.active.add('29322-2-1')
  self.assertEqual(d.progress_for(15),'0/2 · 排队中')
  vod.active.add(self.tokens[0])
  vod.pending[vod.tagof(self.tokens[0])]='排队中'
  self.assertEqual(d.progress_for(15),'0/2 · 第1集 排队中')
  vod.active.clear()
  self.assertEqual(d.progress_for(15),'0/2 · 等待下一集')
  d.follow_notes[15]='暂未匹配，稍后重试'
  self.assertEqual(d.progress_for(15),'0/2 · 暂未匹配，稍后重试')
  d.follow_notes.clear()
  d.follow_cache.clear()
  self.assertEqual(d.progress_for(15),'等待核对')
