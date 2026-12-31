import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
"""Mocked control qualification: NEVER changes a real fan in this test suite."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import fan_control as fan
import portable_monitor as monitor


class FanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.binary = self.directory / "vendor.exe"
        self.binary.write_bytes(b"fixture only")
        self.store = self.directory / "FanStore.xml"
        self.write_curve(255)
        self.config = {"store": str(self.store), "pins": {str(self.binary): hashlib.sha256(self.binary.read_bytes()).hexdigest()}}
        self.executor = Mock(return_value={"status": "EXITED", "exit_code": 0, "pid": 123})
        self.control = fan.FanController(self.config, self.directory, self.executor)

    def tearDown(self):
        self.temp.cleanup()

    def write_curve(self, duty):
        self.store.write_text(f'<root><fan key="0"><curvedata><point><x>30</x><y>{duty}</y></point></curvedata></fan></root>')

    def finish(self, preset, outcome, update=None):
        job = {"id": "fixture", "requested_preset": preset, "state": "WAITING_FOR_WINDOWS"}
        self.control.guard.write_text("fixture")
        def execute(mode):
            self.assertEqual(mode, fan.PRESETS[preset])
            if update is not None:
                previous = self.store.stat().st_mtime_ns
                self.write_curve(update)
                os.utime(self.store, ns=(previous+1000000, previous+1000000))
            return outcome
        self.control.executor = execute
        with patch.object(fan.time, "sleep"):
            self.control.complete(job)
        return self.control.snapshot()["last_request"]

    def test_vendor_mapping_is_allowlisted(self):
        self.assertEqual(fan.PRESETS, {"Regular": "2", "Turbo": "1", "Full Blast": "0"})

    def test_vendor_child_uses_inbox_ps51_modules_without_global_env_change(self):
        kernel = Mock()
        kernel.CreateMutexW.return_value = 123
        kernel.WaitForSingleObject.return_value = 0
        output = SimpleNamespace(returncode=0, stdout='{"status":"EXITED","exit_code":0}')
        with patch.dict(os.environ, {"PSModulePath": "wrong-PS7-path"}), \
             patch.object(fan.ctypes, "WinDLL", return_value=kernel), \
             patch.object(fan.subprocess, "run", return_value=output) as run:
            result = self.control.execute_vendor("0")
            self.assertEqual(result["exit_code"], 0)
            self.assertTrue(run.call_args.kwargs["env"]["PSModulePath"].endswith("WindowsPowerShell\\v1.0\\Modules"))
            self.assertEqual(os.environ["PSModulePath"], "wrong-PS7-path")
            self.assertEqual(run.call_args.kwargs["timeout"], 90)
            self.assertIn("Get-AuthenticodeSignature", run.call_args.args[0][-1])

    def test_startup_and_snapshot_do_not_select_a_preset(self):
        snapshot = self.control.snapshot(True)
        self.executor.assert_not_called()
        self.assertTrue(snapshot["available"])
        self.assertFalse(snapshot["automatic_control"])
        self.assertFalse(snapshot["live_preset_identity_available"])
        self.assertIsNone(snapshot["last_request"])

    def test_bad_or_shell_like_modes_never_execute(self):
        for mode in ("Silent", "Full Blast; reboot", 0, None, [], "0"):
            with self.assertRaises(ValueError):
                self.control.request(mode)
        self.executor.assert_not_called()

    def test_changed_vendor_binary_disables_control(self):
        self.binary.write_bytes(b"changed")
        self.assertFalse(self.control.snapshot()["available"])
        with self.assertRaises(RuntimeError):
            self.control.request("Turbo")
        self.executor.assert_not_called()

    def test_unavailable_store_does_not_invent_fans(self):
        self.store.unlink()
        self.assertFalse(self.control.snapshot()["curve_readback"]["available"])

    def test_invalid_curve_is_not_readback(self):
        self.write_curve(999)
        self.assertFalse(fan.read_store(self.store)["available"])

    def test_full_blast_requires_fresh_full_duty_readback(self):
        result = self.finish("Full Blast", {"status": "EXITED", "exit_code": 0}, 255)
        self.assertEqual(result["state"], "FULL_DUTY_READBACK_CONFIRMED")
        self.assertFalse(self.control.guard.exists())

    def test_exit_zero_with_stale_store_is_not_verified(self):
        result = self.finish("Full Blast", {"status": "EXITED", "exit_code": 0})
        self.assertEqual(result["state"], "COMMAND_EXITED_READBACK_UNCONFIRMED")

    def test_regular_and_turbo_readback_does_not_invent_preset_identity(self):
        for preset in ("Regular", "Turbo"):
            result = self.finish(preset, {"status": "EXITED", "exit_code": 0}, 100)
            self.assertEqual(result["state"], "COMMAND_ACCEPTED_CURVES_READ_BACK")
            self.assertFalse(self.control.snapshot()["live_preset_identity_available"])

    def test_failed_vendor_command_is_not_success(self):
        result = self.finish("Full Blast", {"status": "EXITED", "exit_code": 250477278}, 255)
        self.assertEqual(result["state"], "FAILED")
        self.assertFalse(self.control.guard.exists())

    def test_cancelled_elevation_is_not_success(self):
        result = self.finish("Turbo", {"status": "CANCELLED", "error": "cancelled"})
        self.assertEqual(result["state"], "CANCELLED")

    def test_uncertain_command_blocks_retry(self):
        result = self.finish("Turbo", {"status": "UNCERTAIN", "error": "timeout"})
        self.assertEqual(result["state"], "UNCERTAIN")
        self.assertTrue(self.control.guard.exists())
        with self.assertRaises(RuntimeError):
            self.control.request("Turbo")

    def test_pending_request_survives_restart_without_retry(self):
        fan.save_atomic(self.control.receipt, {"state": "WAITING_FOR_WINDOWS"})
        reloaded = fan.FanController(self.config, self.directory, self.executor)
        self.assertEqual(reloaded.snapshot()["last_request"]["state"], "RECOVERY_REQUIRED")
        with self.assertRaises(RuntimeError):
            reloaded.request("Turbo")
        self.executor.assert_not_called()

    def test_second_controller_cannot_overwrite_active_guard(self):
        self.control.guard.write_text("active request")
        second = fan.FanController(self.config, self.directory, self.executor)
        with self.assertRaises(RuntimeError):
            second.request("Full Blast")
        self.assertEqual(self.control.guard.read_text(), "active request")

    def test_unexpected_executor_error_blocks_blind_retry(self):
        self.control.guard.write_text("pending")
        self.control.executor = Mock(side_effect=RuntimeError("unknown outcome"))
        self.control.complete({"id": "exception", "requested_preset": "Turbo"})
        self.assertEqual(self.control.snapshot()["last_request"]["state"], "UNCERTAIN")
        self.assertTrue(self.control.guard.exists())

    def test_receipts_are_written_before_vendor_and_results_preserved(self):
        captured = []
        done = threading.Event()
        def execute(mode):
            captured.append(json.loads(self.control.receipt.read_text()))
            done.set()
            return {"status": "CANCELLED"}
        self.control.executor = execute
        job = self.control.request("Turbo")
        self.assertTrue(done.wait(2))
        for thread in threading.enumerate():
            if thread.name.startswith("Thread") and thread is not threading.current_thread():
                thread.join(1)
        self.assertEqual(captured[0]["state"], "WAITING_FOR_WINDOWS")
        self.assertTrue((self.directory / f'FAN_REQUEST_{job["id"]}.json').is_file())
        self.assertTrue((self.directory / f'FAN_RESULT_{job["id"]}.json').is_file())


class FanHTTPTests(unittest.TestCase):
    def setUp(self):
        self.fans = Mock(token="fixture-token")
        self.fans.snapshot.return_value = {"available": True, "request_token": "fixture-token"}
        self.fans.request.return_value = {"state": "WAITING_FOR_WINDOWS"}
        self.runtime = Mock(fans=self.fans, tuner=None, control_command_lock=threading.RLock())
        self.runtime.health.return_value = {"user_fan_control": True}
        self.server = monitor.Server(("127.0.0.1", 0), monitor.handler_for(self.runtime, 0))
        self.port = self.server.server_port
        self.server.RequestHandlerClass = monitor.handler_for(self.runtime, self.port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def send(self, body='{"preset":"Turbo"}', extra=None, path="/api/fans/preset"):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json", "X-Deus-Fan-Token": "fixture-token"}
        if extra:
            headers.update(extra)
        self.client.request("POST", path, body, headers)
        response = self.client.getresponse()
        value = json.loads(response.read())
        self.assertEqual(response.getheader("X-Frame-Options"), "DENY")
        return response.status, value

    def test_valid_request_is_asynchronous_and_not_fake_applied_state(self):
        status, data = self.send()
        self.assertEqual(status, 202)
        self.assertEqual(data["state"], "WAITING_FOR_WINDOWS")
        self.fans.request.assert_called_once_with("Turbo")

    def test_cross_origin_missing_origin_bad_host_and_bad_token_are_denied(self):
        for extra in ({"Origin": "http://evil.example"}, {"Origin": ""}, {"Host": "evil.example"}, {"X-Deus-Fan-Token": "wrong"}, {"X-Deus-Fan-Token": "ÿ"}):
            self.assertEqual(self.send(extra=extra)[0], 403)
        self.fans.request.assert_not_called()

    def test_no_science_or_arbitrary_control_endpoints(self):
        for path in ("/api/stop", "/api/fans/curve", "/api/install", "/api/fans/preset?cmd=evil"):
            self.assertEqual(self.send(path=path)[0], 404)
        self.fans.request.assert_not_called()

    def test_bounded_json_and_no_extra_arguments(self):
        for body in ("[]", "not-json", '{"preset":"Turbo","path":"evil"}', "x"*257):
            self.assertEqual(self.send(body=body)[0], 400)
        self.assertEqual(self.send(extra={"Content-Type": "text/plain"})[0], 415)
        self.fans.request.assert_not_called()

    def test_overlapping_or_unqualified_requests_are_reported(self):
        self.fans.request.side_effect = RuntimeError("busy")
        self.assertEqual(self.send()[0], 409)

    def test_health_truthfully_distinguishes_science_and_fan_control(self):
        self.client.request("GET", "/api/health")
        response = self.client.getresponse()
        data = json.loads(response.read())
        self.assertTrue(data["user_fan_control"])
        self.assertNotIn("read_only", data)

    def test_get_fans_never_invokes_control(self):
        self.client.request("GET", "/api/fans")
        response = self.client.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["request_token"], "fixture-token")
        self.fans.request.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
