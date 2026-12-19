import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
from unittest.mock import patch

import gpu_broker as broker
from gpu_control import GPUControl
from gpu_policy import apex_authority
from test_gpu_ai_work import SimulatedSweep


class CoolingTests(SimulatedSweep):
    def session(self, commands):
        self.spec["token"] = "fixture"
        commands = iter(commands)
        def send(event):
            self.progress.append(event)
            if event["state"] in {"PREPARED", "TUNING", "STOPPED"}:
                return
            row = next(commands, None)
            if row is None:
                self.alive.return_value = False
                return
            delay, action, extra = row
            self.clock.sleep(delay)
            if action is None:
                return
            broker.atomic(self.directory/"REQUEST.json", dict(
                token="fixture", id=f"{len(self.progress):032x}", at=self.clock.time(),
                action=action, acknowledge_risk=True, **extra))
        self.alive.side_effect = lambda spec: self.clock.now < 1400 and self.alive.return_value
        broker.serve_controller(self.gpu, self.spec, self.directory, send)
        return [x for x in self.progress if x["state"] not in ("READY","PREPARED","STOPPED","TUNING")]

    def test_only_fans_even_when_warm_and_lease_elapsed(self):
        self.gpu.value["temperature_c"] = 76
        on, off = self.session([(0,"fan_max",{}),(901,"fan_auto",{})])
        self.assertTrue(on["go_cooling"])
        self.assertIsNone(on["manual_lease_expires"])
        self.assertFalse(off["go_cooling"])
        self.assertEqual(self.gpu.calls, [("fans",100),("fans",None)])

    def test_keep_across_profiles_until_exit(self):
        events = self.session([(0,"fan_max",{}),(902,"preset",{"profile":"AI Work"}),
                               (3,"apply",{"settings":{**self.stock,"core_offset_mhz":30}})])
        self.assertEqual(len(events), 3)
        for event in events:
            self.assertTrue(event["go_cooling"])
            self.assertTrue(broker.fan_targets(event["after"], True))
            self.assertIsNone(event["manual_lease_expires"])
        self.assertEqual(self.gpu.calls[-1], ("fans", None))

    def test_reset_and_ordinary_lease(self):
        _, rejected, reset, manual, expired = self.session([
            (0,"fan_max",{}),(3,"apply",{"settings":{**self.stock,"fan_mode":"manual","fan_percent":70}}),
            (3,"reset",{}),(3,"apply",{"settings":{**self.stock,"fan_mode":"manual","fan_percent":100}}),
            (901,None,{})])
        self.assertEqual(rejected["state"],"FAILED")
        self.assertFalse(reset["go_cooling"])
        self.assertIsNotNone(manual["manual_lease_expires"])
        self.assertEqual(expired["state"],"FIRMWARE_FANS_RESTORED")

    def test_protected_commands(self):
        bad = {"settings":self.stock}
        rejected, = self.session([(0,"fan_max",bad)])
        self.assertEqual(rejected["state"],"FAILED")
        self.assertFalse(self.gpu.calls)
        ctrl=GPUControl()
        ctrl.directory=self.directory
        broker.atomic(self.directory/"SPEC.json", {"token":"fixture"})
        with patch.object(ctrl,"snapshot",return_value={"controller":{"state":"READY"}}), \
             patch("gpu_control.competing_controller",return_value=[]):
            for extra in (bad, {"profile":"Apex"},{"acknowledge_risk":False}):
                with self.assertRaises(ValueError):
                    ctrl.request({"action":"fan_max","acknowledge_risk":True,**extra})
            self.assertEqual(ctrl.request({"action":"fan_max","acknowledge_risk":True})["state"],"QUEUED")

    def test_bad_readback_restores_firmware(self):
        original = self.gpu.set_fans
        def partial(duty):
            original(duty)
            if duty:
                self.gpu.value["fans"]["values"][1]["policy"]=0
        self.gpu.set_fans = partial
        result, = self.session([(0,"fan_max",{})])
        self.assertEqual(result["state"],"FAILED")
        self.assertFalse(result["go_cooling"])
        self.assertTrue(broker.fan_targets(self.gpu.probe(), False))

    def test_go_apex_trial_and_candidate(self):
        job={"profile":"Apex","id":"a"*32,"acknowledge_upper_power":True,"acknowledge_risk":True}
        self.gpu.set_fans(100)
        result=broker.tune(self.gpu,self.spec,self.directory,job,self.progress.append,go_cooling=True)
        self.assertTrue(result["go_cooling"])
        self.assertNotIn(("fans",None),self.gpu.calls)
        apply={**job,"action":"apply","settings":result["settings"]}
        self.assertEqual(apex_authority(apply,self.gpu.probe(),result),480)
        self.gpu.set_fans(None)
        with self.assertRaises(ValueError):
            apex_authority(apply,self.gpu.probe(),result)

    def test_hot_stop_returns_to_firmware(self):
        def commands():
            yield 0, "fan_max", {}
            self.gpu.value["temperature_c"] = 80
            yield 1, None, {}
        on, stop = self.session(commands())
        self.assertTrue(on["go_cooling"])
        self.assertFalse(stop["go_cooling"])
        self.assertEqual(stop["reason"], "Temperature guard")
        self.assertEqual(self.gpu.calls, [("fans", 100), ("fans", None)])

    def test_no_fighting_a_second_controller(self):
        def commands():
            yield 0, "fan_max", {}
            self.conflict.return_value = ["other"]
            yield 1, None, {}
        on, stop = self.session(commands())
        self.assertTrue(on["go_cooling"])
        self.assertFalse(stop["go_cooling"])
        self.assertEqual(stop["reason"], "Controller conflict")
        self.assertEqual(self.gpu.calls, [("fans", 100), ("fans", None)])

    def test_measured_apex_preserves_go_when_rolling_back_power(self):
        def commands():
            yield 0, "fan_max", {}
            upper = {"profile":"Apex", "acknowledge_upper_power":True}
            yield 3, "tune", upper
            yield 3, "apply", {**upper, "settings":self.progress[-1]["settings"]}
            self.gpu.value["temperature_c"] = 75
            yield 1, None, {}
        on, measured, applied, restored = self.session(commands())
        self.assertEqual(measured["state"], "CANDIDATE_MEASURED")
        self.assertEqual(applied["settings"]["power_limit_w"], 480)
        self.assertEqual(restored["settings"]["power_limit_w"], 450)
        for event in (on, measured, applied, restored):
            self.assertTrue(event["go_cooling"])
            self.assertIsNone(event["manual_lease_expires"])
        self.assertEqual(self.gpu.calls.count(("fans", None)), 1)
        self.assert_restored()
