"""Only simulated GPU, clock, controller and driver calls."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'portable_backend'))
from unittest.mock import patch
import test_go_cooling
from test_gpu_ai_work import SimulatedSweep
from gpu_policy import curve_duty
from gpu_control import GPUControl
import gpu_broker as broker

POINTS = [[40,50],[60,62],[74,80],[79,100]]


class FanCurveTests(SimulatedSweep):
    session = test_go_cooling.CoolingTests.session

    def test_sample_boundaries(self):
        for t, duty in [(35,50),(50,56),(74,80),(75,84),(79,100)]:
            self.assertEqual(curve_duty(POINTS,{**self.gpu.probe(),"temperature_c":t}), duty)

    def test_reject_malformed_and_unsafe(self):
        for points in [[],False,[[40,50],[73,49],[79,100]],[[45,True],[70,100]],[[45,50],[46,50]],
                       [[40,50],[40,60],[70,100]], [[40,50],[74,60],[79,100]],[[35,50],[85,100]]]:
            with self.assertRaises(ValueError):
                curve_duty(points,self.gpu.probe())
        for t in (0,80,None,float("nan")):
            with self.assertRaises(ValueError):
                curve_duty(POINTS,{**self.gpu.probe(),'temperature_c':t})

    def test_session_exact_74_and_auto(self):
        self.gpu.value["temperature_c"]=74
        on,off=self.session([(0,"fan_curve",dict(settings=POINTS)),(4,"fan_auto",{})])
        self.assertEqual(on["curve_target"],80)
        self.assertEqual(on["state"],"APPLIED_READBACK_VERIFIED")
        self.assertIsNone(off["fan_curve"])
        self.assertEqual(self.gpu.calls,[("fans",80),("fans",None)])

    def test_interpolation_rise_and_guard(self):
        self.spec["token"]="fixture"
        broker.atomic(self.directory/"REQUEST.json", dict(token="fixture",id="a"*32,at=0,
            action="fan_curve",settings=POINTS,acknowledge_risk=True))
        def loop(spec):
            self.gpu.value["temperature_c"]=[40,74,76,80][min(3,int(self.clock.now))]
            return self.clock.now<4
        self.alive.side_effect=loop
        broker.serve_controller(self.gpu,self.spec,self.directory,self.progress.append)
        self.assertEqual(self.gpu.calls,[("fans",50),("fans",80),("fans",88),("fans",None)])
        self.assertIn("Temperature guard",[s.get("reason") for s in self.progress])

    def test_curve_expiry(self):
        on,off=self.session([(0,"fan_curve",dict(settings=POINTS)),(901,None,{})])
        self.assertTrue(on["manual_lease_expires"])
        self.assertEqual(off["state"],"FIRMWARE_FANS_RESTORED")

    def test_overclock_tuning_replaces_curve_with_full_fans(self):
        _,measured=self.session([(0,"fan_curve",dict(settings=POINTS)),(3,"tune",dict(profile="Gaming"))])
        self.assertEqual(measured["state"],"NO_CONSISTENT_GAIN")
        self.assertTrue(measured["go_cooling"])
        self.assertIsNone(measured["fan_curve"])
        self.assertIsNone(measured["manual_lease_expires"])
        self.assertEqual(self.gpu.calls[-1],("fans",None))
        self.assertEqual(len(self.children),12)

    def test_curve_still_blocks_efficiency_without_stock_preparation(self):
        _,refused=self.session([(0,"fan_curve",dict(settings=POINTS)),(3,"tune",dict(profile="AI Work"))])
        self.assertEqual(refused["state"],"FAILED")
        self.assertEqual(self.gpu.calls[-1],("fans",None))
        self.assertFalse(self.children)

    def test_conflict_restores_auto(self):
        def jobs():
            yield 0,"fan_curve",dict(settings=POINTS)
            self.conflict.return_value=["other"]
            yield 1,None,{}
        on,off=self.session(jobs())
        self.assertEqual(off["state"],"FIRMWARE_FANS_RESTORED")
        self.assertEqual(self.gpu.calls[-1],("fans",None))

    def test_partial_target_restores_both(self):
        real=self.gpu.set_fans
        def partial(duty):
            real(duty)
            if duty:self.gpu.value["fans"]["values"][1]["duty"]=1
        self.gpu.set_fans=partial
        event,=self.session([(0,"fan_curve",dict(settings=POINTS))])
        self.assertEqual(event["state"],"FAILED")
        self.assertTrue(broker.fan_targets(self.gpu.probe(),False))

    def test_front_door(self):
        ctrl=GPUControl()
        ctrl.directory=self.directory
        ctrl.sample=self.gpu.probe()
        broker.atomic(self.directory/"SPEC.json",{"token":"fixture"})
        job=dict(action="fan_curve",settings=POINTS,acknowledge_risk=True)
        with patch.object(ctrl,"snapshot",return_value={"controller":{"state":"READY"}}), patch("gpu_control.competing_controller",return_value=[]):
            for extra in ({"acknowledge_risk":False},{"profile":"Apex"},{"settings":[]}):
                with self.assertRaises(ValueError):ctrl.request({**job,**extra})
            self.assertEqual(ctrl.request(job)["state"],"QUEUED")
