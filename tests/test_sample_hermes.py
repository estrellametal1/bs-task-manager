import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import sample_hermes as sampler


class AdapterTests(unittest.TestCase):
    def setUp(self):
        staging = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))
        self.target = Path(staging) / "ai-telemetry.json"

    def test_strict_fields_and_values(self):
        doc = {"external_engine": {
            "model": "Qwen4-35B-A3B", "service": "basalt", "engine": "0.7.3", "loaded": True,
            "sampled_at_ms": 100, "api_key": "excluded", "prompt": "excluded", "base_url": "excluded",
            "active_slots": 1, "aggregate_decode_tok_s": 0.0,
            "slots": [{"id": 0, "state": "decoding", "tok_s": 12.5, "prompt": "excluded", "generated": 1},
                      {"id": "excluded", "tok_s": 4.5}],
        }}
        result = sampler.sanitize(doc, 200)
        self.assertTrue(result["available"])
        self.assertEqual(result["sampled_at_ms"], 100)
        self.assertEqual(result["written_at_ms"], 200)
        self.assertEqual(result["aggregate_decode_tok_s"], 0)
        self.assertEqual(len(result["slots"]), 1)
        self.assertEqual(result["slots"][0]["tok_s"], 12.5)
        self.assertNotIn("excluded", json.dumps(result))

    def test_malformed_fields(self):
        result = sampler.sanitize({"external_engine": {
            "model": r"C:\excluded\private", "service": "https://excluded/", "active_slots": True,
            "slots": [{"id": 0, "state": "excluded", "tok_s": float("nan")}],
        }}, 100)
        self.assertIsNone(result["active_slots"])
        self.assertIsNone(result["slots"][0]["tok_s"])
        self.assertNotIn("excluded", json.dumps(result, allow_nan=False))

    def test_failed_replacement_keeps_previous_data(self):
        sampler.atomic_write(self.target, {"old": True})
        with patch.object(sampler.os, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            sampler.atomic_write(self.target, {"old": False})
        self.assertEqual(json.loads(self.target.read_bytes()), {"old": True})
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_parent_exit_stops_monitor(self):
        parent = Mock()
        parent.wait.side_effect = [sampler.psutil.TimeoutExpired(2), 0]
        read = Mock(side_effect=[{"external_engine": {"model": "a"}}, OSError("ignored")])
        sampler.monitor(parent, read, self.target)
        self.assertEqual(read.call_count, 2)
        self.assertAlmostEqual(parent.wait.call_args.kwargs["timeout"], 2, delta=.5)
        result = json.loads(self.target.read_bytes())
        self.assertFalse(result["available"])
        self.assertIsNone(result["model"])
        self.assertNotIn("ignored", self.target.read_text())

    def test_parent_exit_mid_sample(self):
        parent = Mock()
        parent.is_running.side_effect = [True, False]
        sampler.monitor(parent, lambda: None, self.target)
        self.assertFalse(self.target.exists())
