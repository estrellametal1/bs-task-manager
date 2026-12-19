"""Hardware-independent tests for the public control surface."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "portable_backend"))
import ancilla_service
import gpu_backend
import gpu_broker
import gpu_control
import gpu_policy
import gpu_trial
from platform_review import Review
from test_suite import FakeGPU


class Controls(unittest.TestCase):
    def test_zero_one_two_devices(self):
        with patch.object(gpu_backend, "n") as driver:
            driver.nvmlDeviceGetHandleByIndex.side_effect = lambda i: i
            driver.nvmlDeviceGetUUID.side_effect = lambda i: "GPU-"+str(i)
            driver.nvmlDeviceGetName.return_value = "same model"
            for count in range(3):
                driver.nvmlDeviceGetCount.return_value = count
                devices = gpu_backend.enumerate_devices()
                self.assertEqual([d["uuid"] for d in devices], ["GPU-"+str(i) for i in range(count)])
            self.assertEqual(driver.nvmlShutdown.call_count, 3)

    def test_device_switch_invalidates_previous_sample(self):
        c = gpu_control.GPUControl()
        c.devices = [{"uuid": "a"}, {"uuid": "b"}]
        c.sample = FakeGPU().probe()
        c.history.append(c.sample)
        c.request({"action": "select", "device": "b"})
        self.assertEqual(c.target, "b")
        self.assertFalse(c.sample["available"])
        self.assertFalse(c.history)
        with self.assertRaises(ValueError):
            c.select("unknown")
        c.directory = Path("controller")
        with self.assertRaises(ValueError):
            c.select("a")

    def test_exit_requires_final_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            c = gpu_control.GPUControl()
            c.directory = Path(root)
            status = c.directory/"STATUS.json"
            status.write_text('{"state":"READY"}')
            self.assertFalse(c.close(timeout=0))
            self.assertTrue((c.directory/"STOP").exists())
            self.assertTrue((c.directory/"CANCEL").exists())
            with self.assertRaises(ValueError):
                c.request({"action":"enable"})
            status.write_text('{"state":"STOPPED"}')
            self.assertFalse(c.close(timeout=0))
            (c.directory/"CLOSED.json").write_text("{}")
            self.assertTrue(c.close(timeout=0))

    def test_unfinished_session_is_per_gpu(self):
        with tempfile.TemporaryDirectory() as root:
            d = Path(root)/"session_test"
            d.mkdir()
            (d/"SPEC.json").write_text(json.dumps({"uuid":"a"}))
            self.assertFalse(gpu_control.unfinished_session(Path(root), "a"))
            (d/"BEFORE_test.json").touch()
            self.assertTrue(gpu_control.unfinished_session(Path(root), "a"))
            self.assertFalse(gpu_control.unfinished_session(Path(root), "b"))
            (d/"CLOSED.json").touch()
            self.assertFalse(gpu_control.unfinished_session(Path(root), "a"))

    def test_stale_telemetry(self):
        c = gpu_control.GPUControl()
        c.sample = FakeGPU().probe()
        c.last_probe = time.monotonic()-60
        with patch.object(gpu_control.subprocess, "Popen") as start:
            self.assertFalse(c.snapshot()["sample"]["available"])
            with self.assertRaises(ValueError):
                c.enable()
            start.assert_not_called()

    def test_missing_offsets_leave_cooling_available(self):
        gpu = FakeGPU()
        del gpu.value["core_offset"]
        result = gpu_broker.set_cooling(gpu, gpu.probe(), True)
        self.assertEqual(result["state"], "APPLIED_READBACK_VERIFIED")
        self.assertEqual(gpu.calls, [("fans", 100)])

    def test_restore_owned_does_not_write_unrelated_controls(self):
        gpu = FakeGPU()
        original = gpu_policy.current_settings(gpu.probe())
        gpu.set_offset("core_offset_mhz", 30)
        applied = gpu_policy.current_settings(gpu.probe())
        gpu.calls.clear()
        gpu_broker.restore_owned(gpu, original, applied)
        self.assertEqual(gpu.calls, [("core_offset_mhz", 0)])
        self.assertEqual(gpu_policy.current_settings(gpu.probe()), original)

    def test_recovery_detects_external_control(self):
        gpu = FakeGPU()
        original = gpu_policy.current_settings(gpu.probe())
        gpu.set_offset("core_offset_mhz", 30)
        applied = gpu_policy.current_settings(gpu.probe())
        gpu.set_offset("core_offset_mhz", 15)
        gpu.calls.clear()
        with self.assertRaises(gpu_broker.RecoveryRequired):
            gpu_broker.restore_owned(gpu, original, applied)
        self.assertFalse(gpu.calls)

    def test_matrices_match_independent_reference(self):
        for prec, fmt in gpu_trial.FORMATS.items():
            a, b, expected = gpu_trial.fixture(prec, 8)
            in_size = struct.calcsize(fmt)
            out_fmt = "d" if prec == "fp64" else "f"
            for i, j in ((0,0), (1,511), (3,149), (7,22)):
                ref = sum(struct.unpack_from(fmt, a, (512*i+k)*in_size)[0] *
                          struct.unpack_from(fmt, b, (512*k+j)*in_size)[0] for k in range(512))
                self.assertEqual(ref, struct.unpack_from(out_fmt, expected, (512*i+j)*struct.calcsize(out_fmt))[0])

    def test_no_hardware_writes_for_questions_and_negation(self):
        svc = object.__new__(ancilla_service.AncillaService)
        svc._record_event = lambda x: x
        svc.engine = Mock()
        svc.engine.route.return_value = {"decision":"EXECUTE","intent":"set_fan_preset"}
        svc.gpu, svc.fans = Mock(), Mock()
        svc.gpu.snapshot.return_value = {"sample":FakeGPU().probe()}
        for query in ("Are the fans on turbo?", "Don't set the fans to turbo", "Set fans to turbo?",
                      "What is the GPU power limit?", "How do I overclock?", "show voltage",
                      "please do not apply full blast", "is the CPU fan working"):
            result = svc.execute_command(query)
            self.assertEqual(result["intent"], "hardware_status", query)
        svc.execute_command("set fans to turbo", source="voice", asr_confidence=.3)
        svc.fans.request.assert_not_called()
        svc.gpu.request.assert_not_called()
        svc.execute_command("Ancilla, set ASUS fans to Turbo", source="voice", asr_confidence=.97)
        svc.fans.request.assert_called_once_with("Turbo")

    def test_inventory_baseline_and_reboot(self):
        with tempfile.TemporaryDirectory() as folder:
            obj = Review(folder)
            obj.last_refresh = time.monotonic()
            with self.assertRaises(ValueError):
                obj.snapshot({}, True)
            table = {"providers":{"cim":{"data":{key:{"data":[{field:"fixture"}]} for key,field in
                     [("cpu","Name"),("baseboard","Product"),("bios","SMBIOSBIOSVersion")]}},
                     "memory":{"data":{"slots":[{"capacity_bytes":32*2**30}]}}}}
            self.assertEqual(obj.snapshot(table, True)["changes"], [])
            obj.boot += 300
            table["providers"]["memory"]["data"]["slots"].append({"capacity_bytes":16*2**30})
            snap = obj.snapshot(table)
            self.assertTrue(snap["rebooted"])
            self.assertEqual(snap["changes"], ["slots"])
            self.assertEqual(len(snap["prior"]["hardware"]["slots"]), 1)
            obj.file.write_text("{}")
            self.assertIn("unreadable", obj.snapshot(table)["error"])


if __name__ == "__main__":
    unittest.main()
