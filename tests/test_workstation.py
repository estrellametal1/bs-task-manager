"""Comprehensive unit & mocked-transaction tests for BS Task Manager + Ancilla v0.14.0.

Covers:
1. Simultaneous dual-GPU UUID telemetry (nvidia-smi + NVML + hardware_inventory)
2. Multi-endpoint Basalt/Ollama telemetry parsing (experts, KV, prefill/decode, TTFT, draft, preemptions)
3. Exact 12-step transactional profile switcher + persistent JSON journal + KV-reconstruction checkpoints
4. Automatic rollback on Step 9 health/smoke failure, Step 6 VRAM failure, and Step 7 missing UUID
5. Step 5 safety: managed engine PIDs only (never touches unrelated user apps)
6. Strictly read-only (?mode=ro) Kanban query safety (byte-for-byte unchanged)
7. Verdant Mind metrics reader & graceful fallback (zero fabrication)
8. Workstation anomaly monitors & passive media hooks (zero auto-kill)
9. /api/workstation/* loopback HTTP API contract, CSRF/Host/Origin enforcement & zero secret leakage
10. Privacy scrub check against build_release.PRIVATE_PATTERN across all bundled source files
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_backend"))

import ancilla_workstation as ws
import build_release
import gpu_backend
import gpu_control
import hardware_inventory
import platform_review
import portable_gpu
import portable_monitor
import telemetry


UUID_4090 = "GPU-00000000-0000-0000-0000-000000000001"
UUID_A4000 = "GPU-00000000-0000-0000-0000-000000000002"


def _sample_dual_gpus(free_4090=22993.0, free_a4000=16150.0, replays_a4000=0):
    g0 = {
        "available": True,
        "sampled_at": ws._utc_now(),
        "index": 0,
        "uuid": UUID_4090,
        "name": "NVIDIA GeForce RTX 4090",
        "temperature_c": 42.0,
        "utilization_percent": 5.0,
        "vram_used_mib": 24564.0 - free_4090,
        "vram_free_mib": free_4090,
        "vram_total_mib": 24564.0,
        "vram_used_bytes": int((24564.0 - free_4090) * 1048576),
        "vram_free_bytes": int(free_4090 * 1048576),
        "vram_total_bytes": 24564 * 1048576,
        "power_w": 38.0,
        "power_limit_w": 450.0,
        "pcie_current_gen": 4,
        "pcie_max_gen": 4,
        "pcie_current_width": 16,
        "pcie_max_width": 16,
        "pcie_rx_kbs": 1200,
        "pcie_tx_kbs": 640,
        "pcie_throughput_status": "available",
        "pcie_replays": 0,
        "pcie_replays_status": "available",
        "fan_percent": 30.0,
        "pstate": "P8",
        "model_residency": [],
        "expert_distribution": {"status": "unavailable"},
        "kv_allocation": {"status": "unavailable"},
    }
    g1 = {
        "available": True,
        "sampled_at": ws._utc_now(),
        "index": 1,
        "uuid": UUID_A4000,
        "name": "NVIDIA RTX A4000",
        "temperature_c": 34.0,
        "utilization_percent": 2.0,
        "vram_used_mib": 16376.0 - free_a4000,
        "vram_free_mib": free_a4000,
        "vram_total_mib": 16376.0,
        "vram_used_bytes": int((16376.0 - free_a4000) * 1048576),
        "vram_free_bytes": int(free_a4000 * 1048576),
        "vram_total_bytes": 16376 * 1048576,
        "power_w": 11.0,
        "power_limit_w": 140.0,
        "pcie_current_gen": 3,
        "pcie_max_gen": 3,
        "pcie_current_width": 4,
        "pcie_max_width": 16,
        "pcie_rx_kbs": None,
        "pcie_tx_kbs": None,
        "pcie_throughput_status": "unavailable",
        "pcie_replays": replays_a4000,
        "pcie_replays_status": "available",
        "fan_percent": 41.0,
        "pstate": "P8",
        "model_residency": [],
        "expert_distribution": {"status": "unavailable"},
        "kv_allocation": {"status": "unavailable"},
    }
    return {"available": True, "device_count": 2, "gpus": [g0, g1], "by_uuid": {UUID_4090: g0, UUID_A4000: g1}}


class DualGpuTelemetryTests(unittest.TestCase):
    def test_nvidia_smi_parses_all_gpus_by_uuid_never_rows0_only(self):
        csv_out = (
            f"0, {UUID_4090}, NVIDIA GeForce RTX 4090, 42.5, 12, 1200, 23364, 24564, 48.2, 450.0, 4, 4, 16, 16, 30, P2\n"
            f"1, {UUID_A4000}, NVIDIA RTX A4000, 33.0, 4, 512, 15864, 16376, 12.1, 140.0, 3, 3, 4, 16, 41, P8\n"
        )
        fake_proc = MagicMock(returncode=0, stdout=csv_out)
        with patch.object(telemetry.shutil, "which", return_value="nvidia-smi"), \
             patch.object(telemetry, "run_external", return_value=fake_proc):
            multi = telemetry.query_gpus()
            compat = telemetry.query_gpu()
        self.assertTrue(multi["available"])
        self.assertEqual(multi["device_count"], 2)
        self.assertEqual(set(multi["by_uuid"].keys()), {UUID_4090, UUID_A4000})
        g0 = multi["by_uuid"][UUID_4090]
        g1 = multi["by_uuid"][UUID_A4000]
        self.assertEqual(g0["pcie_current_gen"], 4)
        self.assertEqual(g0["pcie_current_width"], 16)
        self.assertEqual(g1["pcie_current_gen"], 3)
        self.assertEqual(g1["pcie_current_width"], 4)
        self.assertEqual(g1["power_limit_w"], 140.0)
        # nvidia-smi CSV lacks RX/TX throughput; must be tagged unavailable, never fabricated
        self.assertEqual(g0["pcie_throughput_status"], "unavailable")
        self.assertIsNone(g0["pcie_rx_kbs"])
        self.assertIsNone(g0["pcie_tx_kbs"])
        # query_gpu preserves legacy fields plus all GPUs
        self.assertEqual(compat["uuid"], UUID_4090)
        self.assertEqual(len(compat["gpus"]), 2)
        self.assertIn(UUID_A4000, compat["by_uuid"])

    def test_nvml_probe_all_gpus_and_unavailable_throughput_handling(self):
        fake_nvml = MagicMock()
        fake_nvml.NVMLError = RuntimeError
        fake_nvml.NVML_TEMPERATURE_GPU = 0
        fake_nvml.NVML_CLOCK_GRAPHICS = 0
        fake_nvml.NVML_CLOCK_MEM = 1
        fake_nvml.NVML_PCIE_UTIL_TX_BYTES = 0
        fake_nvml.NVML_PCIE_UTIL_RX_BYTES = 1
        fake_nvml.nvmlSystemGetDriverVersion.return_value = "621.47"
        fake_nvml.nvmlDeviceGetCount.return_value = 2
        fake_nvml.nvmlDeviceGetHandleByIndex.side_effect = lambda i: f"h{i}"
        fake_nvml.nvmlDeviceGetUUID.side_effect = lambda h: UUID_4090 if h == "h0" else UUID_A4000
        fake_nvml.nvmlDeviceGetName.side_effect = lambda h: "RTX 4090" if h == "h0" else "RTX A4000"
        fake_nvml.nvmlDeviceGetMemoryInfo.side_effect = lambda h: MagicMock(
            used=1024 * 1048576, free=23540 * 1048576, total=24564 * 1048576
        ) if h == "h0" else MagicMock(used=200 * 1048576, free=16176 * 1048576, total=16376 * 1048576)
        fake_nvml.nvmlDeviceGetPowerUsage.side_effect = lambda h: 36000 if h == "h0" else 10000
        fake_nvml.nvmlDeviceGetPowerManagementLimit.side_effect = lambda h: 450000 if h == "h0" else 140000
        fake_nvml.nvmlDeviceGetUtilizationRates.return_value = MagicMock(gpu=15)
        fake_nvml.nvmlDeviceGetTemperature.return_value = 41
        fake_nvml.nvmlDeviceGetClockInfo.return_value = 1800
        fake_nvml.nvmlDeviceGetPerformanceState.return_value = 8
        fake_nvml.nvmlDeviceGetCurrPcieLinkGeneration.side_effect = lambda h: 4 if h == "h0" else 3
        fake_nvml.nvmlDeviceGetMaxPcieLinkGeneration.side_effect = lambda h: 4 if h == "h0" else 3
        fake_nvml.nvmlDeviceGetCurrPcieLinkWidth.side_effect = lambda h: 16 if h == "h0" else 4
        fake_nvml.nvmlDeviceGetMaxPcieLinkWidth.return_value = 16
        # GPU 0 reports PCIe throughput; GPU 1 raises -> cleanly tagged unavailable
        fake_nvml.nvmlDeviceGetPcieThroughput.side_effect = lambda h, which: 500 if h == "h0" else (_ for _ in ()).throw(RuntimeError("not supported"))
        fake_nvml.nvmlDeviceGetPcieReplayCounter.return_value = 0
        fake_nvml.nvmlDeviceGetNumFans.return_value = 1
        fake_nvml.nvmlDeviceGetFanSpeed_v2.return_value = 35
        fake_nvml.nvmlDeviceGetTargetFanSpeed.return_value = 35
        fake_nvml.nvmlDeviceGetFanControlPolicy_v2.return_value = 0
        fake_nvml.nvmlDeviceGetPciInfo.return_value = MagicMock(busId=b"00000000:01:00.0")
        fake_nvml.nvmlDeviceGetComputeRunningProcesses.return_value = []

        with patch.object(gpu_backend, "n", fake_nvml):
            res = gpu_backend.probe_all_gpus()
        self.assertTrue(res["available"])
        self.assertEqual(res["device_count"], 2)
        self.assertEqual(res["by_uuid"][UUID_4090]["pcie_throughput_status"], "available")
        self.assertEqual(res["by_uuid"][UUID_4090]["pcie_rx_kbs"], 500)
        self.assertEqual(res["by_uuid"][UUID_A4000]["pcie_throughput_status"], "unavailable")
        self.assertIsNone(res["by_uuid"][UUID_A4000]["pcie_rx_kbs"])
        fake_nvml.nvmlShutdown.assert_called_once()

    def test_hardware_inventory_preserves_all_device_uuids(self):
        raw = {
            "device_count": 2,
            "devices": [
                {"index": 0, "uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090"},
                {"index": 1, "uuid": UUID_A4000, "name": "NVIDIA RTX A4000"},
            ],
        }
        cleaned = hardware_inventory.sanitize_gpu(raw)
        self.assertEqual(cleaned["continuous_device_uuids"], [UUID_4090, UUID_A4000])
        self.assertEqual(cleaned["primary_device_uuid"], UUID_4090)
        self.assertEqual(cleaned["devices"][1]["uuid"], UUID_A4000)

    def test_multigpu_nvml_plus_wmi_deduplication_and_other_adapters(self):
        nv_gpus = _sample_dual_gpus()["gpus"]
        nv_gpus[0].update(pci_vendor_id="10DE", pci_device_id="2684", pci_subsystem_id="51031462", pci_bus_id="00000000:01:00.0")
        nv_gpus[1].update(pci_vendor_id="10DE", pci_device_id="24B0", pci_subsystem_id="14AD10DE", pci_bus_id="00000000:06:00.0")
        wmi_rows = [
            {
                "name": "NVIDIA RTX A4000", "vendor": "NVIDIA", "adapter_compatibility": "NVIDIA",
                "pnp_device_id": r"PCI\VEN_10DE&DEV_24B0&SUBSYS_14AD10DE&REV_A1\4&28D5D421&0&00E8",
                "pci_vendor_id": "10DE", "pci_device_id": "24B0", "pci_subsystem_id": "14AD10DE",
                "adapter_ram_bytes": 4293918720, "driver": "32.0.16.2147", "windows_status": "OK",
                "video_processor": "NVIDIA RTX A4000", "display_resolution": "1920x1080 @ 60 Hz", "adapter_type": "discrete",
            },
            {
                "name": "Meta Virtual Monitor", "vendor": "Meta Inc.", "adapter_compatibility": "Meta Inc.",
                "pnp_device_id": r"ROOT\DISPLAY\0000",
                "pci_vendor_id": None, "pci_device_id": None, "pci_subsystem_id": None,
                "adapter_ram_bytes": None, "driver": "5.3.57.114", "windows_status": "OK",
                "video_processor": None, "display_resolution": None, "adapter_type": "virtual",
            },
            {
                "name": "Intel(R) UHD Graphics 770", "vendor": "Intel", "adapter_compatibility": "Intel Corporation",
                "pnp_device_id": r"PCI\VEN_8086&DEV_A780&SUBSYS_88821043&REV_04\3&11583659&0&10",
                "pci_vendor_id": "8086", "pci_device_id": "A780", "pci_subsystem_id": "88821043",
                "adapter_ram_bytes": 1073741824, "driver": "31.0.101.5590", "windows_status": "OK",
                "video_processor": "Intel(R) UHD Graphics Family", "display_resolution": None, "adapter_type": "integrated",
            },
            {
                "name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "adapter_compatibility": "NVIDIA",
                "pnp_device_id": r"PCI\VEN_10DE&DEV_2684&SUBSYS_51031462&REV_A1\4&365B4216&0&0008",
                "pci_vendor_id": "10DE", "pci_device_id": "2684", "pci_subsystem_id": "51031462",
                "adapter_ram_bytes": 4293918720, "driver": "32.0.16.2147", "windows_status": "OK",
                "video_processor": "NVIDIA GeForce RTX 4090", "display_resolution": "1920x1080 @ 165 Hz", "adapter_type": "discrete",
            },
        ]
        merged = telemetry.merge_gpu_inventories(nv_gpus, wmi_rows)
        # 2 NVIDIA + 2 non-NVIDIA = 4 total (ZERO double-counting of RTX 4090 or RTX A4000!)
        self.assertEqual(len(merged), 4)
        self.assertEqual([g["index"] for g in merged], [0, 1, 2, 3])
        self.assertEqual(merged[0]["uuid"], UUID_4090)
        self.assertEqual(merged[0]["windows_driver_version"], "32.0.16.2147")
        self.assertEqual(merged[0]["display_resolution"], "1920x1080 @ 165 Hz")
        self.assertTrue(merged[0]["tunable"])
        self.assertEqual(merged[1]["uuid"], UUID_A4000)
        self.assertEqual(merged[1]["pnp_device_id"], r"PCI\VEN_10DE&DEV_24B0&SUBSYS_14AD10DE&REV_A1\4&28D5D421&0&00E8")

        meta = merged[2]
        self.assertEqual(meta["name"], "Meta Virtual Monitor")
        self.assertEqual(meta["vendor"], "Meta Inc.")
        self.assertEqual(meta["adapter_type"], "virtual")
        self.assertTrue(meta["inventory_only"])
        self.assertFalse(meta["available"])
        self.assertFalse(meta["tunable"])
        self.assertEqual(meta["metrics_status"]["temperature"], "unavailable")
        self.assertIsNone(meta["temperature_c"])

        intel = merged[3]
        self.assertEqual(intel["name"], "Intel(R) UHD Graphics 770")
        self.assertEqual(intel["vendor"], "Intel")
        self.assertEqual(intel["adapter_type"], "integrated")
        self.assertEqual(intel["adapter_ram_bytes"], 1073741824)
        self.assertEqual(intel["windows_status"], "OK")
        self.assertTrue(intel["inventory_only"])
        self.assertFalse(intel["tunable"])

        # Identical dual NVIDIA cards (same VEN/DEV/SUBSYS) must claim 1-to-1 without double-counting
        two_4090s = [dict(nv_gpus[0], index=0, uuid="GPU-4090-A"), dict(nv_gpus[0], index=1, uuid="GPU-4090-B")]
        two_wmi = [dict(wmi_rows[3]), dict(wmi_rows[3], pnp_device_id=r"PCI\VEN_10DE&DEV_2684&SUBSYS_51031462&REV_A1\4&SECOND")]
        dedup_identical = telemetry.merge_gpu_inventories(two_4090s, two_wmi)
        self.assertEqual(len(dedup_identical), 2)

        # Non-NVIDIA-only host (no NVML GPUs): other adapters still enumerated cleanly
        non_nv_only = telemetry.merge_gpu_inventories([], [wmi_rows[2], wmi_rows[1]])
        self.assertEqual(len(non_nv_only), 2)
        self.assertTrue(all(g["inventory_only"] for g in non_nv_only))

    def test_hardware_gpus_top_level_and_backward_compatibility(self):
        cfg = {"telemetry_seconds": 1, "history_points": 10, "gpu_poll_seconds": 2, "sensor_poll_seconds": 5}
        tel = telemetry.Telemetry(cfg)
        dual = _sample_dual_gpus()
        merged_list = telemetry.merge_gpu_inventories(dual["gpus"], [{
            "name": "AMD Radeon RX 7900 XTX", "vendor": "AMD", "pnp_device_id": r"PCI\VEN_1002&DEV_744C\1",
            "pci_vendor_id": "1002", "pci_device_id": "744C", "adapter_ram_bytes": 4293918720,
            "driver": "31.0.24002.92", "windows_status": "OK", "adapter_type": "discrete",
        }])
        primary = dict(merged_list[0])
        primary["gpus"] = merged_list
        primary["by_uuid"] = {g["uuid"]: g for g in merged_list if g.get("uuid")}
        primary["device_count"] = len(merged_list)
        with tel.lock:
            tel.current["gpu"] = primary
            tel.current["gpus"] = list(merged_list)
            tel.current["cpu_active_percent"] = 14.2
            tel.current["cpu_kernel_percent"] = 2.1
            tel.current["logical_cpus"] = []
            tel.current["ram_percent"] = 33.0
            tel.current["sampled_at"] = ws._utc_now()
        snap = tel.snapshot()
        # Top-level hardware.gpus exposes ALL detected GPUs
        self.assertEqual(len(snap["gpus"]), 3)
        self.assertEqual(snap["gpus"][0]["uuid"], UUID_4090)
        self.assertEqual(snap["gpus"][1]["uuid"], UUID_A4000)
        self.assertEqual(snap["gpus"][2]["vendor"], "AMD")
        # Legacy hardware.gpu remains fully backward-compatible for Hermes plugin / consumers
        self.assertTrue(snap["gpu"]["available"])
        self.assertEqual(snap["gpu"]["name"], "NVIDIA GeForce RTX 4090")
        self.assertEqual(snap["gpu"]["device_count"], 3)
        # history_sample preserves legacy keys + per-GPU series
        hs = telemetry.history_sample(snap)
        self.assertEqual(hs["gpu"], 5.0)
        self.assertEqual(len(hs["gpus"]), 2)
        self.assertEqual(hs["gpus"][1]["id"], UUID_A4000)

    def test_gpu_control_multigpu_uuid_switching_and_readonly_other_devices(self):
        ctrl = gpu_control.GPUControl()
        dual = _sample_dual_gpus()
        ctrl.devices = [
            {"index": 0, "uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090"},
            {"index": 1, "uuid": UUID_A4000, "name": "NVIDIA RTX A4000"},
        ]
        ctrl.target = UUID_4090
        ctrl.sample = dual["gpus"][0]
        ctrl.samples_by_uuid = {UUID_4090: dual["gpus"][0], UUID_A4000: dual["gpus"][1]}
        ctrl.other_devices = [{
            "id": r"wmi:ROOT\DISPLAY\0000", "name": "Meta Virtual Monitor", "vendor": "Meta Inc.",
            "adapter_type": "virtual", "driver": "5.3.57.114", "windows_status": "OK",
            "inventory_only": True, "tunable": False,
        }]
        snap0 = ctrl.snapshot()
        self.assertEqual(snap0["selected"], UUID_4090)
        self.assertEqual(len(snap0["devices"]), 2)
        self.assertEqual(len(snap0["all_devices"]), 3)
        self.assertTrue(snap0["all_devices"][0]["tunable"])
        self.assertTrue(snap0["all_devices"][1]["tunable"])
        self.assertFalse(snap0["all_devices"][2]["tunable"])
        self.assertTrue(snap0["all_devices"][2]["read_only"])

        # Switch target cleanly to RTX A4000 by UUID (invalidates stale prior sample until fresh probe)
        res = ctrl.request({"action": "select", "device": UUID_A4000})
        self.assertEqual(res["state"], "SELECTED")
        self.assertEqual(res["selected"], UUID_A4000)
        snap1 = ctrl.snapshot()
        self.assertEqual(snap1["selected"], UUID_A4000)
        self.assertFalse(snap1["sample"]["available"])
        self.assertEqual(snap1["samples_by_uuid"][UUID_A4000]["uuid"], UUID_A4000)

        # Reject non-NVIDIA / unknown device selection
        with self.assertRaises(ValueError):
            ctrl.request({"action": "select", "device": r"wmi:ROOT\DISPLAY\0000"})

    def test_hardware_inventory_unified_gpu_dedup(self):
        nv_prov = {
            "status": "READY",
            "data": {
                "device_count": 2,
                "devices": [
                    {"index": 0, "uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "pci_device_vendor_id": "268410DE", "pci_subsystem_id": "51031462"},
                    {"index": 1, "uuid": UUID_A4000, "name": "NVIDIA RTX A4000", "pci_device_vendor_id": "24B010DE", "pci_subsystem_id": "14AD10DE"},
                ],
            },
        }
        cim_prov = {
            "status": "READY",
            "data": {
                "display_adapters": {
                    "status": "READY",
                    "data": [
                        {"Name": "NVIDIA RTX A4000", "AdapterCompatibility": "NVIDIA", "DriverVersion": "32.0.16.2147", "PNPDeviceID": r"PCI\VEN_10DE&DEV_24B0&SUBSYS_14AD10DE\1", "Status": "OK"},
                        {"Name": "Meta Virtual Monitor", "AdapterCompatibility": "Meta Inc.", "DriverVersion": "5.3.57.114", "PNPDeviceID": r"ROOT\DISPLAY\0000", "Status": "OK"},
                        {"Name": "NVIDIA GeForce RTX 4090", "AdapterCompatibility": "NVIDIA", "DriverVersion": "32.0.16.2147", "PNPDeviceID": r"PCI\VEN_10DE&DEV_2684&SUBSYS_51031462\1", "Status": "OK"},
                    ],
                }
            },
        }
        unified = hardware_inventory.build_unified_gpu_inventory(nv_prov, cim_prov)
        self.assertEqual(len(unified), 3)
        self.assertEqual([g["name"] for g in unified], ["NVIDIA GeForce RTX 4090", "NVIDIA RTX A4000", "Meta Virtual Monitor"])


class MultiEndpointAndDecksTests(unittest.TestCase):
    def _serve_mock_endpoints(self, routes: dict[str, tuple[int, dict]]):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                item = routes.get(self.path)
                if item is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                code, payload = item
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_basalt_and_ollama_multi_endpoint_parsing(self):
        basalt_origin = self._serve_mock_endpoints({
            "/v1/status": (200, {
                "service": "basalt",
                "engine": "basalt-v0.12.0-ada.2",
                "model": "Qwen4-35B-A3B-Abliterated",
                "loaded": True,
                "loading": False,
                "context": {"native": 1048576, "elastic_kv_ceiling": 6291456},
                "concurrency": {"serving": 5, "running": 2, "queued": 1},
                "activity": {"requests": 42, "in_flight": 2, "preemptions": 0},
                "last_timings": {
                    "prompt_per_second": 9840.5,
                    "predicted_per_second": 191.4,
                    "draft_n": 100,
                    "draft_n_accepted": 78,
                },
            }),
            "/slots": (200, [
                {
                    "id": 0, "state": "decoding", "is_processing": True, "tok_s": 110.2,
                    "generated": 250, "prompt_tokens": 4096, "prefill_done": 4096,
                    "ctx_used": 12000, "n_ctx": 1048576, "ttft_s": 0.42,
                    "drafts_offered": 50, "drafts_accepted": 40,
                    "hit": {"vram": 0.94, "cpu": 0.06},
                },
                {
                    "id": 1, "state": "decoding", "is_processing": True, "tok_s": 85.3,
                    "generated": 120, "prompt_tokens": 2048, "prefill_done": 2048,
                    "ctx_used": 8000, "n_ctx": 1048576, "ttft_s": 0.38,
                    "drafts_offered": 50, "drafts_accepted": 35,
                    "hit": {"vram": 0.90, "cpu": 0.10},
                },
            ]),
            "/metrics": (200, {
                "engine": {
                    "quant": "NVFP4",
                    "kv": "nvfp4",
                    "kv_resident": 20480,
                    "kv_room": "bytes:4294967296",
                    "vram_elastic": True,
                    "expert_slots": 6984,
                    "expert_cache_mib": 11510.5,
                    "arena_mib": 17400.0,
                    "vram_free_mib": 2100.0,
                }
            }),
        })
        ollama_origin = self._serve_mock_endpoints({
            "/api/ps": (200, {
                "models": [{
                    "name": "qwen3.5:9b",
                    "context_length": 65536,
                    "size": 6000000000,
                    "size_vram": 6000000000,
                    "details": {"quantization_level": "Q4_K_M"},
                }]
            }),
        })
        deck = ws.probe_inference_endpoints([
            {"id": "basalt_primary", "label": "Basalt 4090", "kind": "basalt", "origin": basalt_origin, "gpu_uuid": UUID_4090},
            {"id": "ollama_local", "label": "Ollama A4000", "kind": "ollama", "origin": ollama_origin, "gpu_uuid": UUID_A4000},
        ])
        self.assertEqual(deck["reachable_count"], 2)
        self.assertEqual(deck["loaded_count"], 2)
        b = deck["endpoints"][0]
        self.assertEqual(b["model"], "Qwen4-35B-A3B-Abliterated")
        self.assertEqual(b["quantization"], "NVFP4")
        self.assertEqual(b["prefill_tok_s"], 9840.5)
        self.assertEqual(b["decode_tok_s"], 195.5)
        self.assertEqual(b["ttft_s"], 0.4)
        self.assertEqual(b["active_lanes"], 2)
        self.assertEqual(b["configured_ctx"], 1048576)
        self.assertEqual(b["populated_ctx"], 20000)
        self.assertEqual(b["draft_accept_pct"], 75.0)
        self.assertEqual(b["preemptions"], 0)
        self.assertEqual(b["expert_distribution"]["status"], "available")
        self.assertEqual(b["expert_distribution"]["expert_slots"], 6984)
        self.assertEqual(b["expert_distribution"]["vram_hit_pct"], 92.0)
        self.assertEqual(b["kv_allocation"]["status"], "available")
        self.assertEqual(b["kv_allocation"]["kv_type"], "nvfp4")
        self.assertEqual(b["kv_allocation"]["kv_room_bytes"], 4294967296)

        o = deck["endpoints"][1]
        self.assertEqual(o["model"], "qwen3.5:9b")
        self.assertEqual(o["quantization"], "Q4_K_M")

    def test_kanban_read_only_mode_never_mutates_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "kanban.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    """CREATE TABLE tasks(
                        id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT,
                        priority INTEGER, worker_pid INTEGER, consecutive_failures INTEGER,
                        completion_contract TEXT)"""
                )
                conn.execute("CREATE TABLE task_runs(id INTEGER PRIMARY KEY, status TEXT)")
                conn.executemany(
                    "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",
                    [
                        ("t1", "Active task", "running", "worker-1", 5, 1234, 0, "local-only"),
                        ("t2", "Queued task", "ready", "worker-2", 3, None, 0, None),
                        ("t3", "Blocked task", "blocked", "default", 7, None, 2, None),
                        ("t4", "Done task", "done", "worker-1", 2, None, 0, "local-only"),
                    ],
                )
                conn.executemany(
                    "INSERT INTO task_runs VALUES(?,?)",
                    [(1, "done"), (2, "review"), (3, "crashed"), (4, "running")],
                )
                conn.commit()
            finally:
                conn.close()
            before_bytes = db_path.read_bytes()
            a2a = Path(tmp) / "a2a"
            a2a.mkdir()
            (a2a / "ctx-001.jsonl").write_text('{"msg":"hi"}\n', encoding="utf-8")

            deck = ws.read_agents_deck(db_path, a2a, [{"name": "hermes.exe", "cpu_percent": 4.5, "ram_bytes": 512 * 1048576}])
            self.assertEqual(before_bytes, db_path.read_bytes())
            self.assertTrue(deck["read_only"])
            self.assertTrue(deck["kanban_available"])
            self.assertEqual(deck["counts"]["active"], 1)
            self.assertEqual(deck["counts"]["waiting"], 2)
            self.assertEqual(deck["counts"]["completed"], 1)
            self.assertEqual(deck["counts"]["failed"], 1)
            self.assertEqual(deck["verification"]["verified_done"], 1)
            self.assertEqual(deck["verification"]["in_review"], 1)
            self.assertEqual(deck["verification"]["failed_runs"], 1)
            self.assertEqual(deck["a2a"]["conversation_count"], 1)
            self.assertEqual(deck["resources"]["process_count"], 1)

    def test_verdant_mind_reader_and_graceful_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "verdant_metrics.json"
            fb = ws.read_verdant_mind_deck(missing, fallback_intensity="creative", fallback_profile="creative_studio")
            self.assertFalse(fb["available"])
            self.assertEqual(fb["status"], "unavailable")
            self.assertIsNone(fb["experiences_collected"])
            self.assertEqual(fb["learning_intensity"], "creative")

            missing.write_text(json.dumps({
                "experiences_collected": 42,
                "lessons_validated": 11,
                "skills_improved": 3,
                "hypotheses_generated": 9,
                "experiments_completed": 7,
                "repeated_mistakes": 2,
                "capability_changes": 4,
                "training_candidates": 5,
                "learning_intensity": "research",
                "active_profile": "max_ai_swarm",
            }), encoding="utf-8")
            ok = ws.read_verdant_mind_deck(missing)
            self.assertTrue(ok["available"])
            self.assertEqual(ok["status"], "ready")
            self.assertEqual(ok["experiences_collected"], 42)
            self.assertEqual(ok["training_candidates"], 5)
            self.assertEqual(ok["learning_intensity"], "research")


class TransactionalProfileSwitcherTests(unittest.TestCase):
    def _make_manager(self, tmp_dir: Path, **overrides):
        cfg = ws.default_profiles_config(tmp_dir)
        cfg["checkpoint_dir"] = str(tmp_dir / "checkpoints" / "workstation")
        cfg["gpus"]["primary"]["uuid"] = UUID_4090
        cfg["gpus"]["secondary"]["uuid"] = UUID_A4000
        for p in cfg["profiles"].values():
            for role, assign in p["gpu_assignments"].items():
                assign["gpu_uuid"] = UUID_4090 if role == "primary" else UUID_A4000
            for eng in p["engines"]:
                eng["gpu_uuid"] = UUID_4090 if eng.get("gpu_role") == "primary" else UUID_A4000
                eng["drain_timeout_s"] = 0.2
                eng["vram_release_timeout_s"] = 0.2
        cfg_file = tmp_dir / "workstation_profiles.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")

        defaults = dict(
            data_dir=tmp_dir,
            config_path=cfg_file,
            gpu_reader=lambda: _sample_dual_gpus(),
            endpoint_prober=lambda eps: {"endpoints": [], "active_lanes_total": 0, "slots_total": 0, "slots_queued_total": 0, "reachable_count": 0, "loaded_count": 0, "endpoint_count": len(eps)},
            smoke_checker=lambda eng: (True, "mock health ok"),
            engine_launcher=lambda eng, env: 99999,
            engine_stopper=lambda eng: (True, "mock stopped"),
            global_intake_sentinel_path=tmp_dir / "ancilla_intake_paused.json",
            vision_prober=lambda orig: {"available": False, "status": "offline", "origin": orig, "last_comprehension": {"summary": "offline"}},
            event_log_reader=lambda: {
                "status": "healthy", "healthy": True, "fail_closed": False,
                "window_start_utc": ws._utc_now(), "checked_at_utc": ws._utc_now(),
                "providers_checked": list(ws.HARDWARE_HEALTH_PROVIDERS),
                "event_ids_checked": dict(ws.HARDWARE_HEALTH_EVENT_IDS),
                "whea": 0, "nvlddmkm": 0, "display_4101": 0, "kernel_power_41": 0,
                "unexpected_restart": 0, "total_faults": 0, "rc": 0, "error": None,
            },
        )
        defaults.update(overrides)
        return ws.WorkstationManager(**defaults)

    def test_all_12_steps_commit_journal_and_kv_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launched_envs = []
            def launcher(eng, env):
                launched_envs.append((eng["endpoint_id"], dict(env)))
                return 42424

            mgr = self._make_manager(root, engine_launcher=launcher)
            self.assertEqual(mgr.active_profile, "creative_studio")
            with self.assertRaises(ValueError):
                mgr.switch_profile("max_ai_swarm", acknowledge_switch=False)

            tx = mgr.switch_profile("max_ai_swarm", acknowledge_switch=True)
            self.assertEqual(tx["status"], "COMMITTED")
            self.assertFalse(tx["rollback_triggered"])
            self.assertEqual(len(tx["steps"]), 12)
            self.assertTrue(all(s["status"] == "completed" for s in tx["steps"]))
            self.assertEqual([s["step"] for s in tx["steps"]], list(range(1, 13)))
            self.assertEqual(mgr.active_profile, "max_ai_swarm")
            self.assertEqual(mgr.previous_profile, "creative_studio")
            self.assertEqual(mgr.learning_intensity, "research")

            # Verify deterministic hardware UUID bindings in Step 7 & 8
            self.assertEqual(launched_envs[0][1]["CUDA_VISIBLE_DEVICES"], UUID_4090)
            self.assertEqual(launched_envs[1][1]["CUDA_VISIBLE_DEVICES"], UUID_A4000)

            # Verify persistent journal & KV-reconstruction checkpoint on disk
            journal = json.loads((mgr.checkpoint_dir / "journal.json").read_text(encoding="utf-8"))
            self.assertEqual(journal["transactions"][-1]["tx_id"], tx["tx_id"])
            cp = json.loads(Path(tx["checkpoint_path"]).read_text(encoding="utf-8"))
            self.assertIn("kv_reconstruction_metadata", cp)
            self.assertTrue(cp["project_continuity"]["kanban_dispatch_untouched"])

            # Verify persistence across manager restart
            mgr2 = self._make_manager(root)
            self.assertEqual(mgr2.active_profile, "max_ai_swarm")
            self.assertEqual(mgr2.previous_profile, "creative_studio")

    def test_step9_health_failure_triggers_step12_automatic_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = []

            def launcher(eng, env):
                events.append(("launch", eng["endpoint_id"], env["CUDA_VISIBLE_DEVICES"]))
                return 55555

            def stopper(eng):
                events.append(("stop", eng["endpoint_id"]))
                return True, "stopped"

            def smoke(eng):
                # Target max_intelligence fails Step 9 health check; rollback creative_studio passes
                if eng["endpoint_id"] == "basalt_primary":
                    events.append(("smoke_fail", eng["endpoint_id"]))
                    return False, "Injected Step-9 health smoke failure on basalt_primary"
                events.append(("smoke_ok", eng["endpoint_id"]))
                return True, "restored endpoint healthy"

            mgr = self._make_manager(root, engine_launcher=launcher, engine_stopper=stopper, smoke_checker=smoke)
            tx = mgr.switch_profile("max_intelligence", acknowledge_switch=True)

            self.assertEqual(tx["status"], "ROLLED_BACK")
            self.assertTrue(tx["rollback_triggered"])
            self.assertEqual(tx["rollback_status"], "ROLLED_BACK")
            self.assertEqual(tx["steps"][8]["status"], "failed")
            self.assertEqual(tx["steps"][11]["status"], "rolled_back")
            # Active profile & learning intensity restored cleanly to previous
            self.assertEqual(mgr.active_profile, "creative_studio")
            self.assertEqual(mgr.learning_intensity, "creative")
            self.assertFalse(mgr._intake_paused)
            # Failed target engine was unloaded and previous engine restored
            self.assertIn(("stop", "basalt_primary"), events)
            self.assertIn(("launch", "basalt_secondary", UUID_A4000), events)
            self.assertIn(("smoke_ok", "basalt_secondary"), events)

    def test_step6_vram_release_failure_and_step7_missing_uuid_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Step 6 failure: insufficient free VRAM on 4090
            mgr = self._make_manager(root, gpu_reader=lambda: _sample_dual_gpus(free_4090=100.0))
            tx = mgr.switch_profile("max_ai_swarm", acknowledge_switch=True)
            self.assertEqual(tx["status"], "ROLLED_BACK")
            self.assertEqual(tx["steps"][5]["status"], "failed")
            self.assertEqual(mgr.active_profile, "creative_studio")

            # Step 7 failure: secondary UUID absent from live hardware
            only_4090 = _sample_dual_gpus()
            only_4090["gpus"] = [only_4090["gpus"][0]]
            only_4090["by_uuid"] = {UUID_4090: only_4090["gpus"][0]}
            mgr2 = self._make_manager(root, gpu_reader=lambda: only_4090)
            tx2 = mgr2.switch_profile("max_ai_swarm", acknowledge_switch=True)
            self.assertEqual(tx2["status"], "ROLLED_BACK")
            self.assertEqual(tx2["steps"][6]["status"], "failed")

    def test_step5_never_terminates_unrelated_user_apps(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = self._make_manager(Path(tmp), engine_stopper=None)
            mgr._managed_pids["basalt_primary"] = {"pid": 99991, "created": 100.0, "exe": "notepad.exe"}
            fake_proc = MagicMock()
            fake_proc.exe.return_value = r"C:\Windows\System32\notepad.exe"
            fake_proc.create_time.return_value = 100.0
            with patch.object(ws.psutil, "Process", return_value=fake_proc):
                ok, msg = mgr._default_engine_stop({"endpoint_id": "basalt_primary"})
            self.assertFalse(ok)
            self.assertIn("Refused stop", msg)
            fake_proc.terminate.assert_not_called()

    def test_anomaly_monitor_and_passive_hooks_never_auto_kill(self):
        with tempfile.TemporaryDirectory() as tmp:
            hooks_dir = Path(tmp) / "hooks"
            hooks_dir.mkdir()
            (hooks_dir / "gaming_frametime.json").write_text(json.dumps({
                "sampled_at_ms": time.time() * 1000,
                "fps_avg": 90, "fps_1pct_low": 35, "frametime_p99_ms": 42.5, "stutter_count": 3,
            }), encoding="utf-8")
            (hooks_dir / "audio_xruns.json").write_text(json.dumps({
                "sampled_at_ms": time.time() * 1000,
                "xrun_count": 2, "buffer_underruns": 2,
            }), encoding="utf-8")
            mon = ws.WorkstationAnomalyMonitor()
            gpus1 = _sample_dual_gpus(replays_a4000=0)["gpus"]
            mon.evaluate(gpus1, {"cpu_active_percent": 50.0, "ram_percent": 60.0}, {"endpoints": []}, hooks_dir=hooks_dir)
            gpus2 = _sample_dual_gpus(replays_a4000=3)["gpus"]
            gpus2[0]["temperature_c"] = 89.0
            anc_snap = {
                "anomalies": {
                    "leaks": [{"pid": 1234, "name": "leaky_app.exe", "net_mib": 140.5}],
                    "livelocks": [{"pid": 2345, "name": "spin_app.exe", "sustained_s": 42.0}],
                    "recent_hitches": [],
                    "frames": 30,
                    "history_s": 60.0,
                },
                "frozen_apps": [{"pid": 3456, "name": "hung_app.exe"}],
            }
            res = mon.evaluate(gpus2, {"cpu_active_percent": 96.0, "ram_percent": 91.0}, {"endpoints": []},
                               ancilla_snapshot=anc_snap, hooks_dir=hooks_dir)
            self.assertFalse(res["auto_kill_unrelated_apps"])
            self.assertEqual(res["status"], "degraded")
            cats = {a["category"] for a in res["alerts"]}
            self.assertTrue({"gpu_thermal", "pcie_replays", "cpu_pressure", "ram_pressure",
                             "gaming_frametime", "audio_dropouts", "memory_leak", "cpu_livelock",
                             "hung_processes"}.issubset(cats))

    def test_step9_polls_503_loading_to_200_ready_and_rolls_back_on_timeout(self):
        # Verify default ready_timeout_s is 90.0s (VM-R1)
        default_cfg = ws.default_profiles_config()
        self.assertEqual(default_cfg["ready_timeout_s"], 90.0)

        # 1) Endpoint returns HTTP 503 loading for 3 polls, then HTTP 200 ready -> COMMITTED
        state = {"hits": 0, "mode": "503_then_200"}

        class LoadingHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/health":
                    state["hits"] += 1
                    if state["mode"] == "503_then_200" and state["hits"] <= 3:
                        raw = json.dumps({"status": "loading model", "loading": True}).encode("utf-8")
                        self.send_response(503)
                    elif state["mode"] == "always_503":
                        raw = json.dumps({"status": "loading model", "loading": True}).encode("utf-8")
                        self.send_response(503)
                    else:
                        raw = json.dumps({"status": "ok", "loading": False}).encode("utf-8")
                        self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(404)
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), LoadingHandler)
        srv.daemon_threads = True
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        origin = f"http://127.0.0.1:{srv.server_address[1]}"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mgr = self._make_manager(root, smoke_checker=None)
            mgr.config["endpoints"][0]["origin"] = origin
            mgr.config["endpoints"][1]["origin"] = "http://127.0.0.1:1"  # closed optional port for rollback
            for eng in mgr.config["profiles"]["max_intelligence"]["engines"]:
                eng["required"] = False  # Even with required=False, HTTP 503 MUST NOT be treated as passive-ok!
                eng["ready_timeout_s"] = 3.0
                eng["ready_poll_interval_s"] = 0.03
            tx_ok = mgr.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx_ok["status"], "COMMITTED")
            self.assertEqual(tx_ok["readiness_status"], "READY")
            self.assertGreaterEqual(state["hits"], 4)
            self.assertIn("HTTP 200", tx_ok["steps"][8]["detail"]["checks"][0]["detail"])

            # 2) Endpoint stays stuck in HTTP 503 past ready_timeout_s -> Step 9 FAILS -> Step 12 ROLLED_BACK!
            state["hits"] = 0
            state["mode"] = "always_503"
            # Switch back to creative_studio first so we can test creative_studio -> max_intelligence timeout rollback
            mgr.active_profile = "creative_studio"
            mgr.learning_intensity = "creative"
            for eng in mgr.config["profiles"]["max_intelligence"]["engines"]:
                eng["ready_timeout_s"] = 0.25
                eng["ready_poll_interval_s"] = 0.03
            # Make rollback creative_studio endpoint offline-unlaunched passive so rollback succeeds cleanly
            mgr._engine_launcher = lambda eng, env: None
            tx_fail = mgr.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx_fail["status"], "ROLLED_BACK")
            self.assertTrue(tx_fail["rollback_triggered"])
            self.assertEqual(tx_fail["steps"][8]["status"], "failed")
            self.assertIn("503", tx_fail["error"])
            self.assertGreaterEqual(state["hits"], 2)
            self.assertEqual(mgr.active_profile, "creative_studio")

    def test_step1_intake_paused_blocks_switch_reentry_and_exposes_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entered_step9 = threading.Event()
            release_step9 = threading.Event()

            def blocking_smoke(eng):
                entered_step9.set()
                release_step9.wait(timeout=5.0)
                return True, "Ready (HTTP 200)"

            mgr = self._make_manager(root, smoke_checker=blocking_smoke)
            holder = {}

            def worker():
                holder["tx"] = mgr.switch_profile("max_intelligence", acknowledge_switch=True)

            t = threading.Thread(target=worker, daemon=True)
            t.start()
            self.assertTrue(entered_step9.wait(timeout=3.0))

            # While active switch is in flight (Step 1 intake paused), readiness must report STARTING/SWITCHING
            # and re-entrant switch_profile must be blocked cleanly!
            rd = mgr.readiness_status()
            self.assertTrue(rd["intake_paused"])
            self.assertTrue(rd["switch_in_progress"])
            self.assertIn(rd["state"], ("SWITCHING", "STARTING"))
            with self.assertRaises(ws.IntakePausedError):
                mgr.switch_profile("game_development", acknowledge_switch=True)

            release_step9.set()
            t.join(timeout=5.0)
            self.assertEqual(holder["tx"]["status"], "COMMITTED")
            self.assertEqual(mgr.readiness_status()["state"], "READY")

            # Persisted intake_paused.json (e.g., interrupted switch) blocks new switches until rollback clears it
            ws._atomic_write_json(mgr._intake_flag_file(), {"paused": True, "tx_id": "interrupted"})
            mgr2 = self._make_manager(root)
            self.assertTrue(mgr2._intake_paused)
            self.assertEqual(mgr2.readiness_status()["state"], "INTAKE_PAUSED")
            with self.assertRaises(ws.IntakePausedError):
                mgr2.switch_profile("game_development", acknowledge_switch=True)
            # Manual rollback recovers cleanly from stale pause
            rb = mgr2.rollback_to_previous(acknowledge_switch=True)
            self.assertEqual(rb["status"], "COMMITTED")
            self.assertFalse(mgr2._intake_paused)
            self.assertEqual(mgr2.readiness_status()["state"], "READY")


class WorkstationHttpApiAndPrivacyTests(unittest.TestCase):
    def test_workstation_api_contract_csrf_origin_and_zero_secret_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Isolate workstation_profiles.json inside tmp_dir so unit tests NEVER touch host checkpoints!
            iso_cfg = ws.default_profiles_config(tmp_dir)
            iso_cfg["checkpoint_dir"] = str(tmp_dir / "checkpoints" / "workstation")
            (tmp_dir / "workstation_profiles.json").write_text(json.dumps(iso_cfg), encoding="utf-8")
            with patch.dict(os.environ, {
                "DEUS_WORKSTATION_CONFIG": "",
                "DEUS_WORKSTATION_CHECKPOINT_DIR": "",
                "DEUS_ANCILLA_INTAKE_SENTINEL": str(tmp_dir / "ancilla_intake_paused.json"),
            }):
                runtime = portable_monitor.Runtime(tmp_dir)
            # Replace workstation readers with fast deterministic mocks (never touches GPUs or host services)
            runtime.workstation._gpu_reader = lambda: _sample_dual_gpus()
            runtime.workstation._endpoint_prober = lambda eps: {
                "sampled_at": ws._utc_now(), "endpoint_count": len(eps), "reachable_count": 0,
                "loaded_count": 0, "aggregate_decode_tok_s": None, "aggregate_prefill_tok_s": None,
                "active_lanes_total": 0, "slots_total": 0, "slots_queued_total": 0,
                "preemptions_total": None, "endpoints": [],
            }
            runtime.workstation._smoke_checker = lambda eng: (True, "ok")
            runtime.workstation._engine_launcher = lambda eng, env: None
            runtime.workstation._engine_stopper = lambda eng: (True, "ok")
            runtime.workstation._vision_prober = lambda orig: {
                "available": True, "status": "online", "origin": orig, "backend": "dxgi",
                "fps": 30.0, "monitors_count": 2, "redaction_guard_active": True,
                "db_rows": 120, "db_row_cap": 5000, "idle_llm_calls": 0,
                "last_comprehension": {"app": "TestApp", "state": "idle", "redacted": False, "summary": "TestApp · idle"},
            }
            runtime.workstation._event_log_reader = lambda: {
                "status": "healthy", "healthy": True, "fail_closed": False,
                "window_start_utc": ws._utc_now(), "checked_at_utc": ws._utc_now(),
                "providers_checked": list(ws.HARDWARE_HEALTH_PROVIDERS),
                "event_ids_checked": dict(ws.HARDWARE_HEALTH_EVENT_IDS),
                "whea": 0, "nvlddmkm": 0, "display_4101": 0, "kernel_power_41": 0,
                "unexpected_restart": 0, "total_faults": 0, "rc": 0, "error": None,
            }

            srv = portable_monitor.Server(("127.0.0.1", 0), None)
            port = srv.server_address[1]
            srv.RequestHandlerClass = portable_monitor.handler_for(runtime, port)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            origin = f"http://127.0.0.1:{port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def get(path, headers=None):
                req = urllib.request.Request(origin + path, headers=headers or {})
                try:
                    with opener.open(req, timeout=5) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode("utf-8"))

            def post(path, body, headers=None):
                req = urllib.request.Request(
                    origin + path,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json", **(headers or {})},
                    method="POST",
                )
                try:
                    with opener.open(req, timeout=5) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode("utf-8"))

            code, st = get("/api/workstation/status")
            self.assertEqual(code, 200)
            token = st["request_token"]
            self.assertTrue(token)
            self.assertEqual(st["gpus"]["device_count"], 2)
            self.assertEqual(len(st["profiles"]), 4)
            self.assertEqual(st["readiness"]["state"], "READY")

            # Zero token exposure in non-token endpoints
            for pub in ("/api/workstation/profiles", "/api/workstation/journal", "/api/workstation/anomalies", "/api/workstation/vision", "/api/status"):
                pcode, pdata = get(pub)
                self.assertEqual(pcode, 200)
                self.assertNotIn(token, json.dumps(pdata))

            # Reject missing Origin (403)
            code, _ = post("/api/workstation/switch", {"profile": "max_ai_swarm", "acknowledge_switch": True},
                           headers={"X-Deus-Workstation-Token": token})
            self.assertEqual(code, 403)

            # Reject bad CSRF token (403)
            code, _ = post("/api/workstation/switch", {"profile": "max_ai_swarm", "acknowledge_switch": True},
                           headers={"Origin": origin, "X-Deus-Workstation-Token": "wrong-token"})
            self.assertEqual(code, 403)

            # When intake_paused is active, /api/workstation/switch returns 409 with clear readiness status
            runtime.workstation._intake_paused = True
            code, paused_resp = post("/api/workstation/switch", {"profile": "max_ai_swarm", "acknowledge_switch": True},
                                     headers={"Origin": origin, "X-Deus-Workstation-Token": token})
            self.assertEqual(code, 409)
            self.assertTrue(paused_resp.get("intake_paused"))
            self.assertEqual(paused_resp.get("readiness", {}).get("state"), "INTAKE_PAUSED")
            runtime.workstation._intake_paused = False

            # Valid switch (200)
            code, tx = post("/api/workstation/switch", {"profile": "max_ai_swarm", "acknowledge_switch": True, "dry_run": False},
                            headers={"Origin": origin, "X-Deus-Workstation-Token": token})
            self.assertEqual(code, 200)
            self.assertEqual(tx["status"], "COMMITTED")

            # Valid manual rollback (200)
            code, rb = post("/api/workstation/rollback", {"acknowledge_switch": True},
                            headers={"Origin": origin, "X-Deus-Workstation-Token": token})
            self.assertEqual(code, 200)
            self.assertEqual(rb["to_profile"], "creative_studio")

            # Valid learning intensity update (200)
            code, li = post("/api/workstation/learning-intensity", {"intensity": "idle"},
                            headers={"Origin": origin, "X-Deus-Workstation-Token": token})
            self.assertEqual(code, 200)
            self.assertEqual(li["learning_intensity"], "idle")

    def test_zero_private_owner_literals_in_bundled_sources(self):
        checked = 0
        for p in [ROOT / "index.html", ROOT / "suite.js", ROOT / "suite.css", ROOT / "portable_ui.js",
                  *(ROOT / "portable_backend").glob("*.py")]:
            text = p.read_text(encoding="utf-8-sig")
            match = build_release.PRIVATE_PATTERN.search(text)
            self.assertIsNone(match, f"Owner-specific literal {match.group(0) if match else ''} found in {p.name}")
            checked += 1
        self.assertGreaterEqual(checked, 30)


class HardeningV0142Tests(unittest.TestCase):
    """Tests for v0.14.2 VM-R1, VM-R2, VM-R4, Verdant Vision (:8772), and Verdant Mind v1.5."""

    def _serve_custom(self, handler_cls):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        srv.daemon_threads = True
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_vm_r1_explicit_readiness_states_models_fallback_and_no_503_ready_lie(self):
        self.assertEqual(ws.READINESS_STATES, ("STARTING", "READY", "DEGRADED", "FAILED"))

        # 1) Endpoint returning HTTP 503 on /health must probe as STARTING (never offline, never READY)
        mode = {"behavior": "503_loading", "model_hits": 0}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if mode["behavior"] == "503_loading":
                    raw = json.dumps({"status": "loading model", "loading": True}).encode("utf-8")
                    self.send_response(503)
                elif mode["behavior"] == "models_only":
                    if self.path == "/health":
                        self.send_response(404)
                        self.end_headers()
                        return
                    if self.path == "/v1/models":
                        mode["model_hits"] += 1
                        raw = json.dumps({"data": [{"id": "Qwen4-35B"}]}).encode("utf-8")
                        self.send_response(200)
                    else:
                        self.send_response(404)
                        self.end_headers()
                        return
                else:
                    raw = json.dumps({"error": "crash"}).encode("utf-8")
                    self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        origin = self._serve_custom(Handler)
        probed_503 = ws.probe_inference_endpoints([
            {"id": "basalt_primary", "label": "Basalt", "kind": "basalt", "origin": origin},
        ])
        ep0 = probed_503["endpoints"][0]
        self.assertTrue(ep0["reachable"])
        self.assertTrue(ep0["loading"])
        self.assertFalse(ep0["loaded"])
        self.assertEqual(ep0["http_status"], 503)
        self.assertEqual(ep0["readiness_state"], "STARTING")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = TransactionalProfileSwitcherTests()
            mgr = helper._make_manager(root, smoke_checker=None)
            mgr.config["endpoints"][0]["origin"] = origin

            # Live readiness_status() must report STARTING (NOT READY) when any endpoint is 503/loading
            rd_start = mgr.readiness_status(probed_503)
            self.assertEqual(rd_start["state"], "STARTING")
            self.assertEqual(rd_start["canonical_state"], "STARTING")
            self.assertEqual(rd_start["engines_starting"], 1)

            # Live readiness_status() must report DEGRADED when an active-profile optional engine is offline
            rd_deg = mgr.readiness_status({"endpoints": [
                {"id": "basalt_secondary", "reachable": False, "loaded": False, "loading": False, "readiness_state": "OFFLINE"},
            ]})
            self.assertEqual(rd_deg["state"], "DEGRADED")
            self.assertEqual(rd_deg["canonical_state"], "DEGRADED")

            # Live readiness_status() must report FAILED when an active engine is 500/FAILED
            rd_fail = mgr.readiness_status({"endpoints": [
                {"id": "basalt_secondary", "reachable": True, "loaded": False, "loading": False, "http_status": 500, "readiness_state": "FAILED"},
            ]})
            self.assertEqual(rd_fail["state"], "FAILED")
            self.assertEqual(rd_fail["canonical_state"], "FAILED")

            # Step 9 optional_timeout_mode="degraded" on HTTP 503 MUST report STARTING/COMMITTED_DEGRADED, NEVER READY!
            for eng in mgr.config["profiles"]["max_intelligence"]["engines"]:
                eng["required"] = False
                eng["optional_timeout_mode"] = "degraded"
                eng["ready_timeout_s"] = 0.15
                eng["ready_poll_interval_s"] = 0.03
            tx_deg = mgr.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx_deg["status"], "COMMITTED_DEGRADED")
            self.assertEqual(tx_deg["readiness_status"], "STARTING")
            self.assertNotEqual(tx_deg["readiness_status"], "READY")
            self.assertEqual(tx_deg["steps"][8]["detail"]["checks"][0]["readiness"], "STARTING")

            # Step 9 /v1/models fallback when /health returns 404 -> READY + COMMITTED
            mode["behavior"] = "models_only"
            mgr.active_profile = "creative_studio"
            for eng in mgr.config["profiles"]["max_intelligence"]["engines"]:
                eng["optional_timeout_mode"] = "rollback"
                eng["ready_timeout_s"] = 2.0
            tx_models = mgr.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx_models["status"], "COMMITTED")
            self.assertEqual(tx_models["readiness_status"], "READY")
            self.assertGreaterEqual(mode["model_hits"], 1)

    def test_vm_r2_global_intake_sentinel_and_honest_step10_replay_modes(self):
        replay_posts = []

        class ReplayHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                replay_posts.append((self.path, body))
                raw = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        replay_origin = self._serve_custom(ReplayHandler)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sentinel_path = root / "BSTaskManager" / "ancilla_intake_paused.json"
            observed_in_step9 = {}

            def smoke_observing_sentinel(eng):
                observed_in_step9["sentinel"] = ws.read_global_intake_sentinel(sentinel_path)
                return True, "Ready (HTTP 200)"

            helper = TransactionalProfileSwitcherTests()
            mgr = helper._make_manager(
                root,
                smoke_checker=smoke_observing_sentinel,
                global_intake_sentinel_path=sentinel_path,
            )
            mgr.config["endpoints"][0]["origin"] = replay_origin

            # 1) Default switch with no replay callback/summary -> honest metadata_checkpoint_receipt
            tx1 = mgr.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx1["status"], "COMMITTED")
            # Sentinel was atomically written & observed paused during Steps 1-10
            self.assertTrue(observed_in_step9["sentinel"]["exists"])
            self.assertTrue(observed_in_step9["sentinel"]["paused"])
            self.assertEqual(observed_in_step9["sentinel"]["tx_id"], tx1["tx_id"])
            # Sentinel cleared after Step 11
            self.assertFalse(sentinel_path.exists())
            self.assertFalse(ws.read_global_intake_sentinel(sentinel_path)["paused"])
            # Step 10 honestly reports metadata_checkpoint_receipt
            self.assertEqual(tx1["replay_mode"], "metadata_checkpoint_receipt")
            self.assertEqual(tx1["steps"][9]["detail"]["replay_mode"], "metadata_checkpoint_receipt")
            self.assertFalse(tx1["steps"][9]["detail"]["replay_verified"])

            # 2) Switch with verified replay_callback while READY -> verified_context_replay
            seen_cp = {}

            def cb(cp_doc, ready_eps):
                seen_cp["tx_id"] = cp_doc["tx_id"]
                seen_cp["ready_count"] = len(ready_eps)
                # Global sentinel must STILL be paused during Step 10!
                seen_cp["sentinel_during_step10"] = ws.read_global_intake_sentinel(sentinel_path)
                return {"verified": True, "replayed_tokens": 128}

            tx2 = mgr.switch_profile("max_ai_swarm", acknowledge_switch=True, replay_callback=cb)
            self.assertEqual(tx2["status"], "COMMITTED")
            self.assertTrue(seen_cp["sentinel_during_step10"]["paused"])
            self.assertEqual(tx2["replay_mode"], "verified_context_replay")
            self.assertTrue(tx2["steps"][9]["detail"]["replay_verified"])
            self.assertFalse(sentinel_path.exists())

            # 3) Switch with built-in checkpoint_replay hitting READY loopback endpoint -> verified_context_replay
            mgr.active_profile = "creative_studio"
            tx3 = mgr.switch_profile(
                "max_intelligence",
                acknowledge_switch=True,
                checkpoint_replay={"summary": "Resume task t_demo with 2 active lanes"},
            )
            self.assertEqual(tx3["status"], "COMMITTED")
            self.assertEqual(tx3["replay_mode"], "verified_context_replay")
            self.assertTrue(tx3["steps"][9]["detail"]["replay_verified"])
            self.assertEqual(len(replay_posts), 1)
            self.assertEqual(replay_posts[0][0], "/v1/chat/completions")

            # 4) Rollback clears global sentinel cleanly
            mgr_rb = helper._make_manager(
                root,
                smoke_checker=lambda eng: (False, "injected step9 failure") if eng["endpoint_id"] == "basalt_primary" else (True, "ok"),
                global_intake_sentinel_path=sentinel_path,
            )
            mgr_rb.active_profile = "creative_studio"
            tx_rb = mgr_rb.switch_profile("max_intelligence", acknowledge_switch=True)
            self.assertEqual(tx_rb["status"], "ROLLED_BACK")
            self.assertFalse(sentinel_path.exists())

            # 5) External persisted global sentinel blocks switches on startup until rollback clears it
            ws._atomic_write_json(sentinel_path, {"schema": ws.SCHEMA_INTAKE_SENTINEL, "paused": True, "tx_id": "external_tx"})
            mgr_ext = helper._make_manager(root, global_intake_sentinel_path=sentinel_path)
            self.assertTrue(mgr_ext.readiness_status()["global_intake_paused"])
            with self.assertRaises(ws.IntakePausedError):
                mgr_ext.switch_profile("game_development", acknowledge_switch=True)

    def test_vm_r4_fail_closed_event_log_and_missing_gpu_health_gate(self):
        # 1) Nonzero rc -> fails closed (NEVER 0 faults / healthy) + exposes required metadata
        with patch.object(platform_review.subprocess, "run", return_value=MagicMock(returncode=1, stdout=b"", stderr=b"access denied")):
            res_rc = platform_review.query_hardware_event_health(since_boot=True)
        self.assertEqual(res_rc["status"], "unavailable")
        self.assertFalse(res_rc["healthy"])
        self.assertTrue(res_rc["fail_closed"])
        self.assertIsNone(res_rc["total_faults"])
        self.assertEqual(res_rc["rc"], 1)
        self.assertTrue(res_rc["window_start_utc"])
        self.assertEqual(set(res_rc["providers_checked"]), {
            "Microsoft-Windows-WHEA-Logger", "nvlddmkm", "Display", "Microsoft-Windows-Kernel-Power"
        })
        self.assertEqual(res_rc["event_ids_checked"]["Display"], [4101])
        self.assertEqual(res_rc["event_ids_checked"]["Microsoft-Windows-Kernel-Power"], [41])

        # 2) Timeout -> fails closed
        with patch.object(platform_review.subprocess, "run", side_effect=platform_review.subprocess.TimeoutExpired("pwsh", 12)):
            res_to = platform_review.query_hardware_event_health(window_days=7)
        self.assertEqual(res_to["status"], "unavailable")
        self.assertFalse(res_to["healthy"])
        self.assertTrue(res_to["fail_closed"])
        self.assertIsNone(res_to["total_faults"])
        self.assertIn("timed out", res_to["error"])

        # 3) JSON parse error -> fails closed
        with patch.object(platform_review.subprocess, "run", return_value=MagicMock(returncode=0, stdout=b"NOT_JSON")):
            res_bad = platform_review.query_hardware_event_health()
        self.assertEqual(res_bad["status"], "unavailable")
        self.assertFalse(res_bad["healthy"])
        self.assertIsNone(res_bad["total_faults"])

        # 4) Partial provider failure -> fails closed (degraded, total_faults=None)
        partial_json = json.dumps({
            "whea": {"ok": True, "count": 0, "err": None},
            "nvlddmkm": {"ok": False, "count": None, "err": "ProviderError"},
            "display_4101": {"ok": True, "count": 0, "err": None},
            "kernel_power_41": {"ok": True, "count": 0, "err": None},
        }).encode("utf-8")
        with patch.object(platform_review.subprocess, "run", return_value=MagicMock(returncode=0, stdout=partial_json)):
            res_part = platform_review.query_hardware_event_health()
        self.assertEqual(res_part["status"], "degraded")
        self.assertFalse(res_part["healthy"])
        self.assertTrue(res_part["fail_closed"])
        self.assertIsNone(res_part["total_faults"])

        # 5) Clean 0 faults -> healthy + metadata present
        clean_json = json.dumps({
            "whea": {"ok": True, "count": 0, "err": None},
            "nvlddmkm": {"ok": True, "count": 0, "err": None},
            "display_4101": {"ok": True, "count": 0, "err": None},
            "kernel_power_41": {"ok": True, "count": 0, "err": None},
        }).encode("utf-8")
        with patch.object(platform_review.subprocess, "run", return_value=MagicMock(returncode=0, stdout=clean_json)):
            res_ok = platform_review.query_hardware_event_health()
        self.assertEqual(res_ok["status"], "healthy")
        self.assertTrue(res_ok["healthy"])
        self.assertEqual(res_ok["total_faults"], 0)
        self.assertTrue(res_ok["window_start_utc"])

        # 6) Missing/empty GPU inventory MUST fail closed even when event log is 0 faults!
        hw_no_gpu = ws.evaluate_hardware_health({"available": False, "gpus": []}, res_ok)
        self.assertIn(hw_no_gpu["status"], ("degraded", "unavailable"))
        self.assertFalse(hw_no_gpu["healthy"])
        self.assertTrue(hw_no_gpu["fail_closed"])

        mon = ws.WorkstationAnomalyMonitor()
        anom_no_gpu = mon.evaluate([], {"cpu_active_percent": 10.0, "ram_percent": 30.0}, {"endpoints": []}, hardware_health=hw_no_gpu)
        self.assertIn(anom_no_gpu["status"], ("degraded", "unavailable"))
        self.assertNotEqual(anom_no_gpu["status"], "healthy")
        self.assertIn("gpu_inventory_unavailable", {a["category"] for a in anom_no_gpu["alerts"]})

        # 7) Failed event log with valid GPUs MUST fail closed!
        hw_bad_ev = ws.evaluate_hardware_health(_sample_dual_gpus(), res_rc)
        self.assertIn(hw_bad_ev["status"], ("degraded", "unavailable"))
        self.assertFalse(hw_bad_ev["healthy"])
        anom_bad_ev = mon.evaluate(_sample_dual_gpus()["gpus"], {"cpu_active_percent": 10.0, "ram_percent": 30.0}, {"endpoints": []}, hardware_health=hw_bad_ev)
        self.assertIn(anom_bad_ev["status"], ("degraded", "unavailable"))
        self.assertNotEqual(anom_bad_ev["status"], "healthy")

        # 8) Boot-recovery faults vs post-boot runtime faults breakdown stays fail-closed (degraded, NEVER healthy)
        boot_fault_json = json.dumps({
            "whea": {"ok": True, "count": 2, "post_boot_count": 0, "err": None},
            "nvlddmkm": {"ok": True, "count": 0, "post_boot_count": 0, "err": None},
            "display_4101": {"ok": True, "count": 0, "post_boot_count": 0, "err": None},
            "kernel_power_41": {"ok": True, "count": 1, "post_boot_count": 0, "err": None},
        }).encode("utf-8")
        with patch.object(platform_review.subprocess, "run", return_value=MagicMock(returncode=0, stdout=boot_fault_json)) as mock_run:
            res_boot_faults = platform_review.query_hardware_event_health(
                since_boot=True,
                window_start_utc="2026-12-31T08:11:40.500-06:00",
            )
        # Verify explicit UTC XPath emitted (14:11:40.500Z, NEVER +6h shifted or FilterHashtable!)
        ps_cmd = mock_run.call_args[0][0][-1]
        self.assertIn("-FilterXPath", ps_cmd)
        self.assertNotIn("-FilterHashtable", ps_cmd)
        self.assertNotIn(".ToUniversalTime()\n", ps_cmd)
        self.assertIn("TimeCreated[@SystemTime>='2026-12-31T14:11:40.500Z']", ps_cmd)
        self.assertIn("$postBootUtc='2026-12-31T14:13:40.500Z'", ps_cmd)
        self.assertEqual(res_boot_faults["query_mode"], "xpath_utc")
        self.assertEqual(res_boot_faults["window_start_utc"], "2026-12-31T14:11:40.500Z")
        self.assertEqual(res_boot_faults["post_boot_cutoff_utc"], "2026-12-31T14:13:40.500Z")
        self.assertEqual(res_boot_faults["status"], "degraded")
        self.assertFalse(res_boot_faults["healthy"])
        self.assertEqual(res_boot_faults["total_faults"], 3)
        self.assertEqual(res_boot_faults["boot_window_faults"], 3)
        self.assertEqual(res_boot_faults["post_boot_runtime_faults"], 0)
        hw_boot_faults = ws.evaluate_hardware_health(_sample_dual_gpus(), res_boot_faults)
        self.assertEqual(hw_boot_faults["status"], "degraded")
        self.assertFalse(hw_boot_faults["healthy"])
        self.assertEqual(hw_boot_faults["total_faults"], 3)
        self.assertEqual(hw_boot_faults["boot_window_faults"], 3)
        self.assertEqual(hw_boot_faults["post_boot_runtime_faults"], 0)
        anom_boot_faults = mon.evaluate(
            _sample_dual_gpus()["gpus"],
            {"cpu_active_percent": 10.0, "ram_percent": 30.0},
            {"endpoints": []},
            hardware_health=hw_boot_faults,
        )
        self.assertEqual(anom_boot_faults["status"], "degraded")
        fault_alerts = [a for a in anom_boot_faults["alerts"] if a["category"] == "hardware_event_faults"]
        self.assertEqual(len(fault_alerts), 1)
        self.assertIn("3 boot-recovery <=120s, 0 post-boot runtime", fault_alerts[0]["message"])

    @unittest.skipUnless(sys.platform == "win32", "Live Windows System Event Log XPath parity test")
    def test_vm_r4_live_powershell_xpath_utc_parity_no_6h_shift(self):
        """Non-mocked live Windows PowerShell 5.1 Get-WinEvent UTC parity test.

        Proves:
        1. Explicit -FilterXPath with TimeCreated[@SystemTime>='...Z'] catches a real recent
           Windows System log event positioned only 60s inside the query window (would FAIL with
           count==0 if PowerShell 5.1 shifted StartTime +6h into the future in UTC-negative zones).
        2. Live query_hardware_event_health(since_boot=True) matches an independent local-time
           Get-WinEvent -Verbose reference query across all 4 providers with exact UTC parity
           and honest boot-window vs post-boot runtime fault accounting.
        3. Live 7-day query_hardware_event_health(window_days=7) succeeds without 6-hour blind spot.
        """
        import datetime as dt
        import subprocess
        import psutil

        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        # 1) Probe the most recent real event in the Windows System Event Log
        probe_script = (
            "$ErrorActionPreference='Stop'\n"
            "$e=Get-WinEvent -LogName 'System' -MaxEvents 1 -ErrorAction Stop\n"
            "@{provider=$e.ProviderName;id=[int]$e.Id;record_id=[int64]$e.RecordId;"
            "time_utc=$e.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ')}"
            " | ConvertTo-Json -Compress\n"
        )
        probe = subprocess.run(
            [str(ps), "-NonInteractive", "-NoProfile", "-Command", probe_script],
            capture_output=True, text=True, check=True, timeout=15, creationflags=flags,
        )
        latest = json.loads(probe.stdout)
        ev_dt = platform_review._parse_utc_datetime(latest["time_utc"])
        # Window starts ONLY 60 seconds before the real event -> ANY +6h shift would miss it!
        win_start = ev_dt - dt.timedelta(seconds=60)
        xpath = platform_review.build_event_xpath(latest["provider"], win_start, latest["id"])
        self.assertIn(f"TimeCreated[@SystemTime>='{platform_review._format_xpath_utc(win_start)}']", xpath)
        catch_script = (
            "$ErrorActionPreference='Stop'\n"
            f"$evts=@(Get-WinEvent -LogName 'System' -FilterXPath \"{xpath}\" -MaxEvents 1000 -ErrorAction Stop)\n"
            f"@{{count=$evts.Count;found_record=($evts.RecordId -contains {int(latest['record_id'])})}}"
            " | ConvertTo-Json -Compress\n"
        )
        caught = subprocess.run(
            [str(ps), "-NonInteractive", "-NoProfile", "-Command", catch_script],
            capture_output=True, text=True, check=True, timeout=15, creationflags=flags,
        )
        caught_doc = json.loads(caught.stdout)
        self.assertGreaterEqual(caught_doc["count"], 1, f"XPath failed to catch recent System event: {latest}")
        self.assertTrue(caught_doc["found_record"], f"Exact RecordId missing from XPath query: {latest}")

        # 2) Run real non-mocked query_hardware_event_health(since_boot=True) and cross-check
        #    against an independent Get-WinEvent -FilterHashtable (LocalTime) + -Verbose XPath proof
        live_boot = platform_review.query_hardware_event_health(since_boot=True, timeout_s=15.0)
        self.assertEqual(live_boot["rc"], 0)
        self.assertFalse(live_boot["fail_closed"])
        self.assertEqual(live_boot["query_mode"], "xpath_utc")
        self.assertTrue(live_boot["window_start_utc"].endswith("Z"))
        self.assertIsInstance(live_boot["total_faults"], int)
        self.assertIsInstance(live_boot["boot_window_faults"], int)
        self.assertIsInstance(live_boot["post_boot_runtime_faults"], int)
        self.assertEqual(
            live_boot["boot_window_faults"] + live_boot["post_boot_runtime_faults"],
            live_boot["total_faults"],
        )
        if live_boot["total_faults"] > 0:
            self.assertEqual(live_boot["status"], "degraded")
            self.assertFalse(live_boot["healthy"])
        else:
            self.assertEqual(live_boot["status"], "healthy")
            self.assertTrue(live_boot["healthy"])

        # Cross-verify exact counts against independent LocalTime FilterHashtable + -Verbose UTC check
        ref_script = (
            "$ErrorActionPreference='Stop'\n"
            f"$startLocal=[DateTimeOffset]::Parse('{live_boot['window_start_utc']}',[System.Globalization.CultureInfo]::InvariantCulture).LocalDateTime\n"
            "function RefCount($prov,$id){\n"
            "  $f=@{LogName='System';ProviderName=$prov;StartTime=$startLocal}\n"
            "  if($null -ne $id){$f.Id=$id}\n"
            "  try { $c=@(Get-WinEvent -FilterHashtable $f -MaxEvents 1000 -ErrorAction Stop).Count; return $c }\n"
            "  catch { if($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*'){return 0}; throw }\n"
            "}\n"
            "$v=@()\n"
            "try { Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-Power';Id=41;StartTime=$startLocal} -MaxEvents 1 -Verbose 4>&1 | ForEach-Object { if($_ -is [System.Management.Automation.VerboseRecord]){ $v+=$_.Message } } } catch {}\n"
            "@{\n"
            "  whea=(RefCount 'Microsoft-Windows-WHEA-Logger' $null)\n"
            "  nvlddmkm=(RefCount 'nvlddmkm' $null)\n"
            "  display_4101=(RefCount 'Display' 4101)\n"
            "  kernel_power_41=(RefCount 'Microsoft-Windows-Kernel-Power' 41)\n"
            "  verbose=($v -join ' ')\n"
            "} | ConvertTo-Json -Compress\n"
        )
        ref_proc = subprocess.run(
            [str(ps), "-NonInteractive", "-NoProfile", "-Command", ref_script],
            capture_output=True, text=True, check=True, timeout=15, creationflags=flags,
        )
        ref_doc = json.loads(ref_proc.stdout)
        # Confirm -Verbose reference query targets the exact same UTC second (no +6h shift!)
        expected_sec = live_boot["window_start_utc"][:19]  # YYYY-MM-DDTHH:MM:SS
        self.assertIn(expected_sec, ref_doc["verbose"], f"Reference Verbose XPath mismatch: {ref_doc}")
        self.assertEqual(live_boot["whea"], ref_doc["whea"])
        self.assertEqual(live_boot["nvlddmkm"], ref_doc["nvlddmkm"])
        self.assertEqual(live_boot["display_4101"], ref_doc["display_4101"])
        self.assertEqual(live_boot["kernel_power_41"], ref_doc["kernel_power_41"])

        # 3) Live 7-day query (recent_events) also succeeds via xpath_utc with zero blind spot
        live_7d = platform_review.recent_events()
        self.assertEqual(live_7d["rc"], 0)
        self.assertFalse(live_7d["fail_closed"])
        self.assertEqual(live_7d["query_mode"], "xpath_utc")
        self.assertIsInstance(live_7d["total_faults"], int)
        uptime_s = time.time() - psutil.boot_time()
        if uptime_s < 7 * 86400 - 60:
            self.assertGreaterEqual(live_7d["total_faults"], live_boot["total_faults"])

    def test_verdant_vision_collector_online_paused_redacted_offline_timeout_security(self):
        vstate = {"mode": "online", "redacted": False, "global_stopped": False}

        class VisionHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if vstate["mode"] == "timeout":
                    time.sleep(1.2)
                    self.send_response(200)
                    self.end_headers()
                    return
                if vstate["mode"] == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://example.com/escape")
                    self.end_headers()
                    return
                if self.path == "/health":
                    payload = {
                        "status": "ok", "service": "verdant-vision", "version": "1.0.0",
                        "backend": "dxgi", "read_only": True, "zero_disk_screenshots": True,
                        "global_stopped": vstate["global_stopped"], "active_subscribers": 1,
                    }
                elif self.path == "/metrics":
                    payload = {
                        "service": "verdant-vision", "backend": "dxgi", "uptime_s": 120.5,
                        "global_stopped": vstate["global_stopped"], "capture_fps": 29.4,
                        "vram_current_mb": 14.5, "process_ram_mb": 182.1,
                        "capture_stats": {"actual_fps": 29.4, "target_fps": 30.0, "monitor_count": 2, "running": not vstate["global_stopped"], "backend": "dxgi"},
                        "qwen4_call_count": 0, "idle_llm_calls": 0, "redaction_count": 2,
                        "redactions_by_layer": {"capture": 2, "ocr": 0, "qwen4": 0, "memory": 0, "api": 0},
                        "sqlite_coalesced_events": 900,
                        "memory": {"tier3": {"session_events": 340, "total_session_events": 4200, "max_session_events": 5000, "coalesced_events": 900}},
                    }
                elif self.path == "/v1/vision/current_state":
                    payload = {
                        "global_stopped": vstate["global_stopped"],
                        "redacted": vstate["redacted"],
                        "timestamp_utc": "2026-12-31T16:40:00Z",
                        "active_window": {"app_name": "Antigravity", "title": "SECRET-WINDOW-TITLE-MUST-NOT-LEAK"},
                        "state": "idle",
                        "last_event": {"application": "Antigravity", "event": "region_changed", "current_state": "idle", "redacted": vstate["redacted"], "source": "uia_reflex"},
                    }
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        origin = self._serve_custom(VisionHandler)

        # 1) Online + redacted-safe summary (never leaks window title!)
        v_on = ws.probe_verdant_vision(origin, timeout=0.8)
        self.assertTrue(v_on["available"])
        self.assertEqual(v_on["status"], "online")
        self.assertEqual(v_on["backend"], "dxgi")
        self.assertEqual(v_on["fps"], 29.4)
        self.assertEqual(v_on["monitors_count"], 2)
        self.assertTrue(v_on["redaction_guard_active"])
        self.assertFalse(v_on["currently_redacted"])
        self.assertEqual(v_on["db_rows"], 4200)
        self.assertEqual(v_on["db_row_cap"], 5000)
        self.assertEqual(v_on["idle_llm_calls"], 0)
        self.assertEqual(v_on["last_comprehension"]["app"], "Antigravity")
        self.assertNotIn("SECRET-WINDOW-TITLE-MUST-NOT-LEAK", json.dumps(v_on))

        # 2) Sensitive-window active redaction
        vstate["redacted"] = True
        v_red = ws.probe_verdant_vision(origin, timeout=0.8)
        self.assertTrue(v_red["currently_redacted"])
        self.assertEqual(v_red["last_comprehension"]["app"], "[REDACTED]")
        self.assertIn("[REDACTED]", v_red["last_comprehension"]["summary"])

        # 3) Paused state
        vstate["redacted"] = False
        vstate["global_stopped"] = True
        v_pause = ws.probe_verdant_vision(origin, timeout=0.8)
        self.assertEqual(v_pause["status"], "paused")

        # 4) Redirect refusal
        vstate["mode"] = "redirect"
        v_redir = ws.probe_verdant_vision(origin, timeout=0.8)
        self.assertFalse(v_redir["available"])
        self.assertEqual(v_redir["status"], "offline")

        # 5) Bounded timeout <= 0.8s
        vstate["mode"] = "timeout"
        t0 = time.monotonic()
        v_to = ws.probe_verdant_vision(origin, timeout=0.25)
        elapsed = time.monotonic() - t0
        self.assertFalse(v_to["available"])
        self.assertEqual(v_to["status"], "offline")
        self.assertLess(elapsed, 1.0)

        # 6) Offline closed port
        v_off = ws.probe_verdant_vision("http://127.0.0.1:1", timeout=0.3)
        self.assertFalse(v_off["available"])
        self.assertEqual(v_off["status"], "offline")

        # 7) Non-loopback host refused
        v_ext = ws.probe_verdant_vision("http://example.com:8772", timeout=0.3)
        self.assertFalse(v_ext["available"])
        self.assertIn("non-loopback", v_ext["error"])

    def test_verdant_mind_v15_superset_and_v10_nested_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "verdant_metrics.json"
            # 1) Full v1.5 superset keys
            p.write_text(json.dumps({
                "schema_version": "verdant_mind_v1.5",
                "experiences_collected": 25,
                "lessons_validated": 14,
                "skills_improved": 6,
                "hypotheses_generated": 9,
                "experiments_completed": 11,
                "repeated_mistakes": 2,
                "rollbacks_count": 1,
                "training_candidates": 3,
                "unresolved_questions": 4,
                "model_weight_changes_active": 0,
                "auto_weight_promotion_allowed": False,
                "learning_intensity": "research",
                "active_profile": "MAX AI SWARM",
                "last_cycle_utc": "2026-12-31T16:35:00Z",
            }), encoding="utf-8")
            v15 = ws.read_verdant_mind_deck(p)
            self.assertTrue(v15["available"])
            self.assertEqual(v15["schema_version"], "verdant_mind_v1.5")
            self.assertEqual(v15["rollbacks_count"], 1)
            self.assertEqual(v15["unresolved_questions"], 4)
            self.assertEqual(v15["model_weight_changes_active"], 0)
            self.assertFalse(v15["auto_weight_promotion_allowed"])
            self.assertEqual(v15["last_cycle_utc"], "2026-12-31T16:35:00Z")

            # 2) v1.0 nested epistemic_separation & curiosity_open_gaps & updated_utc compatibility
            p.write_text(json.dumps({
                "schema_version": "verdant_mind_v1.0",
                "experiences_collected": 9,
                "lessons_validated": 10,
                "skills_improved": 4,
                "hypotheses_generated": 5,
                "experiments_completed": 9,
                "repeated_mistakes": 9,
                "capability_changes": 12,
                "training_candidates": 1,
                "curiosity_open_gaps": 3,
                "updated_utc": "2026-12-31T00:50:00Z",
                "epistemic_separation": {
                    "model_weight_changes_active": 0,
                    "rolled_back_changes": 0,
                    "auto_weight_promotion_allowed": False,
                },
            }), encoding="utf-8")
            v10 = ws.read_verdant_mind_deck(p)
            self.assertTrue(v10["available"])
            self.assertEqual(v10["rollbacks_count"], 0)
            self.assertEqual(v10["unresolved_questions"], 3)
            self.assertEqual(v10["model_weight_changes_active"], 0)
            self.assertFalse(v10["auto_weight_promotion_allowed"])
            self.assertEqual(v10["last_cycle_utc"], "2026-12-31T00:50:00Z")


if __name__ == "__main__":
    unittest.main()
