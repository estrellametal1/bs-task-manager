import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
"""Owner-only Apex controller tests with simulated children, probes and time."""
import json
import unittest
from unittest.mock import patch

import gpu_broker as broker
from gpu_control import GPUControl
from gpu_policy import PRESETS, apex_authority, matches, validate_settings
from test_gpu_ai_work import SimulatedSweep


class ApexTests(SimulatedSweep):
    def setUp(self):
        super().setUp()
        self.job = {"action": "tune", "id": "a"*32, "profile": "Apex",
                    "acknowledge_upper_power": True, "acknowledge_risk": True}
        self.winner = {**self.stock, "power_limit_w": 480, "core_offset_mhz": 45}

    def apex(self, publish=None, **updates):
        return broker.tune(self.gpu, self.spec, self.directory, {**self.job, **updates},
                           publish or self.progress.append)

    def test_sweep_readback_and_restore(self):
        report = self.apex()
        self.assertEqual(len(self.children), 12)
        self.assertEqual(report["selected_power_w"], 480)
        self.assertEqual(report["selected_core_offset_mhz"], 45)
        self.assertEqual(report["settings"], self.winner)
        self.assertEqual(report["state"], "CANDIDATE_MEASURED")
        self.assertTrue(report["stock_restored"])
        self.assertFalse(report["automatically_applied"])
        self.assertAlmostEqual(report["kernel_speedup"], 1/.97)
        self.assertEqual([t["power_limit_w"] for t in report["trials"]],
                         [450,460,470,480,460,470,480,450,470,480,450,460])
        for row in report["trials"]:
            self.assertEqual(row["power_samples"], 28)
            self.assertEqual(row["mean_power_w"], self.draw[row["power_limit_w"]])
        self.assert_restored()

    def test_no_gain_and_missing_approval(self):
        for key in ("acknowledge_upper_power", "acknowledge_risk"):
            with self.assertRaises(ValueError):
                self.apex(**{key: 1})
        self.assertFalse(self.gpu.calls)
        self.override["kernel_seconds_median"] = .003
        report = self.apex()
        self.assertEqual(report["state"], "NO_CONSISTENT_GAIN")
        self.assertEqual(report["settings"], self.stock)
        self.assert_restored()

    def test_bridge_confirmation_and_exact_pair(self):
        ctrl = GPUControl()
        ctrl.sample = self.gpu.probe()
        self.assertEqual(ctrl.snapshot()["apex_limits_w"], [450,460,470,480])
        self.assertTrue(ctrl.snapshot()["apex_available"])
        self.assertNotIn("Apex", PRESETS)
        command = {k: v for k, v in self.job.items() if k != "id"}
        with self.assertRaises(ValueError):
            ctrl.request(command)
        ctrl.directory = self.directory
        broker.atomic(self.directory/"SPEC.json", {"token": "fixture"})
        report = self.apex()
        apply = {**command, "action": "apply", "settings": self.winner}
        with patch.object(ctrl, "snapshot", return_value={"controller": report}), \
                patch("gpu_control.competing_controller", return_value=[]):
            for bad in ({**command, "acknowledge_upper_power": False}, {**command, "action": "preset"},
                        {k: v for k, v in apply.items() if k != "acknowledge_upper_power"},
                        {**apply, "settings": {**self.winner, "core_offset_mhz": 30}},
                        {**apply, "settings": {**self.winner, "power_limit_w": 470}},
                        {**apply, "settings": {**self.winner, "fan_mode": "manual", "fan_percent": 90}}):
                with self.assertRaises(ValueError):
                    ctrl.request(bad)
            self.assertEqual(ctrl.request(apply)["state"], "QUEUED")
            self.assertTrue(json.loads((self.directory/"REQUEST.json").read_bytes())["acknowledge_upper_power"])
        with self.assertRaises(ValueError):
            validate_settings(self.winner, ctrl.sample)
        for other in (None, {**report, "uuid": "other"}, {**report, "driver": "changed"}):
            with self.assertRaises(ValueError):
                apex_authority(apply, ctrl.sample, other)

    def test_cancel_restores_clock_power_and_fans(self):
        def cancel(event):
            if event["completed_trials"] == 2 and self.children[-1].marker.exists():
                (self.directory/"CANCEL").touch()
        with self.assertRaises(RuntimeError):
            self.apex(cancel)
        self.assertTrue(self.children[-1].terminated)
        self.assert_restored()

    def test_restore_failure_does_not_skip_remaining_domains(self):
        self.gpu.set_offset("core_offset_mhz", 45)
        self.gpu.set_fans(100)
        with patch.object(self.gpu, "set_power", side_effect=RuntimeError("forced rejection")):
            with self.assertRaises(broker.RecoveryRequired):
                broker.restore_stock(self.gpu, self.stock, apex=True)
        self.assert_restored()

    def controller(self, stop):
        self.spec["token"] = "fixture"
        def send(job):
            broker.atomic(self.directory/"REQUEST.json", {**job, "token":"fixture", "at": self.clock.time()})
        send(self.job)
        def publish(event):
            state = event["state"]
            self.progress.append(event)
            if state == "CANDIDATE_MEASURED":
                settings = self.winner
                if stop == "lease":
                    settings = {**settings, "fan_mode": "manual", "fan_percent": 100}
                send({**self.job, "id": "b"*32, "action": "apply", "settings": settings})
            elif state == "APPLIED_READBACK_VERIFIED" and not event.get("stock_restored"):
                self.assertEqual(self.gpu.value["power"]["current_w"], 480)
                self.assertEqual(self.gpu.value["core_offset"]["current"], 45)
                if stop == "hot":
                    self.gpu.value["temperature_c"] = 75
                elif stop == "lease":
                    self.clock.sleep(901)
                else:
                    self.alive.return_value = False
            elif state == "FIRMWARE_FANS_RESTORED":
                self.assertTrue(matches(self.winner, self.gpu.probe()))
                self.alive.return_value = False
            elif event.get("stock_restored") or state in ("FAILED", "RECOVERY_REQUIRED"):
                self.alive.return_value = False
        self.alive.side_effect = lambda spec: self.clock.now < 1300 and self.alive.return_value
        broker.serve_controller(self.gpu, self.spec, self.directory, publish)
        self.assert_restored()
        self.assertIn("APPLIED_READBACK_VERIFIED", [e["state"] for e in self.progress])
        self.assertEqual(self.progress[-1]["state"], "STOPPED")

    def test_exit_restores_measured_pair(self):
        self.controller("exit")
        self.assertTrue(self.progress[-1]["stock_restored"])

    def test_thermal_guard_restores_measured_pair(self):
        self.controller("hot")
        self.assertTrue(self.progress[-2]["stock_restored"])

    def test_overclock_go_has_no_lease_then_exit_restores_pair(self):
        self.controller("lease")
        applied = self.progress[-2]
        self.assertEqual(applied["state"], "APPLIED_READBACK_VERIFIED")
        self.assertTrue(applied["go_cooling"])
        self.assertIsNone(applied["manual_lease_expires"])
        self.assertNotIn("FIRMWARE_FANS_RESTORED", [event["state"] for event in self.progress])
        self.assertEqual(self.gpu.calls.count(("fans", None)), 1)


if __name__ == "__main__":
    unittest.main()
