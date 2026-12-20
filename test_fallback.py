import unittest,tempfile
from pathlib import Path
from unittest.mock import patch,Mock
from check_flow import Synthetic,payload
import direct as d,vod

class Fallback(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.name=vod.series['29255']
  self.a={n:f'https://www.agedm.io/play/123/1/{n}' for n in (1,2)}
  self.b={n:f'https://dm84.top/p/556-1-{n}.html' for n in (1,2)}
  self.groups={'AGE':[self.a],'DM84':[self.b]}
  self.info={'name':self.name,'id':10,'info':'2话 / 2024'}
  for mod,k,v in [(d,'download_plans',d.OrderedDict()),(d,'subject',lambda i:self.info),(d,'routes',lambda x:self.groups),(d,'find',lambda *a:[]),(vod,'ROOT',Path(tmp.name)),(vod,'pending',{}),(vod,'active',set()),(vod,'fetch_episode',d.next_download),(vod,'delays',(0,0))]:
   p=patch.object(mod,k,v);p.start();self.addCleanup(p.stop)
  p=patch('socket.socket.connect',side_effect=AssertionError)
  p.start();self.addCleanup(p.stop)
  self.token='29255-2-2'
  self.tag='29255-2'
 def anchor(self):
  vod.location('29255-2-1',True).write_bytes(b'existing')
  vod.pending['29255-1']='已保存'
 def plan(self):return d.verified_tokens(10,self.name)
 def run_job(self):
  vod.active.add(self.token)
  d.run_download(self.token,self.tag)
  self.assertFalse(vod.active)
  self.assertFalse(list(vod.ROOT.rglob('*.part')))
 def test_missing_primary(self):
  with self.assertRaises(LookupError):self.plan()
  self.anchor()
  self.assertEqual(self.plan(),['29255-2-1',self.token])
  with patch.object(d,'primary_fetch',side_effect=AssertionError),patch.object(d,'open_backup',side_effect=[TimeoutError,Synthetic(payload)]) as backup:
   self.run_job()
   self.assertEqual([c.args for c in backup.call_args_list],[('AGE',self.a[2]),('DM84',self.b[2])])
   self.assertEqual(vod.location(self.token).read_bytes(),payload)
   self.assertEqual(vod.location('29255-2-1').read_bytes(),b'existing')
 def test_bad_number_and_wrong_season(self):
  self.anchor()
  for invalid in [self.b[1],self.b[2].replace('556','557'),self.b[2].replace('top','org')]:
   self.groups['DM84']=[{1:self.b[1],2:invalid}]
   with self.assertRaises(LookupError):self.plan()
  self.groups['DM84']=[self.b]
  self.info['info']='12话'
  with self.assertRaises(LookupError):self.plan()
  self.info['info']='2话'
  self.info['name']+=' 第二季'
  with self.assertRaises(LookupError):self.plan()
 def test_short_read(self):
  with patch.object(d,'primary_tokens',return_value=[self.token]):self.plan()
  with patch.object(d,'primary_fetch',return_value=Synthetic(b'0000ftypWRONG')),patch.object(d,'open_backup',return_value=Synthetic(payload)) as backup:
   self.run_job()
   backup.assert_called_once_with('AGE',self.a[2])
   self.assertEqual(vod.location(self.token).read_bytes(),payload)
 def test_disk_full(self):
  with patch.object(d,'primary_tokens',return_value=[self.token]):self.plan()
  with patch.object(d,'primary_fetch',return_value=Synthetic(payload)),patch.object(vod.shutil,'disk_usage',return_value=Mock(free=0)),patch.object(d,'open_backup') as backup:
   self.run_job()
   backup.assert_not_called()
   self.assertIn('空间不足',vod.pending[self.tag])
 def test_invalid_response(self):
  with patch.object(d,'api',return_value=dict(playUrl='/proxy/id',streamType='mp4')),patch.object(d,'build_opener') as opener:
   src=Synthetic(b'0000ftyp')
   src.headers={'Content-Length':'784109'}
   opener.return_value.open.return_value=src
   with self.assertRaises(ValueError):d.open_backup('AGE',self.a[2])
   self.assertTrue(src.closed)
  for url,kind in [('/proxy/x','hls'),('http://invalid','mp4')]:
   with patch.object(d,'api',return_value=dict(playUrl=url,streamType=kind)):
    with self.assertRaises(ValueError):d.open_backup('AGE',self.a[2])
 def test_no_alternatives(self):
  self.anchor()
  self.plan()
  with patch.object(d,'open_backup',side_effect=ValueError):
   self.run_job()
   self.assertIn('失败',vod.pending[self.tag])
   self.assertFalse(vod.location(self.token).exists())
