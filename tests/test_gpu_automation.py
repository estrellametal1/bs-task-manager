"""Multi-GPU orchestration with fake drivers, controllers, clocks and ASUS."""
import copy
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
import gpu_automation as auto
from gpu_policy import settings_for_preset
from test_suite import PROBE

class Clock:
    now = 100.0
    def monotonic(self): return self.now
    def time(self): return self.now
    def sleep(self, seconds): self.now += seconds

class Control:
    def __init__(self, test, key):
        self.test, self.target, self.last_request = test, key, None
        self.state, self.closed, self.behavior = {"state": "NOT_ENABLED"}, False, None
        self.sample = copy.deepcopy(test.samples.get(key, {}))
    def start(self):
        self.sample = copy.deepcopy(self.test.samples[self.target]); self.test.created.append(self)
    def snapshot(self):
        return {"selected": self.target, "sample": copy.deepcopy(self.sample), "controller": copy.deepcopy(self.state), "other_devices": []}
    def request(self, command):
        action = command["action"]; self.test.events.append((self.target, action))
        if action == "enable":
            self.state = {"state": "READY"}; return {"state": "WAITING_FOR_WINDOWS"}
        if action == "cancel":
            if self.last_request: self.state = {"id": self.last_request["id"], "state": "FAILED", "error": "Cancelled"}
            return {"state": "CANCELLATION_REQUESTED"}
        key = str(len(self.test.events)); self.last_request = {"id": key, "at": self.test.clock.now}
        self.state = {"id": key, "state": "APPLIED_READBACK_VERIFIED"}
        if self.behavior == "timeout":
            self.state["state"] = "PREPARED"; return {"id": key, "state": "QUEUED"}
        if self.behavior == "failed":
            self.state.update(state="FAILED", error="Fixture rejection"); return {"id": key, "state": "QUEUED"}
        if action in {"fan_max", "reset"}:
            for fan in self.sample["fans"]["values"]:
                fan.update(policy=0 if action == "reset" else 1, duty=30 if action == "reset" else 100, target_duty=30 if action == "reset" else 100)
            if self.behavior == "bad_fans": self.sample["fans"]["values"][0]["policy"] = 0
            if action == "reset":
                self.sample["core_offset"]["current"] = 0
                self.sample["memory_offset"]["current"] = 0
                self.sample["power"]["current_w"] = self.sample["power"]["default_w"]
        elif action == "tune":
            settings = settings_for_preset("Stock", self.sample)
            settings["core_offset_mhz"] = 45 if command["profile"] == "Apex" else 15
            if command["profile"] == "Apex": settings["power_limit_w"] += 30
            self.sample["core_offset"]["current"] = 0
            self.sample["memory_offset"]["current"] = 0
            self.sample["power"]["current_w"] = self.sample["power"]["default_w"]
            self.state.update(state="NO_CONSISTENT_GAIN" if self.behavior == "no_gain" else "CANDIDATE_MEASURED", settings=settings, stock_restored=True, profile=command["profile"], go_cooling=True)
            if self.test.cancel_on_tune: self.test.manager.request({"action": "cancel"})
            if self.behavior == "driver_drift": self.sample["driver"] = "changed"
        elif action == "apply":
            settings = command["settings"]
            self.sample["power"]["current_w"] = settings["power_limit_w"]
            self.sample["core_offset"]["current"] = settings["core_offset_mhz"]
            self.state["settings"] = settings
        if self.behavior != "missing_readback": self.state["after"] = copy.deepcopy(self.sample)
        self.state["go_cooling"] = action != "reset"
        return {"state": "QUEUED", "id": key}
    def close(self):
        self.closed = True; self.test.events.append((self.target, "close")); return True

class Board:
    def __init__(self, test): self.test, self.job, self.fail = test, None, False
    def snapshot(self): return {"available": True, "last_request": self.job}
    def request(self, preset):
        self.test.events.append(("ASUS", preset))
        state = "FAILED" if self.fail else "FULL_DUTY_READBACK_CONFIRMED" if preset == "Full Blast" else "COMMAND_ACCEPTED_CURVES_READ_BACK"
        self.job = {"id": "board", "state": state}; return self.job

