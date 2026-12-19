"""Exercise Ancilla's policy and broker handoff without tuning the host."""
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'portable_backend'))
import ancilla_service as ancilla


class GpuLinkTests(unittest.TestCase):
    def setUp(self):
        for name in ("TimerResolutionWorker", "FlightRecorder", "_timer_ms_now", "_active_power_guid"):
            self.enterContext(patch.object(ancilla, name, return_value=Mock() if name == "FlightRecorder" else None))
        for name in ("_scheme_names", "topology", "_base_power_step", "_base_timer_step", "_base_topology_step"):
            self.enterContext(patch.object(ancilla.AncillaService, name, return_value={}))
        self.gpu = Mock()
        self.gpu.snapshot.return_value = {"controller": {"state": "READY"}}
        self.gpu.request.return_value = {"state": "QUEUED", "id": "current"}
        self.service = ancilla.AncillaService(gpu=self.gpu)
        self.service.scan_frozen_apps = Mock(return_value=[])

    def set_lock(self, locked):
        return self.service.execute_direct_action("set_gpu_lock", options={"respect_manual_gpu": locked})

    def test_lock_changes_only_policy(self):
        self.assertTrue(self.service._respect_manual_gpu)
        for locked in (False, True):
            self.assertEqual(self.set_lock(locked), {"ok": True, "respect_manual_gpu": locked})
            self.assertIs(self.service._respect_manual_gpu, locked)
        self.assertEqual(self.gpu.mock_calls, [])
        self.assertEqual(self.service._seq, 0)
        self.service._base_power_step.assert_not_called()

    def test_malformed_policy_cannot_unlock(self):
        for bad in (None, "false", "true", 0, 1, [], {}):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.set_lock(bad)
        with self.assertRaises(ValueError):
            self.service.execute_direct_action("set_gpu_lock")
        with self.assertRaises(ValueError):
            self.service.execute_direct_action("set_stance", options={"stance": "apex", "respect_manual_gpu": 0})
        self.assertTrue(self.service._respect_manual_gpu)
        self.gpu.request.assert_not_called()

    def test_unlocked_but_not_enabled(self):
        self.gpu.snapshot.return_value["controller"]["state"] = "NOT_ENABLED"
        self.set_lock(False)
        status = self.service.snapshot()["base_state"]
        self.assertFalse(status["respect_manual_gpu"])
        self.assertEqual(status["gpu_controller_state"], "NOT_ENABLED")
        result = self.service.execute_direct_action("set_stance", options={"stance": "apex"})
        self.assertIn("Enable the controller", result["message"])
        self.gpu.request.assert_not_called()

    def test_portable_without_broker(self):
        self.service.gpu = None
        self.set_lock(False)
        self.assertEqual(self.service.snapshot()["base_state"]["gpu_controller_state"], "NO_BROKER")
        self.assertIn("No GPU controller", self.service.apply_stance("balanced")["summary"])

    def test_not_ready_or_unknown_never_writes(self):
        self.set_lock(False)
        for state in ("WAITING_FOR_WINDOWS", "PREPARED", "TUNING", "RECOVERY_REQUIRED",
                      "FAILED", "QUEUED", "UNRECOGNIZED", None):
            with self.subTest(state=state):
                self.gpu.snapshot.return_value["controller"]["state"] = state
                self.assertIn("No GPU preset requested", self.service.apply_stance("cryo")["summary"])
        self.gpu.snapshot.side_effect = OSError("offline")
        self.assertEqual(self.service.snapshot()["base_state"]["gpu_controller_state"], "UNKNOWN")
        self.service.apply_stance("apex")
        self.gpu.request.assert_not_called()

    def test_preset_requests_do_not_claim_verified_or_trigger_sweep(self):
        self.set_lock(False)
        for stance, profile in (("apex", "Stock"), ("balanced", "Developing"), ("cryo", "Quiet")):
            with self.subTest(stance=stance):
                receipt = self.service.apply_stance(stance)["base_state_receipt"]
                self.gpu.request.assert_called_once_with(
                    {"action": "preset", "profile": profile, "acknowledge_risk": True})
                self.assertIn("queued", receipt["gpu_note"])
                self.assertNotIn("verified", receipt["gpu_note"])
                self.gpu.request.reset_mock()

    def test_relock_protects_against_autopilot(self):
        self.set_lock(False)
        self.set_lock(True)
        self.service._apply_and_record("balanced", source="autopilot")
        self.gpu.request.assert_not_called()

    def test_manual_operations_relock_only_after_queue_acceptance(self):
        for action, profile in (("apply", None), ("reset", "Stock"), ("preset", "Quiet"), ("tune", "Gaming"),
                                ("fan_max", None), ("fan_auto", None)):
            with self.subTest(action=action):
                self.set_lock(False)
                cmd = {"action": action, "acknowledge_risk": True}
                if action in ("preset", "tune"):
                    cmd["profile"] = profile
                if action == "apply":
                    cmd["settings"] = {"fan_mode": "automatic"}
                reply = self.service.request_gpu_control(cmd)
                self.assertIs(reply, self.gpu.request.return_value)
                self.gpu.request.assert_called_once_with(cmd)
                status = self.service.snapshot()["base_state"]
                self.assertTrue(status["respect_manual_gpu"])
                self.assertEqual(status["gpu_job"], {"action": action, "profile": profile, "state": "QUEUED"})
                self.gpu.request.reset_mock()
                self.service._apply_and_record("cryo", source="autopilot")
                self.gpu.request.assert_not_called()

    def test_rejected_manual_operation_preserves_policy(self):
        self.set_lock(False)
        self.gpu.request.side_effect = ValueError("Risk acknowledgment required")
        cmd = {"action": "preset", "profile": "Gaming"}
        with self.assertRaisesRegex(ValueError, "Risk acknowledgment"):
            self.service.request_gpu_control(cmd)
        self.gpu.request.assert_called_once_with(cmd)
        status = self.service.snapshot()["base_state"]
        self.assertFalse(status["respect_manual_gpu"])
        self.assertIsNone(status["gpu_job"])

    def test_unrelated_readback_does_not_verify_preset(self):
        self.set_lock(False)
        self.service.apply_stance("balanced")
        self.assertFalse(self.service.snapshot()["base_state"]["respect_manual_gpu"])
        for job_id, observed, expected in (("old", "APPLIED_READBACK_VERIFIED", "QUEUED"),
                                           ("current", "PREPARED", "PREPARED"),
                                           ("current", "APPLIED_READBACK_VERIFIED", "APPLIED_READBACK_VERIFIED")):
            self.gpu.snapshot.return_value["controller"] = {"id": job_id, "state": observed}
            self.service._readback_cache = None
            self.assertEqual(self.service.snapshot()["base_state"]["gpu_job"],
                             {"action": "preset", "profile": "Developing", "state": expected})

    def test_tuning_progress_and_cancel_preserve_job(self):
        self.service.request_gpu_control({"action": "tune", "profile": "Math", "acknowledge_risk": True})
        self.gpu.snapshot.return_value["controller"] = {"state": "TUNING", "id": "current"}
        self.gpu.request.return_value = {"state": "CANCELLATION_REQUESTED"}
        self.assertEqual(self.service.request_gpu_control({"action": "cancel"}), self.gpu.request.return_value)
        self.assertEqual(self.service.snapshot()["base_state"]["gpu_job"],
                         {"action": "tune", "profile": "Math", "state": "TUNING"})
        self.gpu.snapshot.return_value["controller"]["state"] = "FAILED"
        self.service._readback_cache = None
        self.assertEqual(self.service.snapshot()["base_state"]["gpu_job"]["state"], "FAILED")

    def test_enable_does_not_change_policy_or_submit_preset(self):
        self.set_lock(False)
        self.gpu.request.return_value = {"state": "WAITING_FOR_WINDOWS"}
        self.service.request_gpu_control({"action": "enable"})
        self.gpu.request.assert_called_once_with({"action": "enable"})
        status = self.service.snapshot()["base_state"]
        self.assertFalse(status["respect_manual_gpu"])
        self.assertIsNone(status["gpu_job"])

    def test_changing_policy_during_stance_skips_gpu_step(self):
        def toggle(stance):
            self.set_lock(not self.service._respect_manual_gpu)
            return {}
        self.service._base_timer_step.side_effect = toggle
        for _ in range(2):
            result = self.service.apply_stance("apex")
            self.assertIn("lock changed", result["summary"])
        self.gpu.request.assert_not_called()
