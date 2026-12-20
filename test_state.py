import unittest,tempfile
from unittest.mock import patch
from pathlib import Path
import direct as d
class State(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)/'private'
        storage=patch.object(d,'storage',str(self.folder))
        storage.start()
        self.addCleanup(storage.stop)
        self.key='a'*48
    def test_cycle(self):
        self.assertFalse(d.restore())
        d.persist(self.key)
        self.assertEqual(d.restore(),self.key)
        self.assertEqual(self.folder.stat().st_mode&0o777,0o700)
        self.assertEqual((self.folder/'watch').stat().st_mode&0o777,0o600)
        d.persist('')
        self.assertFalse(d.restore())
        self.assertEqual(list(self.folder.iterdir()),[])
    def test_bad_state(self):
        d.persist(self.key)
        path=self.folder/'watch'
        path.write_text('bad')
        self.assertFalse(d.restore())
        path.write_text(self.key)
        path.chmod(0o644)
        self.assertFalse(d.restore())
    def test_private(self):
        self.folder.mkdir(mode=0o755)
        self.folder.chmod(0o755)
        with self.assertRaises(PermissionError):d.persist(self.key)
    def test_failed_update(self):
        d.persist(self.key)
        with patch.object(d.os,'replace',side_effect=OSError):
            with self.assertRaises(OSError):d.persist('b'*48)
        self.assertEqual(d.restore(),self.key)
        self.assertEqual(len(list(self.folder.iterdir())),1)
