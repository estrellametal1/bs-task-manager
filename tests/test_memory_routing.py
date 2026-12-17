"""Memory queries must never reach the process working-set trim path."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
import ancilla_service as ancilla

GIB = 1024 ** 3


class MemoryRoutingTests(unittest.TestCase):
    def setUp(self):
        # No observer, background threads, Windows commands or hardware operations.
        self.svc = object.__new__(ancilla.AncillaService)
        self.svc.engine = Mock()
        self.svc.engine.route.return_value = {"decision": "EXECUTE", "intent": "trim_memory"}
        self.svc._act_trim_memory = Mock(return_value={"ok": True, "summary": "trim fixture"})
        self.svc._record_event = lambda event: event
        self.svc.gpu = Mock()
        self.memory = self.enterContext(patch.object(ancilla.psutil, "virtual_memory"))
        self.memory.return_value = SimpleNamespace(total=64 * GIB, available=13 * GIB)

    def test_old_engine_misclassification_is_read_only(self):
        for query in ("how much memory is free", "Hey Ancilla, how much RAM is free?",
                      "free RAM?", "free memory", "RAM usage", "how do I trim RAM?",
                      "do not free memory", "what is memory trim?", "is RAM available?"):
            event = self.svc.execute_command(query)
            self.assertEqual(event["intent"], "memory_status", query)
            self.assertEqual(event["result"]["available_bytes"], 13 * GIB)
            self.assertIn("13.00 GiB available", event["message"])
        self.svc._act_trim_memory.assert_not_called()

    def test_voice_memory_status(self):
        self.svc.engine.route.return_value["intent"] = "memory_status"
        event = self.svc.execute_command("how much memory is free", source="voice")
        self.assertEqual(event["result"]["used_bytes"], 51 * GIB)
        self.assertEqual(event["source"], "voice")
        self.svc._act_trim_memory.assert_not_called()

    def test_vram_uses_readback_only(self):
        self.svc.gpu.snapshot.return_value = {"sample": {
            "available": True, "vram_total_bytes": 24 * GIB, "vram_used_bytes": 20 * GIB}}
        event = self.svc.execute_command("How much GPU memory is free?")
        self.assertIn("VRAM: 4.00 GiB available", event["message"])
        self.svc.gpu.snapshot.return_value = {"sample": {"available": False}}
        self.assertFalse(self.svc.execute_command("free VRAM?")["ok"])
        self.memory.assert_not_called()
        self.svc.gpu.request.assert_not_called()
        self.svc._act_trim_memory.assert_not_called()

    def test_no_fabricated_values_on_failure(self):
        self.memory.side_effect = OSError
        event = self.svc.execute_command("How much RAM do I have left?")
        self.assertFalse(event["ok"])
        self.assertIn("unavailable", event["message"])
        self.svc._act_trim_memory.assert_not_called()

    def test_explicit_cleanup_still_works(self):
        for query in ("trim working sets", "free up RAM", "please clean memory",
                      "reduce RAM usage", "BS Task Manager, trim background RAM",
                      "OK Ancilla, free memory now", "could you please clean RAM?"):
            event = self.svc.execute_command(query)
            self.assertEqual(event["intent"], "trim_memory", query)
            self.svc._act_trim_memory.assert_called_once_with()
            self.svc._act_trim_memory.reset_mock()
        self.memory.assert_not_called()

    def test_negation_and_ambiguous_actions(self):
        self.assertFalse(self.svc.execute_command("Optimize graphics")["ok"])
        self.svc.engine.route.return_value["decision"] = "BLOCKED_NEGATION"
        event = self.svc.execute_command("don't trim memory")
        self.assertEqual(event["decision"], "BLOCKED_NEGATION")
        self.svc._act_trim_memory.assert_not_called()
        self.memory.assert_not_called()
