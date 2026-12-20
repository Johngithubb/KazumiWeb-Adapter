import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
import direct as d,vod

class Rotation(unittest.TestCase):
 def test_rotation(self):
  with ExitStack() as stack:
   def put(m,k,v):stack.enter_context(patch.object(m,k,v))
   stack.enter_context(patch('socket.socket.connect',side_effect=AssertionError))
   root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
   shows={1:'29255',2:'29322',3:'29624'}
   tokens={i:[f'{k}-2-{n}' for n in (1,2)] for i,k in shows.items()}
   put(vod,'ROOT',root)
   put(vod,'active',set())
   put(vod,'pending',{})
   put(d,'following',shows)
   put(d,'policy',{'key':'fake'})
   for k in ['follow_notes','follow_fail','follow_cache','follow_due']:put(d,k,{})
   put(d,'verified_tokens',lambda i,name:tokens[i])
   order=[]
   def fake_queue(key,token):
    self.assertFalse(vod.active)
    order.append(token)
    vod.active.add(token)
   put(d,'queue',fake_queue)
   now=[100]
   put(d.time,'monotonic',lambda:now[0])
   class End(Exception):pass
   class Wake:
    def clear(self):pass
    def wait(self,t):
     now[0]+=10
     if now[0]>350:raise End
     if vod.active and now[0]%30==0:
      token=vod.active.pop()
      vod.location(token,True).write_bytes(b'test')
   put(d,'follow_wake',Wake())
   with self.assertRaises(End):d.follow_loop()
   self.assertEqual(order,[tokens[i][n] for n in (0,1) for i in shows])
   self.assertEqual([d.progress_for(i) for i in shows],['2/2 · 已存齐']*3)
