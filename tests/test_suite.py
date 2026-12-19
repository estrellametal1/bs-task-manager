import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
"""Fixture-only tests: no administrator/GPU writes, no tuning workload."""
import copy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import gpu_backend
from gpu_control import GPUControl
from gpu_policy import apply_transaction, current_settings, matches, settings_for_preset, validate_settings
from gpu_broker import atomic, parent_alive, tune

PROBE = {"available": True, "uuid": "fixture", "driver": "fixture", "temperature_c": 39, "utilization_percent": 0,
         "core_offset": {"current": 0, "min": -1000, "max": 1000},
         "memory_offset": {"current": 0, "min": -2000, "max": 6000},
         "power": {"current_w": 450, "default_w": 450, "limits_w": [150, 480]},
         "fans": {"limits_percent": [30, 100], "values": [{"index": 0, "duty": 0, "policy": 0}, {"index": 1, "duty": 0, "policy": 0}]}}


class FakeGPU:
    def __init__(self):
        self.value = copy.deepcopy(PROBE); self.fail = None; self.calls = []
    def probe(self): return copy.deepcopy(self.value)
    def set_offset(self, name, value):
        self.calls.append((name, value))
        if self.fail == name:
            self.fail = None; raise RuntimeError("injected driver rejection")
        self.value["core_offset" if name == "core_offset_mhz" else "memory_offset"]["current"] = value
    def set_power(self, watts): self.calls.append(("power", watts)); self.value["power"]["current_w"] = watts
    def set_fans(self, duty):
        self.calls.append(("fans", duty))
        for f in self.value["fans"]["values"]:
            f["policy"], f["duty"] = (0, 0) if duty is None else (1, duty)


class PolicyTests(unittest.TestCase):
    def setUp(self): self.stock = settings_for_preset("Stock", PROBE)
    def test_stock(self): self.assertTrue(matches(self.stock, PROBE))
    def test_factory_power_ceiling(self):
        for power in [451, 480, 149, float("nan"), float("inf"), True]:
            with self.subTest(power=power), self.assertRaises(ValueError): validate_settings({**self.stock, "power_limit_w": power}, PROBE)
    def test_voltage_unknown_rejected(self):
        with self.assertRaises(ValueError): validate_settings({**self.stock, "voltage": 1}, PROBE)
    def test_conservative_clock_bounds(self):
        for field, value in [("core_offset_mhz", 151), ("core_offset_mhz", -251), ("memory_offset_mhz", 501), ("memory_offset_mhz", 1.2), ("core_offset_mhz", True)]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError): validate_settings({**self.stock, field: value}, PROBE)
    def test_manual_fan_bounds(self):
        for duty in [0, 30, 49, 101, True, None]:
            with self.subTest(duty=duty), self.assertRaises(ValueError): validate_settings({**self.stock, "fan_mode": "manual", "fan_percent": duty}, PROBE)
    def test_manual_fan_allowed(self):
        for duty in [50, 70, 100]: validate_settings({**self.stock, "fan_mode": "manual", "fan_percent": duty}, PROBE)
    def test_auto_no_duty(self):
        with self.assertRaises(ValueError): validate_settings({**self.stock, "fan_percent": 50}, PROBE)
    def test_transaction_readback(self):
        gpu=FakeGPU(); result=apply_transaction(gpu,{**self.stock,"core_offset_mhz":30})
        self.assertEqual(result["state"], "APPLIED_READBACK_VERIFIED"); self.assertEqual(gpu.value["core_offset"]["current"],30)
    def test_driver_reject_rollback(self):
        gpu=FakeGPU();gpu.fail="memory_offset_mhz";result=apply_transaction(gpu,{**self.stock,"core_offset_mhz":30})
        self.assertEqual(result["state"],"FAILED");self.assertEqual(result["rollback"]["state"],"ROLLED_BACK");self.assertTrue(matches(self.stock,gpu.probe()))
    def test_readback_mismatch_rollback(self):
        gpu=FakeGPU();old=gpu.set_offset
        def ignore(name,value): old(name, 0 if value else value)
        gpu.set_offset=ignore;result=apply_transaction(gpu,{**self.stock,"core_offset_mhz":30})
        self.assertEqual(result["state"],"FAILED");self.assertEqual(result["rollback"]["state"],"ROLLED_BACK")
    def test_presets_no_guessed_OC(self):
        for name in ["Stock","Gaming","Developing","Science","Math","Quiet"]:
            v=settings_for_preset(name,PROBE);self.assertEqual(v["core_offset_mhz"],0);self.assertEqual(v["memory_offset_mhz"],0);validate_settings(v,PROBE)
    def test_no_unknown_preset(self):
        with self.assertRaises(ValueError):settings_for_preset("extreme",PROBE)
    def test_mixed_policies_not_restorable(self):
        p=copy.deepcopy(PROBE);p["fans"]["values"][1]["policy"]=1
        with self.assertRaises(ValueError):current_settings(p)
    def test_no_silent_nvml_success(self):
        g=object.__new__(gpu_backend.NvidiaGPU);g.handle=None
        with patch.object(gpu_backend.n,"_nvmlGetFunctionPointer",return_value=lambda *a:gpu_backend.n.NVML_ERROR_NO_PERMISSION):
            with self.assertRaises(gpu_backend.n.NVMLError):g.offset(gpu_backend.n.NVML_CLOCK_GRAPHICS,15)
    def test_no_unknown_domain(self):
        with self.assertRaises(ValueError):object.__new__(gpu_backend.NvidiaGPU).set_offset("voltage",5)


