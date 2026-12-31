"""Automatic tuner HTTP/lifecycle checks with fake controllers only."""
import http.client
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "portable_backend"))
import portable_monitor as monitor
import ancilla_service


class FakeTuner:
    token = "tuner-token"

    def __init__(self):
        self.active = False
        self.requests = []
        self.snapshots = []
        self.released = True

    def is_active(self):
        return self.active

    def snapshot(self, include_token=False):
        self.snapshots.append(include_token)
        value = {"schema": 1, "plan_id": "fixture-plan", "devices": [{"uuid": "GPU-A"}, {"uuid": "GPU-B"}],
                 "operation": {"active": self.active}}
        if include_token:
            value["request_token"] = self.token
        return value

    def request(self, payload):
        if set(payload) - {"action", "plan_id", "acknowledge_risk", "acknowledge_upper_power", "include_hygiene"}:
            raise ValueError("Unexpected fields")
        if payload.get("action") not in {"start", "fans", "cancel", "reset"}:
            raise ValueError("Invalid action")
        self.requests.append(payload)
        return {"ok": True, "started": True, "operation": {"active": True}}

    def close(self):
        return self.released


class TunerHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tuner = FakeTuner()
        self.gpu, self.fans, self.ancilla = Mock(), Mock(), Mock()
        self.gpu.token, self.fans.token, self.ancilla.token = "gpu-token", "fan-token", "ancilla-token"
        self.gpu.request.return_value = {"state": "QUEUED"}
        self.gpu.close.return_value = True
        self.ancilla.request_gpu_control.return_value = {"state": "QUEUED"}
        self.ancilla.execute_direct_action.return_value = {"ok": True}
        self.ancilla.unified_tune_state.return_value = {"active": False}
        self.ancilla._unified_thread = None
        self.runtime = SimpleNamespace(tuner=self.tuner, gpu=self.gpu, fans=self.fans,
                                       ancilla=self.ancilla, ancilla_note=None, app_token="app-token",
                                       control_command_lock=threading.RLock())
        self.server = monitor.Server(("127.0.0.1", 0), monitor.handler_for(self.runtime, 0))
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = monitor.handler_for(self.runtime, self.port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path="/api/tuner/command", payload=None, method="POST", headers=None, raw=None):
        values = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}",
                  "Content-Type": "application/json", "X-Deus-Tuner-Token": self.tuner.token,
                  "X-Deus-Token": self.gpu.token, "X-Deus-Fan-Token": self.fans.token,
                  "X-Deus-Ancilla-Token": self.ancilla.token, "X-Deus-App-Token": "app-token"}
        for key, value in (headers or {}).items():
            if value is None:
                values.pop(key, None)
            else:
                values[key] = value
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = raw if raw is not None else (json.dumps(payload) if payload is not None else None)
        conn.request(method, path, body=body, headers=values)
        response = conn.getresponse()
        result = response.status, json.loads(response.read())
        conn.close()
        return result

    def test_local_plan_returns_all_devices_and_token_without_starting(self):
        status, data = self.request("/api/tuner", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["devices"]), 2)
        self.assertEqual(data["request_token"], "tuner-token")
        self.assertEqual(self.tuner.snapshots, [True])
        self.assertFalse(self.tuner.requests)
        self.assertEqual(self.request("/api/tuner", method="GET", headers={"Host": "remote.invalid"})[0], 403)
        self.assertEqual(self.tuner.snapshots, [True])

    def test_host_origin_and_exact_token_are_required(self):
        for headers in ({"Host": "remote.invalid"}, {"Origin": "https://remote.invalid"},
                        {"Origin": None}, {"X-Deus-Tuner-Token": "wrong"}, {"X-Deus-Tuner-Token": None}):
            self.assertEqual(self.request(payload={"action": "fans", "acknowledge_risk": True}, headers=headers)[0], 403)
        self.assertFalse(self.tuner.requests)

    def test_json_object_size_and_schema_rejected_before_dispatch(self):
        for raw in ("[]", "null", "not json", "{" + " " * 600 + "}"):
            self.assertEqual(self.request(raw=raw)[0], 400)
        self.assertEqual(self.request(payload={"action": "start"}, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request(payload={"action": "start", "device": "GPU-A"})[0], 400)
        self.assertFalse(self.tuner.requests)

    def test_start_defaults_to_coordinator_inventory_not_ui_selected_gpu(self):
        payload = {"action": "start", "plan_id": "fixture-plan", "acknowledge_risk": True, "acknowledge_upper_power": True}
        self.assertEqual(self.request(payload=payload)[0], 202)
        self.assertEqual(self.tuner.requests, [payload])
        self.gpu.request.assert_not_called()

    def test_existing_legacy_worker_blocks_new_fleet_even_after_active_flag_clears(self):
        for active, alive in ((True, False), (False, True)):
            self.ancilla.unified_tune_state.return_value = {"active": active}
            self.ancilla._unified_thread = Mock(is_alive=Mock(return_value=alive))
            for action in ("start", "fans", "reset"):
                status, data = self.request(payload={"action": action, "plan_id": "fixture-plan", "acknowledge_risk": True})
                self.assertEqual(status, 409, data)
        self.assertFalse(self.tuner.requests)
        self.assertEqual(self.request(payload={"action": "cancel"})[0], 202)

    def test_legacy_writes_blocked_while_fleet_active_and_cancel_redirected(self):
        self.tuner.active = True
        for path, payload in (("/api/gpu/command", {"action": "fan_auto", "acknowledge_risk": True}),
                              ("/api/gpu/command", {"action": "reset", "acknowledge_risk": True}),
                              ("/api/fans/preset", {"preset": "Regular"}),
                              ("/api/ancilla/command", {"action": "set_stance", "stance": "cryo"}),
                              ("/api/ancilla/command", {"text": "set fans to turbo"})):
            status, data = self.request(path, payload)
            self.assertEqual(status, 409, data)
        self.gpu.request.assert_not_called()
        self.fans.request.assert_not_called()
        self.ancilla.request_gpu_control.assert_not_called()
        self.ancilla.execute_direct_action.assert_not_called()
        self.assertEqual(self.request("/api/gpu/command", {"action": "cancel"})[0], 202)
        self.assertEqual(self.request("/api/ancilla/command", {"action": "cancel_unified_tune"})[0], 200)
        self.assertEqual(self.tuner.requests, [{"action": "cancel"}, {"action": "cancel"}])

    def test_read_only_status_and_legacy_idle_actions_remain_available(self):
        self.tuner.active = True
        self.assertEqual(self.request("/api/ancilla/command", {"action": "get_base_state"})[0], 200)
        self.tuner.active = False
        payload = {"action": "fan_max", "acknowledge_risk": True}
        self.assertEqual(self.request("/api/gpu/command", payload)[0], 202)
        self.ancilla.request_gpu_control.assert_called_once_with(payload)

    def test_exit_releases_auxiliary_before_primary_and_reports_unconfirmed_release(self):
        calls = []
        self.tuner.close = lambda: calls.append("auxiliary") or False
        self.gpu.close.side_effect = lambda: calls.append("primary") or True
        status, data = self.request("/api/app/exit", {})
        self.assertEqual(status, 200)
        self.assertFalse(data["controller_released"])
        self.assertEqual(calls, ["auxiliary", "primary"])

    def test_fleet_start_admission_waits_for_legacy_dispatch(self):
        entered, release, start_done = threading.Event(), threading.Event(), threading.Event()
        responses = []
        def legacy_request(_preset):
            entered.set()
            self.assertTrue(release.wait(3))
            return {"state": "WAITING_FOR_WINDOWS"}
        self.fans.request.side_effect = legacy_request
        legacy = threading.Thread(target=lambda: responses.append(self.request("/api/fans/preset", {"preset": "Turbo"})))
        def start():
            responses.append(self.request(payload={"action": "start", "plan_id": "fixture-plan", "acknowledge_risk": True}))
            start_done.set()
        fleet = threading.Thread(target=start)
        legacy.start()
        try:
            self.assertTrue(entered.wait(2))
            fleet.start()
            self.assertFalse(start_done.wait(.15))
            self.assertFalse(self.tuner.requests)
        finally:
            release.set()
            legacy.join(3)
            if fleet.ident is not None:
                fleet.join(3)
        self.assertEqual([response[0] for response in responses], [202, 202])


class AncillaAutomationGuardTests(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(ancilla_service.AncillaService)
        self.service.automation_busy = lambda: True
        self.service._mode_lock = threading.RLock()
        self.service._record_event = lambda value: value
        self.service.gpu = Mock()
        self.service.fans = Mock()
        self.service.engine = Mock()

    def test_conflicting_entrypoints_refuse_before_hardware_access(self):
        for name, args in (("request_gpu_control", ({"action": "fan_auto"},)),
                           ("set_normal_mode", ()), ("restore_baseline", ()),
                           ("run_unified_tune", ({},)), ("restore_all", ()),
                           ("set_autopilot", (True,)),
                           ("execute_direct_action", ("set_gpu_lock", None, {"respect_manual_gpu": False}))):
            with self.assertRaisesRegex(RuntimeError, "Automatic GPU tuning"):
                getattr(self.service, name)(*args)
        self.service.gpu.request.assert_not_called()
        self.service.fans.request.assert_not_called()

    def test_inflight_autopilot_stance_skips_and_owner_worker_can_proceed(self):
        self.assertFalse(self.service.apply_stance("cryo", source="autopilot")["ok"])
        self.service.automation_busy = lambda: False
        self.service._apply_stance_locked = Mock(return_value={"ok": True})
        self.assertTrue(self.service.apply_stance("apex", source="automatic_tuner")["ok"])

    def test_voice_fan_write_refused_but_hardware_question_remains_read_only(self):
        blocked = self.service.execute_command("set fans to turbo", source="voice", asr_confidence=.99)
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["decision"], "ACTION_REFUSED")
        self.service.fans.request.assert_not_called()
        self.service.gpu.snapshot.return_value = {"sample": {"name": "fixture", "temperature_c": 30, "fans": {"values": []}}}
        self.service.fans.snapshot.return_value = {"available": True}
        answer = self.service.execute_command("Are the GPU fans on?")
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["intent"], "hardware_status")


