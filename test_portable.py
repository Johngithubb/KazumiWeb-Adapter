import hashlib, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import direct as d, vod

class Portable(unittest.TestCase):
    def test_subscription_address(self):
        data = d.subscription('10.20.30.40')
        js = data['/jstv/index.js'][0]
        self.assertIn(b'10.20.30.40', js)
        self.assertIn(rb'10\.20\.30\.40', js)
        self.assertNotIn(b'192.0.2.10', js)
        self.assertEqual(data['/jstv/index.js.md5'][0],hashlib.md5(js).hexdigest().encode())

    def test_disabled_queue(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vod,'ROOT',Path(tmp)), patch.object(vod.jobs,'submit') as submit:
            q=Path(tmp)/'.kazumi-queue.json'
            q.write_text('["29255-2-1"]')
            vod.restore(resume=False)
            submit.assert_not_called()
            self.assertEqual(q.read_text(),'["29255-2-1"]')

    def test_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(d,'storage',tmp), patch.object(d,'policy',{}), patch.object(vod,'KEY',''), patch.object(d,'HOST','10.1.2.3'), patch.object(d,'NETWORK',d.ipaddress.ip_network('10.1.2.0/24')), patch.dict(os.environ,{'NAS_IP':'10.1.2.3','LAN_CIDR':'10.1.2.0/24'},clear=True):
            d.initialize()
            self.assertFalse(d.enabled())
            os.environ['ALLOW_DOWNLOADS']='1'
            d.initialize()
            self.assertTrue(vod.authorized(d.policy['key']))
            self.assertNotIn(d.policy['key'].encode(),d.JSTV['/jstv/index.js'][0])
            with patch.object(d,'NETWORK',d.ipaddress.ip_network('0.0.0.0/0')):
                with self.assertRaises(RuntimeError):d.initialize()