class BridgeTests(unittest.TestCase):
    def test_readonly_construction(self):
        with patch("gpu_control.subprocess.Popen") as spawn:
            control=GPUControl();self.assertIsNone(control.directory);self.assertEqual(control.snapshot()["controller"]["state"],"NOT_ENABLED");spawn.assert_not_called()
    def test_token_not_in_public_snapshot(self):
        control=GPUControl();self.assertNotIn("request_token",control.snapshot());self.assertEqual(control.snapshot(True)["request_token"],control.token)
    def test_commands_require_enabled(self):
        control=GPUControl()
        with self.assertRaises(ValueError):control.request({"action":"apply","acknowledge_risk":True})
    def test_reject_unknown_fields(self):
        with self.assertRaises(ValueError):GPUControl().request({"action":"enable","shell":"calc"})
    def test_atomic_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"STATUS.json";atomic(path,{"state":"test"});self.assertEqual(json.loads(path.read_text())["state"],"test");self.assertFalse(path.with_suffix(".json.tmp").exists())
    def test_pid_reuse_rejected(self):
        with patch("gpu_broker.psutil.Process") as p:
            p.return_value.create_time.return_value=100;self.assertFalse(parent_alive({"parent_pid":1,"parent_created":101}))
    def test_tuner_refuses_hot_or_busy(self):
        with tempfile.TemporaryDirectory() as folder:
            for field,v in [("temperature_c",65),("utilization_percent",11)]:
                g=FakeGPU();g.value[field]=v
                with self.subTest(field=field),self.assertRaises(ValueError):tune(g,{},Path(folder),{"profile":"Gaming"},lambda x:None)
                self.assertEqual(g.calls,[])
    def test_tuner_refuses_nonstock(self):
        g=FakeGPU();g.value["core_offset"]["current"]=15
        with self.assertRaises(ValueError):tune(g,{},Path("."),{"profile":"Gaming"},lambda x:None)
        self.assertEqual(g.calls,[])
    def test_tuner_not_on_unsupported_profile(self):
        with self.assertRaises(ValueError):tune(FakeGPU(),{},Path("."),{"profile":"Quiet"},lambda x:None)
    def test_tuning_fixture_and_stock_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            directory=Path(folder);g=FakeGPU();spec={"trial_python":sys.executable,"trial_python_sha256":hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest(),"source_pins":{}}
            class Proc:
                def __init__(self,args,**kwargs):
                    output=Path(args[-1]); off=int(output.stem.split('_')[-2]);atomic(output,{"correct":True,"precision":"fp32","kernel_seconds_median":1-off/1000})
                    self.returncode=0
                def poll(self):return 0
            with patch("gpu_broker.competing_controller",return_value=[]),patch("gpu_broker.parent_alive",return_value=True),patch("gpu_broker.subprocess.Popen",side_effect=Proc):
                result=tune(g,spec,directory,{"profile":"Gaming","id":"a"*32},lambda x:None)
            self.assertEqual(len(result["trials"]),12);self.assertEqual(result["selected_core_offset_mhz"],45);self.assertFalse(result["scientific_authority_qualified"]);self.assertTrue(matches(settings_for_preset("Stock",PROBE),g.probe()))
    def test_tuning_failure_restores_stock(self):
        with tempfile.TemporaryDirectory() as folder:
            g=FakeGPU();spec={"trial_python":sys.executable,"trial_python_sha256":hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest(),"source_pins":{}}
            with patch("gpu_broker.competing_controller",return_value=[]),patch("gpu_broker.parent_alive",return_value=True),patch("gpu_broker.subprocess.Popen",side_effect=RuntimeError("fixture crash")):
                with self.assertRaises(RuntimeError):tune(g,spec,Path(folder),{"profile":"Gaming","id":"b"*32},lambda x:None)
            self.assertTrue(matches(settings_for_preset("Stock",PROBE),g.probe()))


if __name__ == "__main__":unittest.main(verbosity=2)
