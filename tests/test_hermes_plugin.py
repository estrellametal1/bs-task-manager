"""Unit tests for the BS Task Manager Hermes plugin (hermes-plugin/__init__.py)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
import urllib.request

_PLUGIN_PATH = Path(__file__).resolve().parents[1] / "hermes-plugin" / "__init__.py"
_SPEC = importlib.util.spec_from_file_location("bs_task_manager_hermes_plugin", _PLUGIN_PATH)
assert _SPEC is not None and _SPEC.loader is not None
plugin = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(plugin)

_DOCUMENTED_ANCILLA_FIELDS = {
    "reachable",
    "available",
    "engine_name",
    "engine_loaded",
    "vram_mib",
    "mode",
    "stance",
    "normal_mode",
    "restore_pending",
    "bench_paused",
    "gpu_controller_state",
    "frozen_count",
    "windows_checked",
    "reason",
}


class FakeContext:
    def __init__(self, base_url: str):
        self._base_url = base_url
        self.tools: dict[str, dict] = {}

    def get_config(self, key: str, default=None):
        if key == "base_url":
            return self._base_url
        return default

    def register_tool(self, *, name, toolset, schema, handler, description):
        self.tools[name] = {
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
            "description": description,
        }


class HermesPluginTests(unittest.TestCase):
    def _serve(self, routes: dict[str, tuple[int, dict, dict | None]]):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                entry = routes.get(self.path)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                status, body, extra_headers = entry
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_ancilla_returns_only_documented_status_fields_and_omits_request_token(self):
        secret_token = "csrf-ancilla-secret-token-9f8e7d6c"
        base = self._serve({
            "/api/ancilla/status": (
                200,
                {
                    "available": True,
                    "engine_name": "Deus Ancilla WH4+Engram Neural Router v1.0",
                    "engine_loaded": True,
                    "vram_mib": 0,
                    "frozen_count": 2,
                    "windows_checked": 41,
                    "request_token": secret_token,
                    "recent_events": [{"event": "raw-internal-event"}],
                    "anomalies": [{"kind": "raw-anomaly"}],
                    "voice": {"state": "idle"},
                    "undocumented_extra": "must-not-appear",
                    "base_state": {
                        "stance": "BALANCED",
                        "normal_mode": True,
                        "restore_pending": False,
                        "bench_paused": False,
                        "gpu_controller_state": "ACTIVE",
                        "readback": {"raw": "omitted"},
                        "request_token": secret_token,
                    },
                },
                None,
            ),
        })
        ctx = FakeContext(base)
        plugin.register(ctx)
        raw = ctx.tools["bs_task_manager_ancilla"]["handler"]({})
        parsed = json.loads(raw)

        self.assertEqual(_DOCUMENTED_ANCILLA_FIELDS, set(parsed.keys()))
        self.assertNotIn("request_token", parsed)
        self.assertNotIn("payload", parsed)
        self.assertNotIn(secret_token, raw)
        self.assertNotIn("undocumented_extra", raw)
        self.assertNotIn("raw-internal-event", raw)
        self.assertTrue(parsed["reachable"])
        self.assertTrue(parsed["available"])
        self.assertEqual("Deus Ancilla WH4+Engram Neural Router v1.0", parsed["engine_name"])
        self.assertTrue(parsed["engine_loaded"])
        self.assertEqual(0, parsed["vram_mib"])
        self.assertEqual("BALANCED", parsed["mode"])
        self.assertEqual("BALANCED", parsed["stance"])
        self.assertTrue(parsed["normal_mode"])
        self.assertFalse(parsed["restore_pending"])
        self.assertFalse(parsed["bench_paused"])
        self.assertEqual("ACTIVE", parsed["gpu_controller_state"])
        self.assertEqual(2, parsed["frozen_count"])
        self.assertEqual(41, parsed["windows_checked"])
        self.assertIsNone(parsed["reason"])

    def test_ancilla_unavailable_states_omit_request_token(self):
        secret_token = "csrf-must-never-leak-on-503"
        base = self._serve({
            "/api/ancilla/status": (
                503,
                {"error": "Ancilla service is not configured", "request_token": secret_token},
                None,
            ),
        })
        ctx = FakeContext(base)
        raw = plugin._ancilla(ctx)
        parsed = json.loads(raw)
        self.assertFalse(parsed["reachable"])
        self.assertFalse(parsed["available"])
        self.assertEqual(503, parsed["http_status"])
        self.assertEqual("Ancilla service is not configured", parsed["reason"])
        self.assertNotIn("request_token", parsed)
        self.assertNotIn(secret_token, raw)

    def test_ancilla_engine_not_bundled_on_200_omits_request_token(self):
        secret_token = "csrf-must-never-leak-on-degraded"
        base = self._serve({
            "/api/ancilla/status": (
                200,
                {
                    "available": False,
                    "engine_name": "Deus Ancilla WH4+Engram Neural Router v1.0",
                    "engine_loaded": False,
                    "vram_mib": 0,
                    "frozen_count": 0,
                    "windows_checked": 0,
                    "request_token": secret_token,
                    "base_state": {"stance": "IDLE", "normal_mode": True},
                },
                None,
            ),
        })
        raw = plugin._ancilla(FakeContext(base))
        parsed = json.loads(raw)
        self.assertEqual(_DOCUMENTED_ANCILLA_FIELDS, set(parsed.keys()))
        self.assertTrue(parsed["reachable"])
        self.assertFalse(parsed["available"])
        self.assertTrue(parsed["reason"])
        self.assertNotIn("request_token", parsed)
        self.assertNotIn(secret_token, raw)

    def test_register_binds_context_for_all_handlers(self):
        base = self._serve({
            "/api/health": (200, {"application_id": "bs-tm", "version": "0.13.7", "build_id": "DEUS_TM_0137_20261228", "pid": 42}, None),
            "/api/status": (200, {"sampled_at": "2026-12-28T00:00:00Z", "hardware": {"cpu_active_percent": 12.5}}, None),
            "/api/ai/activity": (200, {"available": True, "active_slots": 1, "aggregate_decode_tok_s": 88.2}, None),
        })
        ctx = FakeContext(base)
        plugin.register(ctx)
        status = json.loads(ctx.tools["bs_task_manager_status"]["handler"]({}))
        self.assertTrue(status["reachable"])
        self.assertEqual(base, status["base_url"])
        self.assertEqual("0.13.7", status["version"])
        self.assertEqual("DEUS_TM_0137_20261228", status["build_id"])
        metrics = json.loads(ctx.tools["bs_task_manager_metrics"]["handler"]({}))
        self.assertTrue(metrics["reachable"])
        self.assertEqual(12.5, metrics["cpu_active_percent"])
        self.assertEqual(88.2, metrics["ai_decode_tok_s"])

    def test_loopback_enforcement_and_redirect_refusal(self):
        self.assertEqual("http://127.0.0.1:8768", plugin._loopback_base("http://127.0.0.1:8768/"))
        self.assertEqual("http://localhost:8768", plugin._loopback_base("http://localhost:8768"))
        self.assertEqual("http://[::1]:8768", plugin._loopback_base("http://[::1]:8768/"))
        for bad in (
            "http://example.com:8768",
            "http://192.168.1.50:8768",
            "http://evil.com@127.0.0.1:8768",
            "http://user:pass@localhost:8768",
            "http://@127.0.0.1:8768",
            "http://127.0.0.1:8768/subpath",
            "http://127.0.0.1:8768?x=1",
            "http://127.0.0.1:8768#frag",
            "http://127.0.0.1:8768?",
            "http://127.0.0.1:8768#",
            "http://127.0.0.1:8768;param=1",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    plugin._loopback_base(bad)
        for status in (301, 302, 303, 307, 308):
            base = self._serve({
                "/api/health": (status, {}, {"Location": "http://example.com/escape"}),
            })
            code, _body = plugin._get(base, "/api/health")
            self.assertEqual(status, code)
        # ProxyHandler({}) removes system proxy routing from _OPENER.
        proxy_handlers = [h for h in plugin._OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual([], proxy_handlers)
        live = self._serve({"/api/health": (200, {"application_id": "bs-tm"}, None)})
        with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:1", "http_proxy": "http://127.0.0.1:1"}):
            code, data = plugin._get(live, "/api/health")
        self.assertEqual(200, code)
        self.assertEqual("bs-tm", data["application_id"])


if __name__ == "__main__":
    unittest.main()