class RuntimeCleanupTests(unittest.TestCase):
    def test_stop_orders_fleet_before_ancilla_and_primary(self):
        calls = []
        runtime = object.__new__(monitor.Runtime)
        runtime.ai_history = SimpleNamespace(stop=threading.Event())
        runtime.tuner = SimpleNamespace(close=lambda: calls.append("fleet"))
        runtime.ancilla = SimpleNamespace(stop=lambda: calls.append("ancilla"))
        runtime.gpu = SimpleNamespace(stop=threading.Event(), close=lambda: calls.append("primary"))
        runtime.telemetry = SimpleNamespace(stop=threading.Event())
        runtime.system = SimpleNamespace(stop=threading.Event())
        with patch.object(monitor.threading, "enumerate", return_value=[]):
            runtime.stop()
        self.assertEqual(calls, ["fleet", "ancilla", "primary"])

    def test_auxiliary_release_error_does_not_skip_remaining_cleanup(self):
        runtime = object.__new__(monitor.Runtime)
        runtime.ai_history = SimpleNamespace(stop=threading.Event())
        runtime.tuner = Mock()
        runtime.tuner.close.side_effect = OSError("fixture release failure")
        runtime.ancilla = Mock()
        runtime.gpu = SimpleNamespace(stop=threading.Event(), close=Mock())
        runtime.telemetry = SimpleNamespace(stop=threading.Event())
        runtime.system = SimpleNamespace(stop=threading.Event())
        with patch.object(monitor.threading, "enumerate", return_value=[]):
            runtime.stop()
        runtime.ancilla.stop.assert_called_once()
        runtime.gpu.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
