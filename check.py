"""Offline regression entry point. JavaScript fixtures use local-only.cjs or a mock."""
import os, runpy, subprocess, sys, unittest
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
for name in ('KAZUMI_STATE','WEB','NAS_IP','LAN_CIDR','ALLOW_DOWNLOADS'):
    os.environ.pop(name,None)
def guard(event,args):
    if event in ('socket.connect','socket.bind') and args[1][0]!='127.0.0.1':
        raise RuntimeError('Loopback fixtures only')
sys.addaudithook(guard)
subprocess.run(['node','--check','index.js'],check=True)
suite=unittest.defaultTestLoader.discover('.')
if suite.countTestCases()<59:raise RuntimeError('Incomplete test suite')
result=unittest.TextTestRunner().run(suite)
if not result.wasSuccessful() or result.skipped:sys.exit(1)
runpy.run_path('check_flow.py',run_name='__main__')
