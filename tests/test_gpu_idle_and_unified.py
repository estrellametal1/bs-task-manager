"""Regression tests for M1: P8 idle admission, prepare_stock, session pruning,
observer wiring, RAM audit, Unified Auto-Tune, Restore All, and /api/ancilla/command."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "portable_backend"))

import ancilla_service as ancilla
import gpu_broker as broker
from gpu_control import GPUControl, prune_closed_sessions
from gpu_policy import matches, settings_for_preset
from gpu_workloads import APEX, is_idle_utilization, idle_for_sweep
import portable_launch
import portable_monitor
from test_gpu_ai_work import SimulatedSweep


class IdleAdmissionTests(unittest.TestCase):
    def _sample(self, **overrides):
        base = {
            "available": True,
            "temperature_c": 34,
            "utilization_percent": 0,
            "power_w": 44.0,
            "pstate": "P8",
            "power": {"current_w": 450, "default_w": 450, "limits_w": [150, 480]},
            "vram_total_bytes": 24 * 1024**3,
            "vram_used_bytes": 2 * 1024**3,
        }
        base.update(overrides)
        return base

    def test_p8_p10_p12_compositor_spikes_admitted_within_power_cap(self):
        for pstate in ("P8", "P10", "P12"):
            for util in (0, 23, 48, 60):
                sample = self._sample(pstate=pstate, utilization_percent=util, power_w=44.5)
                self.assertTrue(is_idle_utilization(sample), (pstate, util))
                idle_for_sweep(sample)

    def test_p8_rejects_high_utilization_or_high_power(self):
        for bad in (
            self._sample(pstate="P8", utilization_percent=61, power_w=44.0),
            self._sample(pstate="P8", utilization_percent=91, power_w=44.0),
            self._sample(pstate="P8", utilization_percent=25, power_w=150.0),
        ):
            self.assertFalse(is_idle_utilization(bad), bad)
            with self.assertRaises(ValueError):
                idle_for_sweep(bad)

    def test_missing_or_active_pstate_enforces_10_percent(self):
        for pstate in (None, "P0", "P2", "P5"):
            ok = self._sample(pstate=pstate, utilization_percent=10)
            bad = self._sample(pstate=pstate, utilization_percent=11)
            if pstate is None:
                ok.pop("pstate", None)
                bad.pop("pstate", None)
            self.assertTrue(is_idle_utilization(ok), pstate)
            self.assertFalse(is_idle_utilization(bad), pstate)
            with self.assertRaises(ValueError):
                idle_for_sweep(bad)

    def test_fail_closed_invalid_numbers_and_bools(self):
        for util in (True, False, float("nan"), float("inf"), float("-inf"), -1, 101, None, "10"):
            s = self._sample(utilization_percent=util)
            self.assertFalse(is_idle_utilization(s), util)
            with self.assertRaises(ValueError):
                idle_for_sweep(s)
        for pw in (True, False, float("nan"), float("inf"), 0, -5.0, "44"):
            for pstate in ("P8", "P0"):
                s = self._sample(pstate=pstate, utilization_percent=0, power_w=pw)
                self.assertFalse(is_idle_utilization(s), (pstate, pw))
                with self.assertRaises(ValueError):
                    idle_for_sweep(s)


class BrokerIdleAndPrepareStockTests(SimulatedSweep):
    def test_p8_compositor_spike_admitted_and_settled_between_trials(self):
        self.gpu.value.update(pstate="P8", power_w=43.8, utilization_percent=48)
        report = self.sweep(profile="AI Work")
        self.assertEqual(report["state"], "CANDIDATE_MEASURED")
        self.assert_restored()

    def test_transient_p0_settles_to_p8_within_2_seconds(self):
        calls = {"n": 0}
        orig_probe = self.gpu.probe

        def settling_probe():
            calls["n"] += 1
            val = orig_probe()
            if calls["n"] <= 3:
                val.update(pstate="P0", power_w=58.0, utilization_percent=38)
            elif calls["n"] == 4:
                val.update(pstate="P8", power_w=42.0, utilization_percent=22)
            return val

        with patch.object(self.gpu, "probe", side_effect=settling_probe):
            report = self.sweep(profile="AI Work")
        self.assertEqual(report["state"], "CANDIDATE_MEASURED")
        self.assertGreaterEqual(self.clock.now, 0.5)

    def test_busy_high_power_or_91_pct_rejected_with_zero_writes(self):
        for updates in (
            {"pstate": "P0", "power_w": 260.0, "utilization_percent": 40},
            {"pstate": "P8", "power_w": 44.0, "utilization_percent": 91},
        ):
            with patch.dict(self.gpu.value, updates):
                with self.assertRaises(ValueError):
                    self.sweep(profile="AI Work")
            self.assertFalse(self.gpu.calls)

    def test_wait_between_trials_without_vram_keys_for_gaming(self):
        self.gpu.value.pop("vram_total_bytes", None)
        self.gpu.value.pop("vram_used_bytes", None)
        self.gpu.value.update(pstate="P8", power_w=44.0, utilization_percent=35)
        report = self.sweep(profile="Gaming")
        self.assertEqual(len(report["trials"]), 12)
        self.assert_restored()

    def test_wait_between_trials_thermal_stop_at_75(self):
        self.gpu.value["temperature_c"] = 75
        with self.assertRaisesRegex(RuntimeError, "thermal"):
            broker.wait_between_trials(self.gpu, self.stock, lambda: None)

    def test_prepare_stock_whitelist_and_from_preset_oc_and_curve(self):
        ctrl = GPUControl()
        ctrl.directory = self.directory
        ctrl.sample = self.gpu.probe()
        broker.atomic(self.directory / "SPEC.json", {"token": "fixture"})
        with patch.object(ctrl, "snapshot", return_value={"controller": {"state": "READY"}}), \
                patch("gpu_control.competing_controller", return_value=[]):
            with self.assertRaises(ValueError):
                ctrl.request({"action": "tune", "profile": "Gaming", "acknowledge_risk": True, "prepare_stock": "yes"})
            with self.assertRaises(ValueError):
                ctrl.request({"action": "apply", "settings": self.stock, "acknowledge_risk": True, "prepare_stock": True})
            self.assertEqual(
                ctrl.request({"action": "tune", "profile": "Gaming", "acknowledge_risk": True, "prepare_stock": True})["state"],
                "QUEUED",
            )

        self.spec["token"] = "fixture"
        points = [[40, 50], [60, 62], [74, 80], [79, 100]]
        steps = iter([
            ("preset", {"profile": "Developing"}),
            ("apply", {"settings": {**self.stock, "core_offset_mhz": 30}}),
            ("fan_curve", {"settings": points}),
            ("tune", {"profile": "Apex", "acknowledge_upper_power": True, "prepare_stock": True}),
        ])
        events = []

        def send(event):
            events.append(event)
            if event["state"] in {"PREPARED", "TUNING", "STOPPED"}:
                return
            nxt = next(steps, None)
            if nxt is None:
                self.alive.return_value = False
                return
            self.clock.sleep(3)
            action, extra = nxt
            broker.atomic(
                self.directory / "REQUEST.json",
                {"token": "fixture", "id": f"{len(events):032x}", "at": self.clock.time(),
                 "action": action, "acknowledge_risk": True, **extra},
            )

        self.alive.side_effect = lambda spec: self.clock.now < 1400 and self.alive.return_value
        broker.serve_controller(self.gpu, self.spec, self.directory, send)
        self.assertIn("CANDIDATE_MEASURED", [e["state"] for e in events])
        self.assertEqual(events[-1]["state"], "STOPPED")
        self.assert_restored()

    def test_prepare_stock_failure_preserves_curve_ownership(self):
        self.spec["token"] = "fixture"
        points = [[40, 50], [60, 62], [74, 80], [79, 100]]
        steps = iter([
            ("fan_curve", {"settings": points}),
            ("tune", {"profile": "Gaming", "prepare_stock": True}),
        ])
        events = []

        def send(event):
            events.append(event)
            if event["state"] in {"PREPARED", "TUNING", "STOPPED"}:
                return
            nxt = next(steps, None)
            if nxt is None:
                self.alive.return_value = False
                return
            self.clock.sleep(3)
            action, extra = nxt
            broker.atomic(
                self.directory / "REQUEST.json",
                {"token": "fixture", "id": f"{len(events):032x}", "at": self.clock.time(),
                 "action": action, "acknowledge_risk": True, **extra},
            )

        self.alive.side_effect = lambda spec: self.clock.now < 1400 and self.alive.return_value
        orig_apply = broker.apply_transaction

        def fail_stock_prep(gpu, settings, *, apex_w=None):
            return {
                "state": "FAILED",
                "error": "injected stock prep failure",
                "rollback": {"state": "ROLLED_BACK"},
            }

        with patch.object(broker, "apply_transaction", side_effect=fail_stock_prep):
            broker.serve_controller(self.gpu, self.spec, self.directory, send)
        self.assertIn("FAILED", [e["state"] for e in events])
        self.assertEqual(events[-1]["state"], "STOPPED")
        self.assertTrue(broker.fan_targets(self.gpu.probe(), False))

    def test_non_dict_power_and_invalid_power_w_fail_closed(self):
        bad_power = {"pstate": "P8", "utilization_percent": 20, "power": "bad", "power_w": 40.0}
        self.assertTrue(is_idle_utilization(bad_power))  # falls back to 450W default without AttributeError
        for pw in ("bad", True, False, float("nan"), -1.0, [42]):
            self.assertFalse(broker._settle_eligible({"pstate": "P0", "power_w": pw, "power": []}), pw)


class SessionPruneTests(unittest.TestCase):
    def test_prune_closed_sessions_keeps_newest_5_and_active(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dirs = []
            for i in range(8):
                d = root / f"session_{i:032x}"
                d.mkdir()
                (d / "CLOSED.json").write_text("{}", encoding="utf-8")
                t = 1_000_000_000 + i * 1_000_000_000
                os.utime(d, ns=(t, t))
                dirs.append(d)
            import psutil as _psutil
            active = root / f"session_{99:032x}"
            active.mkdir()
            (active / "STATUS.json").write_text(
                json.dumps({"pid": os.getpid(), "created": _psutil.Process(os.getpid()).create_time()}),
                encoding="utf-8",
            )
            dead = root / f"session_{88:032x}"
            dead.mkdir()
            (dead / "STATUS.json").write_text(json.dumps({"pid": 999999, "created": 1.0}), encoding="utf-8")
            os.utime(dead, ns=(500_000_000, 500_000_000))

            removed = prune_closed_sessions(root, keep=5, active_dir=dirs[0])
            self.assertEqual(removed, 3)  # dirs[1], dirs[2], and dead (dirs[0] skipped as active_dir)
            self.assertTrue(dirs[0].exists())
            self.assertFalse(dirs[1].exists())
            self.assertFalse(dirs[2].exists())
            for d in dirs[3:]:
                self.assertTrue(d.exists())
            self.assertFalse(dead.exists())
            self.assertTrue(active.exists())


class ObserverUnifiedAndCommandTests(unittest.TestCase):
    def setUp(self):
        cls = ancilla.AncillaService
        for method in ("_scheme_names", "topology", "_base_power_step", "_base_timer_step", "_base_topology_step"):
            self.enterContext(patch.object(cls, method, return_value={"ok": True, "note": "fixture"}))
        self.enterContext(patch.object(ancilla, "_timer_ms_now", return_value=1.0))
        self.enterContext(patch.object(ancilla, "_active_power_guid", return_value="381b4222-f694-41f0-9685-ff5bb260df2e"))
        self.enterContext(patch.object(ancilla, "competing_controller", return_value=[]))
        self.timer = self.enterContext(patch.object(ancilla, "TimerResolutionWorker")).return_value
        self.timer.set_period.return_value = True

    def _gpu_mock(self, state="READY", pstate="P8", util=20, power_w=42.0):
        gpu = Mock()
        probe = {
            "available": True,
            "uuid": "GPU-00000000-0000-0000-0000-000000000001",
            "driver": "621.47",
            "temperature_c": 34,
            "utilization_percent": util,
            "pstate": pstate,
            "power_w": power_w,
            "power": {"current_w": 450, "default_w": 450, "limits_w": [150, 480]},
            "core_offset": {"current": 0, "min": -250, "max": 150},
            "memory_offset": {"current": 0, "min": -500, "max": 500},
            "vram_total_bytes": 24 * 1024**3,
            "vram_used_bytes": 2 * 1024**3,
            "fans": {"limits_percent": [30, 100], "values": [{"index": 0, "policy": 0, "duty": 30}]},
        }
        gpu.snapshot.return_value = {"controller": {"state": state, "id": "init"}, "sample": probe}
        return gpu

    def test_versions_dead_methods_and_voice_script_sync(self):
        self.assertEqual(portable_monitor.VERSION, "0.13.8")
        self.assertEqual(portable_monitor.BUILD_ID, "DEUS_TM_0138_20261228")
        self.assertEqual(portable_launch.VERSION, "0.13.8")
        self.assertEqual(portable_launch.BUILD_ID, "DEUS_TM_0138_20261228")
        self.assertFalse(hasattr(ancilla.FlightRecorder, "play_boot_roar"))
        self.assertFalse(hasattr(ancilla.Autopilot, "play_boot_roar"))
        self.assertTrue(hasattr(ancilla.AncillaService, "play_boot_roar"))
        asset_ps1 = (ROOT / "assets" / "voice_daemon.ps1").read_text(encoding="utf-8")
        self.assertEqual(asset_ps1, ancilla.VOICE_PS_SCRIPT)

    def test_start_voice_writes_script_only_if_changed(self):
        svc = ancilla.AncillaService(gpu=self._gpu_mock())
        self.addCleanup(svc.stop)
        with tempfile.TemporaryDirectory() as td:
            here = Path(td)
            target = here / "ancilla_bin" / "voice_daemon.ps1"
            target.parent.mkdir(parents=True)
            target.write_text(ancilla.VOICE_PS_SCRIPT, encoding="utf-8")
            os.utime(target, (1000, 1000))
            fake_proc = Mock()
            fake_proc.poll.return_value = 0
            fake_proc.stdout = iter(['{"status":"ERROR","error":"mic"}'])
            with patch.object(ancilla, "HERE", here), \
                    patch.object(ancilla.subprocess, "Popen", return_value=fake_proc):
                svc.start_voice("direct")
            self.assertEqual(int(target.stat().st_mtime), 1000)

    def test_runtime_wires_observer_into_ancilla(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(portable_monitor, "asset_hashes", return_value={}), \
                patch.object(portable_monitor, "PortableTelemetry") as tel_cls, \
                patch.object(portable_monitor, "SystemMetrics") as sys_cls, \
                patch.object(portable_monitor, "GPUControl") as gpu_cls, \
                patch.object(portable_monitor, "board_fans", return_value=Mock()), \
                patch.object(portable_monitor, "build_ancilla", return_value=(Mock(), None)) as build_fn:
            tel_cls.return_value.snapshot.return_value = {"cpu_active_percent": 12.0, "ram_used_bytes": 8 * 1024**3, "ram_total_bytes": 64 * 1024**3}
            sys_cls.return_value.snapshot.return_value = {"processes": []}
            gpu_cls.return_value.snapshot.return_value = {"sample": {"available": False}}
            rt = portable_monitor.Runtime(td)
            self.assertIsNotNone(rt.observer)
            build_fn.assert_called_once()
            self.assertIs(build_fn.call_args.kwargs["observer"], rt.observer)
            snap = rt.observer.snapshot()
            self.assertEqual(snap["hardware"]["cpu_active_percent"], 12.0)

    def test_flight_recorder_and_diagnose_pc_use_live_observer(self):
        observer = Mock()
        observer.snapshot.return_value = {
            "hardware": {
                "cpu_active_percent": 18.5,
                "ram_used_bytes": 16 * 1024**3,
                "ram_total_bytes": 96 * 1024**3,
                "cpu_sensors": {"available": True, "package_temp_c": 44},
                "gpu": {"utilization_percent": 20, "temperature_c": 34, "vram_used_bytes": 2 * 1024**3, "vram_total_bytes": 24 * 1024**3},
            },
            "system": {
                "processes": [{"pid": 1234, "name": "demo.exe", "cpu_percent": 5.0, "ram_bytes": 512 * 1048576}],
                "hardware_inventory": {
                    "providers": {
                        "memory": {
                            "status": "READY",
                            "data": {
                                "reported_slots": 4,
                                "slots": [{
                                    "device_locator": "DIMM_A1", "occupancy": "POPULATED",
                                    "capacity_bytes": 32 * 1024**3, "memory_type": "DDR5",
                                    "manufacturer": "G.Skill", "part_number": "F5-5600",
                                    "rated_speed_raw": 5600, "configured_speed_raw": 4800,
                                    "speed_unit": "MT/s", "configured_voltage_mv": 1100,
                                }],
                            },
                        }
                    }
                },
            },
        }
        svc = ancilla.AncillaService(observer=observer, gpu=self._gpu_mock())
        self.addCleanup(svc.stop)
        svc.scan_frozen_apps = Mock(return_value=[])
        svc.flight.sample()
        frame = svc.flight.latest_frame()
        self.assertIsNotNone(frame)
        self.assertEqual(frame["cpu_pct"], 18.5)
        diag = svc._act_diagnose_pc()
        self.assertIn("CPU 18.5%", diag["summary"])
        self.assertIn("RAM 16.0/96 GiB", diag["summary"])

        audit = svc.ram_audit()
        self.assertTrue(audit["xmp_underclocked"])
        self.assertEqual(audit["configured_speed_raw"], 4800)
        self.assertEqual(audit["rated_speed_raw"], 5600)
        self.assertIn("non_tuned_boundaries", audit)

        svc.observer = None
        missing = svc.ram_audit()
        self.assertEqual(missing["inventory_status"], "Unavailable")
        self.assertEqual(missing["xmp_note"], "Unavailable")

    def test_prune_dead_pids_from_touched(self):
        svc = ancilla.AncillaService(gpu=self._gpu_mock())
        self.addCleanup(svc.stop)
        svc._touched = {999999: {"created": 1.0, "affinity": 15}}
        svc._prune_touched()
        self.assertEqual(svc._touched, {})

    def test_unified_tune_workflow_and_cancellation(self):
        gpu = self._gpu_mock(pstate="P8", util=42, power_w=44.0)
        winner = {
            "core_offset_mhz": 45, "memory_offset_mhz": 0,
            "power_limit_w": 480, "fan_mode": "automatic",
        }
        sent = []

        def fake_request(cmd):
            sent.append(cmd)
            if cmd["action"] == "tune":
                jid = "1" * 32
                gpu.snapshot.return_value["controller"] = {
                    "state": "CANDIDATE_MEASURED",
                    "id": jid,
                    "stock_restored": True,
                    "settings": winner,
                }
                return {"state": "QUEUED", "id": jid}
            if cmd["action"] == "apply":
                jid = "2" * 32
                gpu.snapshot.return_value["controller"] = {
                    "state": "APPLIED_READBACK_VERIFIED",
                    "id": jid,
                }
                return {"state": "QUEUED", "id": jid}
            return {"state": "QUEUED", "id": "3" * 32}

        gpu.request.side_effect = fake_request
        svc = ancilla.AncillaService(gpu=gpu)
        self.addCleanup(svc.stop)
        svc.scan_frozen_apps = Mock(return_value=[])

        with self.assertRaises(ValueError):
            svc.run_unified_tune({"profile": "Apex", "acknowledge_risk": True, "acknowledge_upper_power": False})

        res = svc.run_unified_tune({"profile": "Apex", "acknowledge_risk": True, "acknowledge_upper_power": True})
        self.assertTrue(res["ok"])
        svc._unified_thread.join(timeout=5.0)
        st = svc.unified_tune_state()
        self.assertFalse(st["active"])
        self.assertEqual(st["phase"], "COMPLETED")
        self.assertTrue(st["applied"])
        self.assertEqual(sent[0]["action"], "tune")
        self.assertTrue(sent[0]["prepare_stock"])
        self.assertEqual(sent[1]["action"], "apply")
        self.assertEqual(sent[1]["settings"], winner)

        # Cancellation mid-sweep must prevent Step 4 apply.
        sent.clear()
        gpu.snapshot.return_value["controller"] = {"state": "READY", "id": "init"}
        sweep_started = threading.Event()

        def slow_request(cmd):
            sent.append(cmd)
            if cmd["action"] == "tune":
                jid = "4" * 32
                gpu.snapshot.return_value["controller"] = {"state": "TUNING", "id": jid}
                sweep_started.set()
                return {"state": "QUEUED", "id": jid}
            return {"state": "QUEUED", "id": "5" * 32}

        gpu.request.side_effect = slow_request
        svc.run_unified_tune({"profile": "Apex", "acknowledge_risk": True, "acknowledge_upper_power": True})
        self.assertTrue(sweep_started.wait(timeout=3.0))
        with self.assertRaises(RuntimeError):
            svc.run_unified_tune({"profile": "Apex", "acknowledge_risk": True, "acknowledge_upper_power": True})
        svc.cancel_unified_tune()
        self.assertEqual(svc.unified_tune_state()["phase"], "CANCELLED")
        self.assertNotIn("apply", [c["action"] for c in sent])
        # Immediate re-run right after cancel_unified_tune() must succeed without 250ms race.
        gpu.snapshot.return_value["controller"] = {"state": "READY", "id": "init"}
        rerun = svc.run_unified_tune({"profile": "Apex", "acknowledge_risk": True, "acknowledge_upper_power": True})
        self.assertTrue(rerun["ok"])
        svc.cancel_unified_tune()

    def test_submit_gpu_spaced_retries_unacked_prior_command_and_honors_respect_manual(self):
        gpu = self._gpu_mock()
        attempts = {"n": 0}

        def flaky_req(cmd):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise ValueError("Prior command lacks acknowledgment; no overwrite/retry")
            jid = "a" * 32
            if cmd["action"] == "tune":
                gpu.snapshot.return_value["controller"] = {
                    "state": "CANDIDATE_MEASURED",
                    "id": jid,
                    "stock_restored": True,
                    "settings": {"core_offset_mhz": 30, "memory_offset_mhz": 0,
                                 "power_limit_w": 450, "fan_mode": "automatic"},
                }
            else:
                gpu.snapshot.return_value["controller"] = {"state": "APPLIED_READBACK_VERIFIED", "id": jid}
            return {"state": "QUEUED", "id": jid}

        gpu.request.side_effect = flaky_req
        svc = ancilla.AncillaService(gpu=gpu)
        self.addCleanup(svc.stop)
        svc.scan_frozen_apps = Mock(return_value=[])
        res = svc.run_unified_tune({
            "profile": "Gaming",
            "acknowledge_risk": True,
            "respect_manual_gpu": False,
        })
        self.assertTrue(res["ok"])
        svc._unified_thread.join(timeout=5.0)
        self.assertEqual(svc.unified_tune_state()["phase"], "COMPLETED")
        self.assertGreaterEqual(attempts["n"], 3)
        self.assertFalse(svc.snapshot()["base_state"]["respect_manual_gpu"])

        # restore_all() must reset completed/stale unified_tune state back to clean IDLE.
        receipt = svc.restore_all()
        self.assertTrue(receipt["ok"])
        ut = svc.unified_tune_state()
        self.assertFalse(ut["active"])
        self.assertEqual(ut["phase"], "IDLE")
        self.assertFalse(ut["applied"])
        self.assertIsNone(ut["candidate"])
        self.assertIsNone(ut["error"])

    def test_restore_all_and_http_option_forwarding(self):
        gpu = self._gpu_mock()
        fans = Mock()
        fans.snapshot.return_value = {"available": True}
        fans.request.return_value = {"ok": True}

        def req(cmd):
            if cmd["action"] == "reset":
                jid = "9" * 32
                gpu.snapshot.return_value["controller"] = {"state": "APPLIED_READBACK_VERIFIED", "id": jid}
                return {"state": "QUEUED", "id": jid}
            return {"state": "QUEUED", "id": "8" * 32}

        gpu.request.side_effect = req
        svc = ancilla.AncillaService(gpu=gpu, fans=fans)
        self.addCleanup(svc.stop)
        svc.scan_frozen_apps = Mock(return_value=[])
        svc.apply_stance("apex")
        receipt = svc.restore_all(include_board_fans=True)
        self.assertTrue(receipt["ok"])
        self.assertTrue(receipt["cpu"]["normal_mode"])
        self.assertEqual(receipt["gpu"]["state"], "APPLIED_READBACK_VERIFIED")
        fans.request.assert_called_once_with("Regular")

        # Verify HTTP /api/ancilla/command forwards all new options cleanly.
        fake_svc = Mock()
        fake_svc.token = "tok123"
        fake_svc.execute_direct_action.return_value = {"ok": True}
        rt = SimpleNamespace(ancilla=fake_svc, ancilla_note=None, gpu=Mock(), fans=Mock(),
                             app_token="app", system=Mock(), startup=Mock(), review=Mock(),
                             ai_history=Mock(), telemetry=Mock())
        server = portable_monitor.Server(("127.0.0.1", 0), portable_monitor.handler_for(rt, 0))
        port = server.server_address[1]
        rt_handler = portable_monitor.handler_for(rt, port)
        server.RequestHandlerClass = rt_handler
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        payload = json.dumps({
            "action": "unified_tune",
            "profile": "Apex",
            "acknowledge_risk": True,
            "acknowledge_upper_power": True,
            "auto_apply": False,
            "include_board_fans": True,
        })
        conn.request("POST", "/api/ancilla/command", body=payload, headers={
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
            "Content-Type": "application/json",
            "X-Deus-Ancilla-Token": "tok123",
        })
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        resp.read()
        conn.close()
        fake_svc.execute_direct_action.assert_called_once_with(
            "unified_tune",
            None,
            {
                "profile": "Apex",
                "acknowledge_risk": True,
                "acknowledge_upper_power": True,
                "auto_apply": False,
                "include_board_fans": True,
            },
        )

    def test_unified_apex_waits_for_stock_readback_before_apply(self):
        gpu = self._gpu_mock()
        apply_calls = {"n": 0}
        snap_polls = {"n": 0}
        base_sample = dict(gpu.snapshot.return_value["sample"])
        stale_sample = {
            **base_sample,
            "power": {**base_sample["power"], "current_w": 460.0},
            "core_offset": {**base_sample["core_offset"], "current": 15},
            "fans": {**base_sample["fans"], "values": [{"index": 0, "duty": 100, "policy": 1, "target_duty": 100}]},
        }
        state_box = {"controller": {"state": "READY", "id": "init"}, "sample": base_sample}

        def dynamic_snap():
            if state_box["controller"].get("state") == "CANDIDATE_MEASURED":
                snap_polls["n"] += 1
                # First two polls after CANDIDATE_MEASURED still carry stale Trial #12 telemetry.
                sample = stale_sample if snap_polls["n"] <= 2 else base_sample
                return {"controller": dict(state_box["controller"]), "sample": sample}
            return {"controller": dict(state_box["controller"]), "sample": dict(state_box["sample"])}

        def req(cmd):
            if cmd["action"] == "tune":
                jid = "c" * 32
                state_box["controller"] = {
                    "state": "CANDIDATE_MEASURED",
                    "id": jid,
                    "profile": "Apex",
                    "stock_restored": True,
                    "go_cooling": False,
                    "selected_power_w": 480,
                    "selected_core_offset_mhz": 45,
                    "settings": {"core_offset_mhz": 45, "memory_offset_mhz": 0,
                                 "power_limit_w": 480, "fan_mode": "automatic"},
                }
                return {"state": "QUEUED", "id": jid}
            if cmd["action"] == "apply":
                apply_calls["n"] += 1
                if apply_calls["n"] == 1:
                    raise ValueError("Apex requires stock readback and the exact measured candidate")
                jid = "d" * 32
                state_box["controller"] = {"state": "APPLIED_READBACK_VERIFIED", "id": jid}
                return {"state": "QUEUED", "id": jid}
            return {"state": "QUEUED", "id": "e" * 32}

        gpu.snapshot.side_effect = dynamic_snap
        gpu.request.side_effect = req
        svc = ancilla.AncillaService(gpu=gpu)
        self.addCleanup(svc.stop)
        svc.scan_frozen_apps = Mock(return_value=[])
        res = svc.run_unified_tune({
            "profile": "Apex",
            "acknowledge_risk": True,
            "acknowledge_upper_power": True,
            "auto_apply": True,
        })
        self.assertTrue(res["ok"])
        svc._unified_thread.join(timeout=8.0)
        ut = svc.unified_tune_state()
        self.assertEqual(ut["phase"], "COMPLETED", ut)
        self.assertTrue(ut["applied"])
        self.assertGreaterEqual(snap_polls["n"], 3)
        self.assertEqual(apply_calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