class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.events, self.created, self.cancel_on_tune = Clock(), [], [], False
        self.samples = {}
        for key, watts, ceiling in [("gpu-1", 450, 480), ("gpu-2", 140, 140)]:
            sample = copy.deepcopy(PROBE)
            sample.update(uuid=key, name=key, vram_total_bytes=24*1024**3, vram_used_bytes=2*1024**3, pstate="P8", power_w=40, utilization_percent=0)
            sample["power"].update(default_w=watts, current_w=watts, limits_w=[100, ceiling]); self.samples[key] = sample
        self.primary, self.board, self.ancilla = Control(self, "gpu-1"), Board(self), Mock()
        self.ancilla.autopilot.is_enabled.return_value = False
        self.ancilla.apply_stance.side_effect = lambda *a, **k: self.events.append(("CPU", "apex")) or {"ok": True}
        self.ancilla.restore_baseline.return_value = {"ok": True}
        self.manager = auto.GPUAutomation(self.primary, self.ancilla, self.board)
        self.enterContext(patch.object(auto, "time", self.clock))
        self.enterContext(patch.object(auto, "GPUControl", side_effect=lambda: Control(self, "")))
        self.manager._probe_devices = lambda: [auto.GPUAutomation._plan(sample, {"uuid": key}) for key, sample in self.samples.items()]
        def wait(seconds): self.clock.now += seconds; self.manager._check_cancel()
        self.manager._wait = wait
    def run_action(self, action="start", **options):
        plan = self.manager.snapshot(True)
        reply = self.manager.request({"action": action, "plan_id": plan["plan_id"], "acknowledge_risk": True, "acknowledge_upper_power": True, **options})
        self.assertTrue(reply["started"]); self.manager._thread.join(timeout=3)
        self.assertFalse(self.manager._thread.is_alive()); return self.manager.snapshot()
    def test_plan_is_readonly_and_adapts_to_devices(self):
        snap = self.manager.snapshot(True)
        self.assertEqual([r["profile"] for r in snap["devices"]], ["Apex", "Gaming"])
        self.assertIn("generic FP32", snap["devices"][1]["plan"])
        self.assertTrue(snap["plan_id"]); self.assertTrue(snap["request_token"])
        self.assertFalse(self.events); self.assertFalse(self.created)
    def test_all_fans_board_cpu_then_sequential_tune_apply(self):
        snap = self.run_action()
        self.assertEqual(snap["operation"]["state"], "COMPLETED", snap)
        self.assertEqual([r["state"] for r in snap["devices"]], ["APPLIED"]*2)
        self.assertEqual(self.events, [("gpu-1", "enable"), ("gpu-1", "fan_max"), ("gpu-2", "enable"), ("gpu-2", "fan_max"), ("ASUS", "Full Blast"), ("CPU", "apex"), ("gpu-1", "tune"), ("gpu-1", "apply"), ("gpu-2", "tune"), ("gpu-2", "apply")])
        self.assertFalse(self.primary.closed); self.assertFalse(self.created[0].closed)
        self.ancilla.apply_stance.assert_called_once()
    def test_fans_has_no_tune_or_cpu_policy(self):
        snap = self.run_action("fans")
        self.assertEqual([r["fan_status"] for r in snap["devices"]], ["VERIFIED_100"]*2)
        self.assertFalse(any(a in ("tune", "apply") for _, a in self.events)); self.ancilla.apply_stance.assert_not_called()
    def test_plan_change_rejected_before_writes(self):
        plan = self.manager.snapshot(); self.samples["gpu-2"]["power"]["limits_w"][1] = 160
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.manager.request({"action": "start", "plan_id": plan["plan_id"], "acknowledge_risk": True, "acknowledge_upper_power": True})
        self.assertFalse(self.events)
    def test_upper_power_consent_not_implied(self):
        plan = self.manager.snapshot()
        with self.assertRaisesRegex(ValueError, "upper-power"):
            self.manager.request({"action": "start", "plan_id": plan["plan_id"], "acknowledge_risk": True})
        self.assertFalse(self.events)
    def test_board_failure_retains_fans_stops_tuning(self):
        self.board.fail = True; snap = self.run_action()
        self.assertEqual(snap["operation"]["state"], "PARTIAL")
        self.assertEqual([r["fan_status"] for r in snap["devices"]], ["VERIFIED_100"]*2)
        self.assertFalse(any(a == "tune" for _, a in self.events))
    def test_unknown_result_stops_queue_without_retry(self):
        self.primary.behavior = "timeout"; snap = self.run_action()
        self.assertEqual(snap["operation"]["state"], "UNCERTAIN")
        self.assertEqual(self.events.count(("gpu-1", "fan_max")), 1); self.assertNotIn(("gpu-2", "enable"), self.events)
    def test_bad_and_missing_fan_readback_are_uncertain(self):
        for behavior in ("bad_fans", "missing_readback"):
            self.primary.behavior = behavior; snap = self.run_action()
            self.assertEqual(snap["operation"]["state"], "UNCERTAIN")
            self.assertFalse(any(a == "tune" for _, a in self.events))
    def test_cancel_prevents_apply_and_next_gpu(self):
        self.cancel_on_tune = True; snap = self.run_action()
        self.assertEqual(snap["operation"]["state"], "CANCELLED")
        self.assertNotIn(("gpu-1", "apply"), self.events); self.assertNotIn(("gpu-2", "tune"), self.events)
    def test_no_gain_not_applied_next_gpu_runs(self):
        self.primary.behavior = "no_gain"; snap = self.run_action()
        self.assertEqual(snap["devices"][0]["state"], "NO_GAIN")
        self.assertNotIn(("gpu-1", "apply"), self.events); self.assertIn(("gpu-2", "apply"), self.events)
    def test_reset_reuses_and_resets_all_controllers(self):
        self.run_action(); self.events.clear(); snap = self.run_action("reset")
        self.assertEqual([r["state"] for r in snap["devices"]], ["RESET"]*2)
        self.assertEqual(self.events, [("gpu-1", "reset"), ("gpu-2", "reset"), ("ASUS", "Regular")])
        self.assertEqual(len(self.created), 1); self.ancilla.restore_baseline.assert_called_once()
    def test_close_releases_auxiliary_primary_owned_by_runtime(self):
        self.run_action("fans"); self.assertTrue(self.manager.close())
        self.assertFalse(self.primary.closed); self.assertTrue(self.created[0].closed)
    def test_cancel_reaches_queued_job_before_prepared_status(self):
        self.manager._controllers["gpu-1"] = self.primary
        self.primary.last_request = {"id": "queued", "at": self.clock.now}
        self.primary.state = {"state": "READY", "id": "previous"}
        self.manager.request({"action": "cancel"})
        self.assertIn(("gpu-1", "cancel"), self.events)
        self.assertTrue(self.manager._cancellation_settled())
    def test_safety_rollbacks_settle_cancellation(self):
        self.manager._controllers["gpu-1"] = self.primary
        self.primary.last_request = {"id": "job", "at": self.clock.now}
        for state in ("FIRMWARE_FANS_RESTORED", "BASELINE_RESTORED"):
            self.primary.state = {"state": state, "id": "job"}
            self.assertTrue(self.manager._cancellation_settled())
    def test_unsettled_cancellation_blocks_new_operation(self):
        original = self.primary.request
        def ignore_cancel(command):
            if command["action"] == "cancel": return {"state": "CANCELLATION_REQUESTED"}
            return original(command)
        self.primary.request = ignore_cancel
        self.primary.behavior = "timeout"
        snap = self.run_action()
        self.assertTrue(snap["operation"]["active"])
        self.assertEqual(snap["operation"]["phase"], "CANCELLING")
        with self.assertRaises(RuntimeError):
            self.manager.request({"action": "fans", "plan_id": snap["plan_id"], "acknowledge_risk": True})
        self.primary.state = {"state": "BASELINE_RESTORED", "id": self.primary.last_request["id"]}
        settled = self.manager.snapshot()["operation"]
        self.assertFalse(settled["active"])
        self.assertEqual(settled["state"], "UNCERTAIN")
        self.assertIn("timed out", settled["error"])
    def test_pending_cancel_not_released_while_worker_finalizing(self):
        plan = self.manager.snapshot()
        entered, resume = threading.Event(), threading.Event()
        def finalizing():
            entered.set(); resume.wait(timeout=2)
        worker = threading.Thread(target=finalizing)
        self.manager._thread = worker
        self.manager._pending_cancel = True
        self.manager._cancel_outcome = {"phase": "CANCELLED", "state": "CANCELLED", "summary": "User cancelled."}
        self.manager._operation.update(active=True, state="UNCERTAIN", phase="CANCELLING")
        worker.start(); self.assertTrue(entered.wait(timeout=1))
        try:
            self.assertTrue(self.manager.snapshot()["operation"]["active"])
            self.assertTrue(self.manager._pending_cancel)
            with self.assertRaises(RuntimeError):
                self.manager.request({"action": "fans", "plan_id": plan["plan_id"], "acknowledge_risk": True})
            self.manager._operation["active"] = False
            self.assertTrue(self.manager.is_active())
            with self.assertRaises(RuntimeError):
                self.manager.request({"action": "fans", "plan_id": plan["plan_id"], "acknowledge_risk": True})
        finally:
            resume.set(); worker.join(timeout=2)
        settled = self.manager.snapshot()["operation"]
        self.assertFalse(settled["active"])
        self.assertEqual(settled["state"], "CANCELLED")
    def test_driver_drift_blocks_generic_candidate_apply(self):
        def create():
            control = Control(self, ""); control.behavior = "driver_drift"; return control
        with patch.object(auto, "GPUControl", side_effect=create):
            snap = self.run_action()
        self.assertEqual(snap["operation"]["state"], "UNCERTAIN")
        self.assertNotIn(("gpu-2", "apply"), self.events)
    def test_historical_applied_does_not_claim_current_success_after_drift(self):
        self.run_action()
        self.primary.sample["power"]["current_w"] = 300
        snap = self.manager.snapshot()
        self.assertEqual(snap["devices"][0]["state"], "APPLIED")
        self.assertEqual(snap["devices"][0]["current_state"], "CHANGED")
    def test_reset_reports_owned_gpu_with_lost_capability(self):
        self.run_action()
        self.samples["gpu-2"]["fans"] = {}
        self.manager._plan_at = -100
        snap = self.run_action("reset")
        self.assertEqual(snap["operation"]["state"], "PARTIAL")
        self.assertEqual(snap["devices"][1]["state"], "UNCONFIRMED")
        self.assertIn("restoration", snap["devices"][1]["result"]["error"])
    def test_close_during_discovery_cannot_launch_worker(self):
        plan = self.manager.snapshot()
        entered, resume = threading.Event(), threading.Event()
        old_probe = self.manager._probe_devices
        def slow_probe():
            entered.set(); resume.wait(timeout=2); return old_probe()
        self.manager._probe_devices = slow_probe
        errors = []
        def request():
            try:
                self.manager.request({"action": "fans", "plan_id": plan["plan_id"], "acknowledge_risk": True})
            except Exception as exc: errors.append(exc)
        thread = threading.Thread(target=request); thread.start()
        self.assertTrue(entered.wait(timeout=1)); self.assertTrue(self.manager.close())
        resume.set(); thread.join(timeout=2)
        self.assertEqual(len(errors), 1); self.assertIsInstance(errors[0], RuntimeError)
        self.assertIsNone(self.manager._thread); self.assertFalse(self.events)
