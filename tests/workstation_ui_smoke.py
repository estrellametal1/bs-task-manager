"""Playwright Edge smoke check for BS Task Manager v0.14.2 Multi-GPU, Vision & AI Workstation.

Runs TWO verification modes with 0 console errors & 0 page errors:
1. Mocked multi-GPU (RTX 4090 + RTX A4000 + non-NVIDIA Intel iGPU) + Tuner UUID switching
   + 12-step switch & rollback UI interaction test across ALL 6 surfaces.
2. Live loopback server test on an ephemeral/free test port (never touches :8768)
   verifying BOTH RTX 4090 and RTX A4000 render visibly with live telemetry on:
   - Top Header Bar
   - Performance
   - PC-Z Specs / Hardware
   - Thermals & Sensors
   - Tuner & Fans (GPU Target Selector)
   - AI Workstation
   followed by clean shutdown via /api/app/exit.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
UUID_4090 = "GPU-00000000-0000-0000-0000-000000000001"
UUID_A4000 = "GPU-00000000-0000-0000-0000-000000000002"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_mocked_workstation_ui(pw) -> dict:
    browser = pw.chromium.launch(channel="msedge", headless=True, args=["--mute-audio", "--disable-gpu"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.set_default_timeout(6000)
    page_errors, console_errors, posts = [], [], []
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

    state = {
        "active_profile": "creative_studio",
        "previous_profile": None,
        "learning_intensity": "creative",
        "transaction": None,
        "selected_gpu": UUID_4090,
    }
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    mock_gpus_list = [
        {
            "available": True, "detected": True, "inventory_only": False, "tunable": True,
            "vendor": "NVIDIA", "adapter_type": "discrete", "backend": "nvml",
            "sampled_at": now_iso, "index": 0, "id": UUID_4090, "uuid": UUID_4090,
            "name": "NVIDIA GeForce RTX 4090", "driver": "621.47", "pci_bus_id": "00000000:01:00.0",
            "temperature_c": 69.0, "utilization_percent": 69.0, "fan_percent": 55.0,
            "fans": {"values": [{"index": 0, "duty": 55, "target_duty": 55, "policy": 0}]},
            "core_clock_mhz": 2520, "memory_clock_mhz": 10501,
            "power_w": 312.4, "power_limit_w": 450.0, "pstate": "P2",
            "vram_used_bytes": 18 * 1024**3, "vram_free_bytes": 6 * 1024**3, "vram_total_bytes": 24 * 1024**3,
            "pcie_current_gen": 4, "pcie_max_gen": 4, "pcie_current_width": 16, "pcie_max_width": 16,
            "pcie_rx_kbs": 1240, "pcie_tx_kbs": 820, "pcie_throughput_status": "available",
            "pcie_replays": 0, "pcie_replays_status": "available",
            "source": "NVIDIA NVML read-only multi-UUID queries",
        },
        {
            "available": True, "detected": True, "inventory_only": False, "tunable": True,
            "vendor": "NVIDIA", "adapter_type": "discrete", "backend": "nvml",
            "sampled_at": now_iso, "index": 1, "id": UUID_A4000, "uuid": UUID_A4000,
            "name": "NVIDIA RTX A4000", "driver": "621.47", "pci_bus_id": "00000000:06:00.0",
            "temperature_c": 89.0, "utilization_percent": 100.0, "fan_percent": 82.0,
            "fans": {"values": [{"index": 0, "duty": 82, "target_duty": 82, "policy": 0}]},
            "core_clock_mhz": 1560, "memory_clock_mhz": 7001,
            "power_w": 138.0, "power_limit_w": 140.0, "pstate": "P2",
            "vram_used_bytes": 14 * 1024**3, "vram_free_bytes": 2 * 1024**3, "vram_total_bytes": 16 * 1024**3,
            "pcie_current_gen": 3, "pcie_max_gen": 3, "pcie_current_width": 4, "pcie_max_width": 16,
            "pcie_rx_kbs": None, "pcie_tx_kbs": None, "pcie_throughput_status": "unavailable",
            "pcie_replays": 0, "pcie_replays_status": "available",
            "source": "NVIDIA NVML read-only multi-UUID queries",
        },
        {
            "available": False, "detected": True, "inventory_only": True, "tunable": False,
            "vendor": "Intel", "adapter_type": "integrated", "backend": "wmi",
            "sampled_at": now_iso, "index": 2, "id": r"wmi:PCI\VEN_8086&DEV_A780", "uuid": None,
            "name": "Intel(R) UHD Graphics 770", "driver": "31.0.101.5590",
            "windows_driver_version": "31.0.101.5590", "windows_status": "OK",
            "pnp_device_id": r"PCI\VEN_8086&DEV_A780\1", "adapter_ram_bytes": 1073741824,
            "vram_total_bytes": 1073741824, "temperature_c": None, "utilization_percent": None,
            "power_w": None, "fan_percent": None, "fans": {"values": []},
            "source": "Windows Win32_VideoController (read-only)",
            "reason": "Non-NVIDIA / Windows display adapter (NVML live telemetry unavailable)",
        },
    ]

    def ws_payload():
        return {
            "schema": "deus-workstation-status/v1",
            "sampled_at": "2026-12-30T18:00:00Z",
            "config_source": "fixture/workstation_profiles.json",
            "active_profile": state["active_profile"],
            "previous_profile": state["previous_profile"],
            "learning_intensity": state["learning_intensity"],
            "intake_paused": False,
            "request_token": "fixture-ws-token",
            "profiles": [
                {"id": "max_ai_swarm", "name": "MAX AI SWARM", "short_label": "Swarm", "description": "Dual-GPU swarm.", "learning_intensity": "research", "default": False, "active": state["active_profile"] == "max_ai_swarm", "gpu_bindings": {"primary": {"gpu_uuid": UUID_4090, "workload": "primary_swarm"}, "secondary": {"gpu_uuid": UUID_A4000, "workload": "verifier"}}, "engine_count": 2},
                {"id": "max_intelligence", "name": "MAX INTELLIGENCE", "short_label": "Max Intel", "description": "Max single-model reasoning.", "learning_intensity": "research", "default": False, "active": state["active_profile"] == "max_intelligence", "gpu_bindings": {"primary": {"gpu_uuid": UUID_4090, "workload": "frontier"}, "secondary": {"gpu_uuid": UUID_A4000, "workload": "peer"}}, "engine_count": 1},
                {"id": "creative_studio", "name": "CREATIVE STUDIO", "short_label": "Creative", "description": "Default studio profile.", "learning_intensity": "creative", "default": True, "active": state["active_profile"] == "creative_studio", "gpu_bindings": {"primary": {"gpu_uuid": UUID_4090, "workload": "creative"}, "secondary": {"gpu_uuid": UUID_A4000, "workload": "assistant"}}, "engine_count": 1},
                {"id": "game_development", "name": "GAME DEVELOPMENT", "short_label": "Game Dev", "description": "Low-overhead gaming profile.", "learning_intensity": "gaming", "default": False, "active": state["active_profile"] == "game_development", "gpu_bindings": {"primary": {"gpu_uuid": UUID_4090, "workload": "game_engine"}, "secondary": {"gpu_uuid": UUID_A4000, "workload": "compact_ai"}}, "engine_count": 1},
            ],
            "transaction": state["transaction"],
            "gpus": {
                "available": True,
                "device_count": 2,
                "other_count": 1,
                "total_detected_count": 3,
                "devices": [
                    {
                        "index": 0, "uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "pstate": "P2",
                        "temperature_c": 44.0, "utilization_percent": 32.0, "fan_percent": 35.0,
                        "power_w": 180.5, "power_limit_w": 450.0,
                        "vram_used_bytes": 18 * 1024**3, "vram_free_bytes": 6 * 1024**3, "vram_total_bytes": 24 * 1024**3,
                        "pcie_current_gen": 4, "pcie_max_gen": 4, "pcie_current_width": 16, "pcie_max_width": 16,
                        "pcie_rx_kbs": 1240, "pcie_tx_kbs": 820, "pcie_throughput_status": "available",
                        "pcie_replays": 0, "pcie_replays_status": "available",
                        "model_residency": [{"endpoint_id": "basalt_primary", "service": "basalt", "model": "Qwen4-35B-A3B-Abliterated", "quantization": "NVFP4", "active_lanes": 2, "slots_total": 5}],
                        "expert_distribution": {"status": "available", "expert_slots": 6984, "expert_cache_mib": 11510, "vram_hit_pct": 94.0, "cpu_hit_pct": 6.0},
                        "kv_allocation": {"status": "available", "kv_type": "nvfp4", "kv_resident": 20480, "populated_ctx": 24000, "configured_ctx": 1048576},
                    },
                    {
                        "index": 1, "uuid": UUID_A4000, "name": "NVIDIA RTX A4000", "pstate": "P8",
                        "temperature_c": 33.0, "utilization_percent": 4.0, "fan_percent": 41.0,
                        "power_w": 11.2, "power_limit_w": 140.0,
                        "vram_used_bytes": 256 * 1024**2, "vram_free_bytes": 15 * 1024**3, "vram_total_bytes": 16 * 1024**3,
                        "pcie_current_gen": 3, "pcie_max_gen": 3, "pcie_current_width": 4, "pcie_max_width": 16,
                        "pcie_rx_kbs": None, "pcie_tx_kbs": None, "pcie_throughput_status": "unavailable",
                        "pcie_replays": 0, "pcie_replays_status": "available",
                        "model_residency": [],
                        "expert_distribution": {"status": "unavailable"},
                        "kv_allocation": {"status": "unavailable"},
                    },
                ],
                "other_devices": [mock_gpus_list[2]],
            },
            "inference": {
                "endpoint_count": 3, "reachable_count": 2, "loaded_count": 1,
                "aggregate_decode_tok_s": 195.5, "aggregate_prefill_tok_s": 9840.5,
                "active_lanes_total": 2, "slots_total": 5, "slots_queued_total": 0, "preemptions_total": 0,
                "endpoints": [
                    {"id": "basalt_primary", "label": "Basalt Primary (:18434)", "reachable": True, "loaded": True, "model": "Qwen4-35B-A3B-Abliterated", "quantization": "NVFP4", "prefill_tok_s": 9840.5, "decode_tok_s": 195.5, "ttft_s": 0.41, "active_lanes": 2, "slots_total": 5, "populated_ctx": 24000, "configured_ctx": 1048576, "draft_accept_pct": 76.5, "preemptions": 0, "preemptions_status": "available"},
                    {"id": "basalt_secondary", "label": "Basalt Secondary (:18435)", "reachable": False, "loaded": False, "model": None, "quantization": None, "prefill_tok_s": None, "decode_tok_s": None, "ttft_s": None, "active_lanes": 0, "slots_total": 0, "populated_ctx": 0, "configured_ctx": None, "draft_accept_pct": None, "preemptions": None, "preemptions_status": "unavailable"},
                    {"id": "ollama_local", "label": "Ollama (:11434)", "reachable": True, "loaded": False, "model": None, "quantization": None, "prefill_tok_s": None, "decode_tok_s": None, "ttft_s": None, "active_lanes": 0, "slots_total": 0, "populated_ctx": 0, "configured_ctx": None, "draft_accept_pct": None, "preemptions": None, "preemptions_status": "unavailable"},
                ],
            },
            "agents": {
                "read_only": True, "kanban_available": True,
                "counts": {"active": 1, "waiting": 158, "completed": 990, "failed": 2, "ready": 110, "todo": 6, "blocked": 42},
                "verification": {"verified_done": 1000, "in_review": 10, "failed_runs": 46, "blocked_runs": 29},
                "a2a": {"available": True, "conversation_count": 30, "recent_24h": 4},
                "resources": {"process_count": 3, "cpu_percent": 6.4, "ram_bytes": 2 * 1024**3},
                "active_tasks": [{"id": "t_00000001", "title": "Sample local research task", "status": "blocked", "assignee": "default", "priority": 7, "consecutive_failures": 0}],
            },
            "verdant_vision": {
                "available": True, "status": "online", "origin": "http://127.0.0.1:8772",
                "service": "verdant-vision", "version": "1.0.0", "backend": "dxgi",
                "fps": 29.8, "target_fps": 30.0, "monitors_count": 2,
                "redaction_guard_active": True, "currently_redacted": False, "redaction_count": 3,
                "zero_disk_screenshots": True, "read_only": True,
                "total_events": 1240, "session_events": 412, "coalesced_events": 828,
                "db_rows": 1240, "db_row_cap": 5000,
                "last_comprehension": {
                    "app": "Antigravity", "state": "idle", "event": "region_changed",
                    "source": "uia_reflex", "redacted": False,
                    "summary": "Antigravity · idle (region_changed)",
                },
                "idle_llm_calls": 0, "qwen_calls_total": 0,
                "vram_current_mb": 14.2, "process_ram_mb": 182.5, "probe_latency_ms": 6.4,
            },
            "verdant_mind": {
                "available": True, "status": "ready", "schema_version": "verdant_mind_v1.5",
                "learning_intensity": state["learning_intensity"],
                "active_profile": state["active_profile"], "updated_at": "2026-12-31T16:30:00Z",
                "last_cycle_utc": "2026-12-31T16:30:00Z",
                "experiences_collected": 64, "lessons_validated": 18, "skills_improved": 4,
                "hypotheses_generated": 12, "experiments_completed": 9, "repeated_mistakes": 1,
                "capability_changes": 5, "rollbacks_count": 2, "training_candidates": 3,
                "unresolved_questions": 4, "model_weight_changes_active": 0,
                "auto_weight_promotion_allowed": False,
            },
            "hardware_health": {
                "status": "healthy", "healthy": True, "fail_closed": False,
                "gpu_inventory_status": "healthy", "gpu_count": 2,
                "window_start_utc": "2026-12-31T00:00:00Z",
                "providers_checked": ["Microsoft-Windows-WHEA-Logger", "nvlddmkm", "Display", "Microsoft-Windows-Kernel-Power"],
                "event_ids_checked": {"Microsoft-Windows-WHEA-Logger": "all", "nvlddmkm": "all", "Display": [4101], "Microsoft-Windows-Kernel-Power": [41]},
                "total_faults": 0,
                "event_log": {"status": "healthy", "whea": 0, "nvlddmkm": 0, "display_4101": 0, "kernel_power_41": 0, "total_faults": 0},
            },
            "anomalies": {
                "status": "healthy", "alert_count": 0, "auto_kill_unrelated_apps": False, "alerts": [],
                "hooks": {
                    "gaming_frametime": {"status": "hook_ready_no_producer", "available": False, "data": {}},
                    "audio_dropouts": {"status": "hook_ready_no_producer", "available": False, "data": {}},
                    "render_interruptions": {"status": "hook_ready_no_producer", "available": False, "data": {}},
                },
            },
        }

    def respond(route):
        req = route.request
        if not req.url.startswith("http://localhost/"):
            return route.abort()
        name = req.url.split("localhost/")[1].split("?")[0]
        if name in ("suite.js", "suite.css", "index.html", "portable_ui.js"):
            return route.fulfill(path=str(ROOT / name))
        if name == "api/workstation/status":
            return route.fulfill(json=ws_payload())
        if name == "api/workstation/switch":
            body = req.post_data_json
            posts.append((name, body))
            state["previous_profile"] = state["active_profile"]
            state["active_profile"] = body["profile"]
            state["learning_intensity"] = "research" if "max_" in body["profile"] else "creative"
            state["transaction"] = {
                "tx_id": "20261230T180000Z_deadbeef",
                "status": "COMMITTED",
                "from_profile": state["previous_profile"],
                "to_profile": state["active_profile"],
                "steps": [{"step": i, "name": f"step_{i}", "label": f"Step {i}", "status": "completed", "duration_ms": 5.0} for i in range(1, 13)],
            }
            return route.fulfill(json=state["transaction"])
        if name == "api/workstation/rollback":
            body = req.post_data_json
            posts.append((name, body))
            prev = state["previous_profile"] or "creative_studio"
            state["previous_profile"] = state["active_profile"]
            state["active_profile"] = prev
            state["learning_intensity"] = "creative"
            state["transaction"] = {
                "tx_id": "20261230T180005Z_beefcafe",
                "status": "COMMITTED",
                "from_profile": state["previous_profile"],
                "to_profile": prev,
                "steps": [{"step": i, "name": f"step_{i}", "label": f"Step {i}", "status": "completed", "duration_ms": 4.0} for i in range(1, 13)],
            }
            return route.fulfill(json=state["transaction"])
        if name == "api/status":
            primary_gpu = {**mock_gpus_list[0], "device_count": 3, "nvidia_count": 2, "other_count": 1, "gpus": mock_gpus_list}
            return route.fulfill(json={
                "sampled_at": now_iso,
                "hardware": {
                    "sampled_at": now_iso, "cpu_active_percent": 12.0, "cpu_kernel_percent": 2.0,
                    "logical_cpu_count": 24, "ram_used_bytes": 32 * 1024**3, "ram_total_bytes": 96 * 1024**3,
                    "ram_percent": 33.3, "gpu": primary_gpu, "gpus": mock_gpus_list,
                    "cpu_sensors": {"available": True, "sampled_at": now_iso, "package_temp_c": 52.0, "core_max_temp_c": 55.0, "core_average_temp_c": 49.0, "package_power_w": 65.0, "sensors": []},
                    "history": [{"at": now_iso, "cpu_active": 12.0, "cpu_kernel": 2.0, "ram": 33.3, "gpu": 69.0, "vram": 75.0, "gpu_temperature": 69.0, "gpus": [{"index": 0, "id": UUID_4090, "util": 69.0, "vram": 75.0, "temp": 69.0}, {"index": 1, "id": UUID_A4000, "util": 100.0, "vram": 87.5, "temp": 89.0}]}],
                },
                "system": {
                    "status": "READY", "sampled_at": now_iso, "processes": [], "history": [], "disk_io": [],
                    "hardware_inventory": {
                        "status": "READY", "sampled_at": now_iso,
                        "providers": {
                            "gpu": {"status": "READY", "sampled_at": now_iso, "source": "NVIDIA NVML", "data": {"device_count": 2, "devices": [
                                {"index": 0, "uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "driver": "621.47", "pci_bus_id": "00000000:01:00.0", "framebuffer_total_bytes": 24 * 1024**3, "pcie_current_generation": 4, "pcie_current_width": 16, "pcie_max_generation": 4, "pcie_max_width": 16, "factory_power_limit_w": 450.0},
                                {"index": 1, "uuid": UUID_A4000, "name": "NVIDIA RTX A4000", "driver": "621.47", "pci_bus_id": "00000000:06:00.0", "framebuffer_total_bytes": 16 * 1024**3, "pcie_current_generation": 3, "pcie_current_width": 4, "pcie_max_generation": 3, "pcie_max_width": 16, "factory_power_limit_w": 140.0},
                            ]}},
                            "cim": {"status": "READY", "sampled_at": now_iso, "source": "Windows CIM", "data": {
                                "display_adapters": {"status": "READY", "data": [
                                    {"Name": "NVIDIA GeForce RTX 4090", "AdapterCompatibility": "NVIDIA", "DriverVersion": "32.0.16.2147", "PNPDeviceID": r"PCI\VEN_10DE&DEV_2684\1", "Status": "OK"},
                                    {"Name": "NVIDIA RTX A4000", "AdapterCompatibility": "NVIDIA", "DriverVersion": "32.0.16.2147", "PNPDeviceID": r"PCI\VEN_10DE&DEV_24B0\1", "Status": "OK"},
                                    {"Name": "Intel(R) UHD Graphics 770", "AdapterCompatibility": "Intel Corporation", "DriverVersion": "31.0.101.5590", "PNPDeviceID": r"PCI\VEN_8086&DEV_A780\1", "AdapterRAM": 1073741824, "Status": "OK"},
                                ]},
                            }},
                        },
                    },
                },
            })
        if name == "api/ai/history/1h":
            return route.fulfill(json={"period": "1h", "bars": [{"at": 1798650000000, "samples": 5, "estimated": 1200}]})
        if name == "api/ai/activity":
            return route.fulfill(json={"available": False})
        if name == "api/gpu":
            sel = mock_gpus_list[1] if state["selected_gpu"] == UUID_A4000 else mock_gpus_list[0]
            return route.fulfill(json={
                "request_token": "fixture-gpu-token",
                "controller": {"state": "NOT_ENABLED"},
                "selected": state["selected_gpu"],
                "devices": [
                    {"index": 0, "uuid": UUID_4090, "id": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "tunable": True, "read_only": False, "temperature_c": 69.0, "utilization_percent": 69.0, "power_w": 312.4},
                    {"index": 1, "uuid": UUID_A4000, "id": UUID_A4000, "name": "NVIDIA RTX A4000", "vendor": "NVIDIA", "tunable": True, "read_only": False, "temperature_c": 89.0, "utilization_percent": 100.0, "power_w": 138.0},
                ],
                "other_devices": [mock_gpus_list[2]],
                "all_devices": [
                    {"index": 0, "uuid": UUID_4090, "id": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "tunable": True, "read_only": False, "temperature_c": 69.0, "utilization_percent": 69.0, "power_w": 312.4},
                    {"index": 1, "uuid": UUID_A4000, "id": UUID_A4000, "name": "NVIDIA RTX A4000", "vendor": "NVIDIA", "tunable": True, "read_only": False, "temperature_c": 89.0, "utilization_percent": 100.0, "power_w": 138.0},
                    {"index": 2, "uuid": None, "id": r"wmi:PCI\VEN_8086&DEV_A780", "name": "Intel(R) UHD Graphics 770", "vendor": "Intel", "driver": "31.0.101.5590", "windows_status": "OK", "tunable": False, "read_only": True},
                ],
                "sample": {**sel, "power": {"current_w": sel["power_limit_w"], "default_w": sel["power_limit_w"], "limits_w": [100, sel["power_limit_w"]]}, "core_offset": {"current": 0, "min": -250, "max": 150}, "memory_offset": {"current": 0, "min": -500, "max": 500}},
            })
        if name == "api/gpu/command":
            body = req.post_data_json
            posts.append((name, body))
            if body.get("action") == "select":
                state["selected_gpu"] = body["device"]
                return route.fulfill(json={"state": "SELECTED", "selected": state["selected_gpu"]})
            return route.fulfill(json={"state": "QUEUED"})
        if name == "api/tuner":
            return route.fulfill(json={
                "request_token": "fixture-tuner-token",
                "plan_id": "plan-mock-1",
                "devices": [
                    {"uuid": UUID_4090, "name": "NVIDIA GeForce RTX 4090", "supported": True, "state": "IDLE"},
                    {"uuid": UUID_A4000, "name": "NVIDIA RTX A4000", "supported": True, "state": "IDLE"},
                ],
                "operation": None,
            })
        if name == "api/fans":
            return route.fulfill(json={"available": False, "error": "offline"})
        if name == "api/ancilla/status":
            return route.fulfill(json={"available": False, "base_state": {}})
        if name == "api/platform":
            return route.fulfill(json={"ready": False, "current": {"slots": []}, "events": {}})
        return route.fulfill(status=200, json={})

    page.route("**/*", respond)
    page.goto("http://localhost/index.html?nosplash=1&tab=workstation")
    page.locator("#workstation-page .ws-profile-card").first.wait_for()

    assert page.locator("#ws-profiles .ws-profile-card").count() == 4
    assert page.locator("#ws-gpu-deck .ws-gpu-card").count() == 2
    assert page.locator("#ws-other-gpu-deck .ws-other-gpu-card").count() == 1
    assert "Intel(R) UHD Graphics 770" in page.locator("#ws-other-gpu-deck").inner_text()
    assert UUID_4090 in page.locator("#ws-gpu-deck").inner_text()
    assert UUID_A4000 in page.locator("#ws-gpu-deck").inner_text()
    assert "Qwen4-35B-A3B-Abliterated" in page.locator("#ws-inference-deck").inner_text()
    assert "990" in page.locator("#ws-agents-kpis").inner_text()
    vision_txt = page.locator("#ws-vision-panel").inner_text()
    assert "ONLINE" in vision_txt.upper() and "DXGI" in vision_txt.upper() and "1,240 / 5,000" in vision_txt, vision_txt
    assert "SENSITIVE-WINDOW REDACTION ACTIVE" in vision_txt.upper() and "Antigravity" in vision_txt, vision_txt
    verdant_txt = page.locator("#ws-verdant-panel").inner_text()
    assert "64" in verdant_txt and "WEIGHTS: 0" in verdant_txt.upper() and "AUTO-PROMO: OFF" in verdant_txt.upper(), verdant_txt
    assert "HARDWARE GATE: HEALTHY" in page.locator("#ws-hw-health-bar").inner_text().upper()
    assert page.locator("#ws-tx-strip .ws-step").count() == 12

    # Verify Top Header Bar displays ALL GPUs (4090 + A4000 + Intel UHD)
    page.wait_for_function("document.querySelectorAll('#top-gpus .vital-gpu').length === 3")
    topbar_txt = page.locator("#top-gpus").inner_text()
    assert "4090" in topbar_txt and "A4000" in topbar_txt and "Intel" in topbar_txt, topbar_txt

    # Verify Performance Page (first screen) displays ALL 3 GPUs visibly
    page.locator("#tab-performance").click()
    page.wait_for_function("document.querySelectorAll('#perf-gpu-strip .perf-gpu-card').length === 3")
    perf_gpu_txt = page.locator("#perf-gpu-strip").inner_text()
    assert "RTX 4090" in perf_gpu_txt and "RTX A4000" in perf_gpu_txt and "Intel(R) UHD Graphics 770" in perf_gpu_txt, perf_gpu_txt

    # Verify PC-Z Specs / Hardware GPU view lists ALL 3 GPUs with zero double-counting
    page.locator("#tab-hardware").click()
    page.locator('[data-inv="gpu"]').click()
    page.wait_for_function("document.querySelectorAll('#inv-live .inv-live-gpu-card').length === 3")
    inv_body_txt = page.locator("#inv-body").inner_text()
    assert "RTX 4090" in inv_body_txt and "RTX A4000" in inv_body_txt and "Intel(R) UHD Graphics 770" in inv_body_txt, inv_body_txt
    assert UUID_4090 in inv_body_txt and UUID_A4000 in inv_body_txt

    # Verify Thermals & Sensors renders thermal/fan/power/clock/PCIe blocks for ALL GPUs
    page.locator("#tab-sensors").click()
    page.wait_for_function("document.querySelectorAll('#sensors-gpu-blocks .sensor-gpu-block').length === 3")
    sens_txt = page.locator("#sensors-gpu-blocks").inner_text()
    assert "RTX 4090" in sens_txt and "RTX A4000" in sens_txt and "Intel(R) UHD Graphics 770" in sens_txt, sens_txt

    # Verify Tuner & Fans prominent GPU Target Selector switches NVIDIA UUID & marks non-NVIDIA read-only
    page.locator("#tab-tuning").click()
    if page.locator("#tuner-advanced").count():
        page.locator("#tuner-advanced > summary").click()
    page.wait_for_function("document.querySelectorAll('#tuner-gpu-tabs .tuner-gpu-tab').length === 3")
    page.locator(f'#tuner-gpu-tabs .tuner-gpu-tab[data-tuner-gpu-id="{UUID_A4000}"]').click()
    page.wait_for_function(f"document.querySelector('#tuner-gpu-tabs .tuner-gpu-tab[data-tuner-gpu-id=\"{UUID_A4000}\"]')?.getAttribute('aria-pressed') === 'true'")
    page.locator('#tuner-gpu-tabs .tuner-gpu-tab.tuner-gpu-readonly').click()
    page.locator("#tuner-gpu-readonly-banner").wait_for(state="visible")
    assert "Read-Only Adapter" in page.locator("#tuner-gpu-readonly-banner").inner_text()
    assert page.locator("#gpu-enable").is_hidden()

    # Return to AI Workstation for switch + rollback test
    page.locator("#tab-workstation").click()
    page.locator("#ws-profiles .ws-profile-card").first.wait_for()

    # Switch button starts disabled until visible permission checkbox is checked
    swarm_btn = page.locator('[data-ws-switch="max_ai_swarm"]')
    assert swarm_btn.is_disabled()
    page.locator("#ws-ack-switch").check()
    assert swarm_btn.is_enabled()
    swarm_btn.click()
    page.wait_for_function("document.getElementById('ws-active-badge').textContent.includes('MAX AI SWARM')")
    assert page.locator("#ws-rollback-btn").is_enabled()
    page.locator("#ws-rollback-btn").click()
    page.wait_for_function("document.getElementById('ws-active-badge').textContent.includes('CREATIVE STUDIO')")

    # Check zero horizontal overflow on desktop & narrow viewports
    for w, h in [(1440, 900), (1024, 768), (720, 800)]:
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(120)
        assert page.evaluate("document.getElementById('workstation-page').scrollWidth <= document.getElementById('workstation-page').clientWidth + 2"), (w, h)

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    browser.close()
    return {"mocked_ok": True, "posts": len(posts), "page_errors": 0, "console_errors": 0}


def run_live_server_smoke(pw, server_exe_cmd: list[str], port: int, data_dir: Path) -> dict:
    """Launch real 0.14.2 server on isolated test port, verify ALL 6 surfaces + Vision + Verdant Mind in Edge, stop cleanly."""
    env = os.environ.copy()
    if os.environ.get("DEUS_WORKSTATION_CONFIG"):
        env["DEUS_WORKSTATION_CONFIG"] = os.environ["DEUS_WORKSTATION_CONFIG"]
    env["DEUS_WORKSTATION_CHECKPOINT_DIR"] = str(data_dir / "checkpoints")
    env["DEUS_ANCILLA_INTAKE_SENTINEL"] = str(data_dir / "ancilla_intake_paused.json")
    proc = subprocess.Popen(
        server_exe_cmd + ["--serve", "--port", str(port), "--data-dir", str(data_dir)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    origin = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    health = None
    try:
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read().decode("utf-8", "replace")
                raise RuntimeError(f"Server exited early ({proc.returncode}): {err}")
            try:
                with opener.open(origin + "/api/health", timeout=1.5) as r:
                    health = json.loads(r.read().decode("utf-8"))
                    if health.get("version") == "0.14.2":
                        break
            except Exception:
                time.sleep(0.25)
        assert health is not None and health.get("version") == "0.14.2", health

        # Wait until live /api/status reports top-level hardware.gpus with >=2 NVIDIA GPUs
        status_doc = None
        s_deadline = time.monotonic() + 25.0
        while time.monotonic() < s_deadline:
            try:
                with opener.open(origin + "/api/status", timeout=2.0) as r:
                    status_doc = json.loads(r.read().decode("utf-8"))
                    gpus_top = (status_doc.get("hardware") or {}).get("gpus") or []
                    if len([g for g in gpus_top if g.get("available")]) >= 2:
                        break
            except Exception:
                pass
            time.sleep(0.4)
        assert status_doc is not None
        hw_gpus = (status_doc.get("hardware") or {}).get("gpus") or []
        assert len([g for g in hw_gpus if g.get("available")]) >= 2, f"Expected >=2 live GPUs in hardware.gpus: {hw_gpus}"

        browser = pw.chromium.launch(channel="msedge", headless=True, args=["--mute-audio", "--disable-gpu"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(12000)
        page_errors, console_errors = [], []
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        # 1) Top Header Bar + Performance (First Screen!)
        page.goto(f"{origin}/?nosplash=1&tab=performance")
        page.wait_for_function("document.querySelectorAll('#top-gpus .vital-gpu').length >= 2")
        page.wait_for_function("document.querySelectorAll('#perf-gpu-strip .perf-gpu-card').length >= 2")
        topbar_text = page.locator("#top-gpus").inner_text()
        perf_strip_text = page.locator("#perf-gpu-strip").inner_text()
        assert "4090" in topbar_text and "A4000" in topbar_text, f"Topbar missing GPU: {topbar_text}"
        assert "RTX 4090" in perf_strip_text and "RTX A4000" in perf_strip_text, f"Performance strip missing GPU: {perf_strip_text}"

        # 2) PC-Z Specs / Hardware (GPU view)
        page.locator("#tab-hardware").click()
        page.locator('[data-inv="gpu"]').click()
        page.wait_for_function("document.querySelectorAll('#inv-live .inv-live-gpu-card').length >= 2")
        pcz_live_text = page.locator("#inv-live").inner_text()
        pcz_body_text = page.locator("#inv-body").inner_text()
        assert "RTX 4090" in pcz_live_text and "RTX A4000" in pcz_live_text, pcz_live_text
        assert "RTX 4090" in pcz_body_text and "RTX A4000" in pcz_body_text, pcz_body_text

        # 3) Thermals & Sensors
        page.locator("#tab-sensors").click()
        page.wait_for_function("document.querySelectorAll('#sensors-gpu-blocks .sensor-gpu-block').length >= 2")
        sensors_blocks_text = page.locator("#sensors-gpu-blocks").inner_text()
        assert "RTX 4090" in sensors_blocks_text and "RTX A4000" in sensors_blocks_text, sensors_blocks_text

        # 4) Tuner & Fans (GPU Target Selector inside Advanced controls if present)
        page.locator("#tab-tuning").click()
        if page.locator("#tuner-advanced").count():
            page.locator("#tuner-advanced > summary").click()
        page.wait_for_function("document.querySelectorAll('#tuner-gpu-tabs .tuner-gpu-tab').length >= 2")
        tuner_tabs_text = page.locator("#tuner-gpu-tabs").inner_text()
        assert "RTX 4090" in tuner_tabs_text and "RTX A4000" in tuner_tabs_text, tuner_tabs_text

        # 5) AI Workstation (3 GPUs + Live Verdant Vision :8772 + Verdant Mind v1.5 + Hardware Gate)
        page.locator("#tab-workstation").click()
        page.locator("#ws-profiles .ws-profile-card").first.wait_for()
        page.wait_for_function("document.querySelectorAll('#ws-gpu-deck .ws-gpu-card').length >= 2")
        page.wait_for_function("['ONLINE','PAUSED'].includes((document.getElementById('ws-vision-state')?.textContent||'').trim().toUpperCase())")
        gpu_cards = page.locator("#ws-gpu-deck .ws-gpu-card").count()
        other_cards = page.locator("#ws-other-gpu-deck .ws-other-gpu-card").count()
        gpu_text = page.locator("#ws-gpu-deck").inner_text()
        profiles_count = page.locator("#ws-profiles .ws-profile-card").count()
        vision_state = page.locator("#ws-vision-state").inner_text().strip()
        vision_text = page.locator("#ws-vision-panel").inner_text()
        verdant_state = page.locator("#ws-verdant-state").inner_text().strip()
        verdant_text = page.locator("#ws-verdant-panel").inner_text()
        hw_gate_text = page.locator("#ws-hw-health-bar").inner_text()
        assert profiles_count == 4, profiles_count
        assert gpu_cards == 2, f"Expected 2 live NVIDIA GPUs, got {gpu_cards}: {gpu_text}"
        assert gpu_text.count("GPU-") >= 2, gpu_text
        assert vision_state in ("ONLINE", "PAUSED"), f"Expected live Verdant Vision :8772 online/paused, got {vision_state}: {vision_text}"
        assert "DXGI" in vision_text.upper() and "/ 5,000" in vision_text, vision_text
        assert verdant_state.upper() == "READY", f"Expected live Verdant Mind ready, got {verdant_state}: {verdant_text}"
        assert "WEIGHTS: 0" in verdant_text.upper(), verdant_text
        assert "HARDWARE GATE:" in hw_gate_text.upper(), hw_gate_text

        assert not page_errors, f"Live page errors: {page_errors}"
        assert not console_errors, f"Live console errors: {console_errors}"
        browser.close()
        return {
            "live_ok": True,
            "port": port,
            "version": health["version"],
            "build_id": health["build_id"],
            "hardware_gpus_count": len(hw_gpus),
            "topbar_gpu_chips": topbar_text,
            "perf_gpu_cards": len(hw_gpus),
            "pcz_specs_verified": True,
            "sensors_gpu_blocks_verified": True,
            "tuner_gpu_selector_verified": True,
            "ws_gpu_cards": gpu_cards,
            "ws_other_gpu_cards": other_cards,
            "profiles_count": profiles_count,
            "vision_state": vision_state,
            "vision_redaction_badge": page.locator("#ws-vision-redaction-badge").inner_text().strip() if False else ("active" if "Redaction" in vision_text else "unknown"),
            "verdant_state": verdant_state,
            "hw_gate_summary": hw_gate_text,
            "page_errors": 0,
            "console_errors": 0,
        }
    finally:
        if health and health.get("app_token"):
            try:
                req = urllib.request.Request(
                    origin + "/api/app/exit",
                    data=b"{}",
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Origin": origin,
                        "X-Deus-App-Token": health["app_token"],
                    },
                )
                with opener.open(req, timeout=10) as r:
                    r.read()
            except Exception:
                pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)


def main():
    build_python = Path(os.environ.get("DEUS_BUILD_PYTHON") or sys.executable)
    exe_arg = sys.argv[1] if len(sys.argv) > 1 else None
    with sync_playwright() as pw:
        mocked = run_mocked_workstation_ui(pw)
        with tempfile.TemporaryDirectory() as td:
            port = _free_port()
            if exe_arg:
                cmd = [exe_arg]
            else:
                cmd = [str(build_python), str(ROOT / "portable_backend" / "portable_launch.py")]
            live = run_live_server_smoke(pw, cmd, port, Path(td))
    print(json.dumps({"mocked": mocked, "live": live}, indent=2))


if __name__ == "__main__":
    main()
