import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
import json, os, tempfile, time, threading, unittest
from unittest.mock import patch
from pathlib import Path
from gpu_broker import atomic


class TestControllerStatus(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_atomic_reader_conflict(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "STATUS.json"
            atomic(path, {"seq": 1})
            with path.open("rb") as reader:
                timer = threading.Timer(.035, reader.close)
                timer.start()
                try:
                    atomic(path, {"seq": 2})
                    self.assertTrue(reader.closed)
                finally:
                    timer.join()
            self.assertEqual(json.loads(path.read_bytes()), {"seq": 2})
            self.assertFalse(path.with_suffix(".json.tmp").exists())

    def test_persistent_denial_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "STATUS.json"
            atomic(path, {"seq": 1})
            error = PermissionError("busy")
            error.winerror = 5
            with patch("gpu_broker.os.replace", side_effect=error) as swap, patch("gpu_broker.time.sleep"):
                with self.assertRaises(PermissionError):
                    atomic(path, {"seq": 2})
                self.assertEqual(swap.call_count, 7)
            self.assertEqual(json.loads(path.read_bytes()), {"seq": 1})
