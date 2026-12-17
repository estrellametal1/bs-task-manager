"""Exercise Normal mode without changing host power, timers, processes or GPU."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
import ancilla_service as ancilla


class NormalModeTests(unittest.TestCase):
    def setUp(self):
        cls = ancilla.AncillaService
        for method in ("_scheme_names", "topology", "_base_power_step", "_base_topology_step",
                       "_base_timer_step", "_run_hygiene_pass"):
            self.enterContext(patch.object(cls, method, return_value={}))
        self.enterContext(patch.object(ancilla, "_timer_ms_now", return_value=None))
        self.enterContext(patch.object(ancilla, "FlightRecorder"))
        self.timer = self.enterContext(patch.object(ancilla, "TimerResolutionWorker")).return_value
        self.timer.set_period.return_value = True
        self.guid = "381b4222-f694-41f0-9685-ff5bb260df2e"
        self.active = self.enterContext(patch.object(ancilla, "_active_power_guid", return_value=self.guid))
        self.power = self.enterContext(patch.object(ancilla, "powrprof", create=True)).PowerSetActiveScheme
        self.gpu = Mock()
        self.gpu.snapshot.return_value = {"controller": {"state": "READY"}}
        self.gpu.request.return_value = {"state": "QUEUED", "id": "1"}
        self.svc = cls(gpu=self.gpu)
        self.svc.scan_frozen_apps = Mock(return_value=[])

    def normal(self):
        return self.svc.execute_direct_action("set_normal_mode")

    def state(self):
        return self.svc.snapshot()["base_state"]

    def test_idle_idempotent_preserves_manual_lock_and_never_tunes(self):
        self.assertFalse(self.state()["normal_mode"])
        for locked in (True, False):
            self.svc.execute_direct_action("set_gpu_lock", options={"respect_manual_gpu": locked})
            self.svc.autopilot._enabled = True
            self.svc._include_hygiene = True
            reply = self.normal()
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["result"]["normal_mode"])
            state = self.state()
            self.assertTrue(state["normal_mode"])
            self.assertFalse(state["restore_pending"])
            self.assertIsNone(state["stance"])
            self.assertEqual(state["respect_manual_gpu"], locked)
            self.assertFalse(state["include_hygiene"])
            self.assertFalse(state["autopilot"]["enabled"])
        self.gpu.request.assert_not_called()
        self.timer.set_period.assert_not_called()
        self.power.assert_not_called()
        self.svc._base_topology_step.assert_not_called()
        self.svc._run_hygiene_pass.assert_not_called()

    def test_restore_timer_failure_retains_originals_for_retry(self):
        self.svc.apply_stance("apex")
        self.timer.set_period.return_value = False
        result = self.normal()
        self.assertFalse(result["ok"])
        self.assertIn("Timer release unconfirmed", result["message"])
        self.assertFalse(self.state()["normal_mode"])
        self.assertTrue(self.state()["restore_pending"])
        self.assertTrue(self.state()["baseline_captured"])
        self.assertEqual(self.state()["stance"], "apex")
        self.timer.set_period.return_value = True
        self.assertTrue(self.normal()["ok"])
        self.timer.set_period.assert_called_with(False)
        self.assertIsNone(self.state()["stance"])
        self.assertFalse(self.state()["baseline_captured"])
        self.assertFalse(self.state()["restore_pending"])
        self.assertTrue(self.state()["normal_mode"])
        self.power.assert_not_called()
        self.gpu.request.assert_not_called()

    def test_manual_stances_and_autopilot_clear_normal(self):
        for stance in ("apex", "balanced", "cryo"):
            self.normal()
            self.svc.execute_direct_action("set_stance", options={"stance": stance})
            self.assertFalse(self.state()["normal_mode"])
            self.assertEqual(self.state()["stance"], stance)
        self.normal()
        with patch.object(self.svc.autopilot, "enable"):
            self.svc.set_autopilot(True)
        self.assertFalse(self.state()["normal_mode"])

    def test_automatic_apex_keeps_stock_and_normal_issues_no_gpu_job(self):
        self.svc._gpu_policy(False)
        self.svc.autopilot._enabled = True
        self.svc._apply_and_record("apex", source="autopilot")
        self.assertTrue(self.normal()["ok"])
        self.gpu.request.assert_called_once_with(
            {"action": "preset", "profile": "Stock", "acknowledge_risk": True})
        self.assertFalse(self.state()["respect_manual_gpu"])

    def test_inflight_autopilot_cannot_reapply_after_normal(self):
        self.svc.autopilot._enabled = True
        self.svc._gpu_policy(False)
        def next_frame(**kwargs):
            self.normal()
            return {"gpu_util": 90}
        self.svc.flight.latest_frame.side_effect = next_frame
        self.svc.autopilot._evaluate()
        self.assertTrue(self.state()["normal_mode"])
        self.assertIsNone(self.state()["stance"])
        self.svc._base_power_step.assert_not_called()
        self.gpu.request.assert_not_called()

    @unittest.skipUnless(ancilla.os.name == "nt", "Win32 power API")
    def test_failed_or_unverified_power_restore_is_retryable(self):
        self.svc.apply_stance("balanced")
        self.active.return_value = "different"
        self.power.return_value = 5
        self.assertFalse(self.normal()["ok"])
        self.power.return_value = 0
        self.assertFalse(self.normal()["ok"])
        self.assertTrue(self.state()["restore_pending"])
        self.active.side_effect = ["different", self.guid, self.guid]
        self.assertTrue(self.normal()["ok"])
        self.assertEqual(self.power.call_count, 3)

    @unittest.skipUnless(ancilla.os.name == "nt", "Win32 steering API")
    def test_partial_process_restore_retries_only_unresolved_fields(self):
        self.svc.apply_stance("cryo")
        self.svc._touched = {12: {"created": 1, "affinity": 7, "ecoqos": None, "priority": 9},
                             15: {"created": 2, "priority": 4}}
        with patch.object(ancilla.psutil, "Process") as process, patch.object(ancilla, "kernel32"), \
             patch.object(ancilla, "_open_proc_steering", return_value=22), \
             patch.object(ancilla, "_set_affinity", return_value=True) as affinity, \
             patch.object(ancilla, "_set_ecoqos", side_effect=[False, True]) as eco:
            process.return_value.create_time.return_value = 1
            self.assertFalse(self.normal()["ok"])
            self.assertEqual(self.svc._touched, {12: {"created": 1, "ecoqos": None}})
            self.assertTrue(self.normal()["ok"])
            affinity.assert_called_once_with(22, 7)
            process.return_value.nice.assert_called_once_with(9)
            self.assertEqual(eco.call_count, 2)
            eco.assert_called_with(22, None)
            self.assertEqual(self.svc._touched, {})

    @unittest.skipUnless(ancilla.os.name == "nt", "Win32 steering API")
    def test_ecoqos_returns_to_windows_and_preserves_other_flags(self):
        flags = [4, 4]
        def read(handle, kind, state, size):
            self.assertEqual(size, ancilla.ctypes.sizeof(ancilla._POWER_THROTTLING_STATE))
            state._obj.ControlMask, state._obj.StateMask = flags
            return True
        def write(handle, kind, state, size):
            flags[:] = [state._obj.ControlMask, state._obj.StateMask]
            return True
        with patch.object(ancilla, "kernel32") as kernel, patch.object(ancilla.psutil, "Process") as proc:
            kernel.GetProcessInformation.side_effect = read
            kernel.SetProcessInformation.side_effect = write
            proc.return_value.pid = 10
            self.assertTrue(self.svc._steer_process(10, True))
            self.assertEqual(flags, [5, 5])
            self.assertTrue(self.normal()["ok"])
            self.assertEqual(flags, [4, 4])
            proc.return_value.nice.assert_not_called()
            kernel.SetProcessAffinityMask.assert_not_called()


@unittest.skipUnless(ancilla.os.name == "nt", "Win32 timer API")
class TimerTests(unittest.TestCase):
    def test_timer_release_acknowledged_on_owning_thread(self):
        with patch.object(ancilla, "winmm") as api:
            api.timeBeginPeriod.return_value = 0
            api.timeEndPeriod.side_effect = [97, 0]
            worker = ancilla.TimerResolutionWorker()
            try:
                self.assertTrue(worker.set_period(True))
                self.assertFalse(worker.set_period(False))
                self.assertTrue(worker.active)
                self.assertTrue(worker.set_period(False))
                self.assertFalse(worker.active)
            finally:
                worker.teardown()
