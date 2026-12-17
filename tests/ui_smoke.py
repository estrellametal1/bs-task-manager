"""Offline Edge regression check. Run with Python + Playwright, no hardware commands."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def run():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True, args=["--mute-audio", "--disable-gpu"])
        page = browser.new_page(viewport={"width": 960, "height": 720})
        page.set_default_timeout(5000)
        errors, commands = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        base = dict(normal_mode=False, respect_manual_gpu=True, gpu_controller_state="NOT_ENABLED", autopilot={"enabled": False})

        gpu = dict(request_token="fixture", apex_available=True, apex_limits_w=[450, 460, 470, 480],
                   controller={"state": "NOT_ENABLED"}, competing_controllers=[], sample={
                       "available": True, "temperature_c": 40, "utilization_percent": 0,
                       "power": {"current_w": 450, "default_w": 450, "limits_w": [150, 480]},
                       "core_offset": {"current": 0}, "memory_offset": {"current": 0},
                       "vram_total_bytes": 24*2**30, "vram_used_bytes": 2**30,
                       "fans": {"values": [{"policy": 0, "duty": 30}]}})
        def respond(route):
            req = route.request
            if not req.url.startswith("http://localhost/"):
                return route.abort()
            name = req.url.split("localhost/")[1].split("?")[0]
            if name in ("suite.js", "suite.css", "index.html"):
                return route.fulfill(path=str(ROOT / name))
            if name == "api/ancilla/status":
                return route.fulfill(json={"request_token": "fixture", "base_state": base})
            if name == "api/gpu":
                gpu["controller"]["state"] = base["gpu_controller_state"]
                return route.fulfill(json=gpu)
            if name == "api/gpu/command":
                commands.append(req.post_data_json)
                return route.fulfill(json={"state": "QUEUED"})
            if name == "api/ancilla/command":
                data = req.post_data_json
                commands.append(data)
                if data["action"] == "set_normal_mode":
                    base.update(normal_mode=True, stance=None, autopilot={"enabled": False})
                    return route.fulfill(json={"ok": True, "result": {"normal_mode": True}})
                if data["action"] == "set_gpu_lock":
                    base["respect_manual_gpu"] = data["respect_manual_gpu"]
                elif data["action"] == "set_stance":
                    base["stance"] = data["stance"]
                elif data["action"] == "toggle_autopilot":
                    base["autopilot"]["enabled"] = data["enable"]
                return route.fulfill(json={"ok": True, **base})
            if req.method != "GET":
                commands.append({"unexpected": name})
            return route.fulfill(status=503, json={"error": "offline fixture"})

        page.route("**/*", respond)
        page.goto("http://localhost/index.html?nosplash=1&tab=tuning")
        page.locator("#tab-tuning").click()
        workload = page.locator("#tune-profile")
        assert workload.locator("option").all_text_contents() == ["Gaming", "Math & Science", "AI Work"]
        workload.select_option(label="AI Work")
        assert "FP16" in page.locator("#tune-description").inner_text()
        assert page.locator("#gpu-tune").is_disabled()
        workload.select_option(label="Math & Science")
        assert "FP64" in page.locator("#tune-description").inner_text()
        assert not commands
        lock = page.locator("#ancilla-gpu-lock")
        lock.uncheck()
        page.wait_for_function("document.querySelector('#ancilla-ro-gpu').textContent.includes('Unlocked')")
        assert "Controller off" in page.locator("#gpu-link-note").inner_text()
        page.reload()
        page.wait_for_function("document.querySelector('#ancilla-gpu-lock').checked === false")
        page.locator('#ancilla-profiles [data-stance="balanced"]').click()
        page.wait_for_function("document.querySelector('#ancilla-stance-badge').textContent === 'BALANCED'")
        page.locator('#ancilla-autopilot').click()
        page.wait_for_function("document.querySelector('#ancilla-autopilot').getAttribute('aria-pressed') === 'true'")
        assert [x.get("action") for x in commands] == ["set_gpu_lock", "set_stance", "toggle_autopilot"], commands
        assert "respect_manual_gpu" not in commands[1]
        for width, height in [(1920,1080),(1366,768),(960,640),(810,580),(720,600),(390,760)]:
            page.set_viewport_size(dict(width=width,height=height))
            page.wait_for_timeout(250)
            result = page.evaluate("""()=>{
                const root=document.getElementById('tuning-page'),mark=document.getElementById('bs-brand-emblem');
                const frame=mark.getBoundingClientRect(),image=mark.querySelector('canvas,svg').getBoundingClientRect();
                root.scrollTop=root.scrollHeight;
                const last=root.querySelector('.fan-control-panel').getBoundingClientRect();
                return [root.scrollWidth<=root.clientWidth+1, root.scrollTop>0,
                 last.bottom<=root.getBoundingClientRect().bottom+2,
                 [...root.querySelectorAll('.panel')].every(e=>e.scrollHeight<=e.clientHeight+2),
                 image.top>=frame.top && image.bottom<=frame.bottom && image.width<=frame.width,
                 document.documentElement.scrollWidth<=innerWidth]
            }""")
            assert all(result), (width, result)
        page.locator("#tab-performance").click()
        page.evaluate("""()=>drawDiskHistory({disk_io:[{key:'PhysicalDrive0',volumes:['C:']}]},true)""")
        page.locator("#perf-customize").click()
        page.locator('[data-key="disk:PhysicalDrive0"] [data-step="-1"]').click()
        page.locator('[data-key="ram"] input').uncheck()
        page.locator('[data-op="save"]').click()
        page.reload()
        page.evaluate("""()=>drawDiskHistory({disk_io:[{key:'PhysicalDrive0'}]},true)""")
        assert page.locator("#perf-ram-chart").is_hidden()
        assert page.locator(".perf-charts > section").evaluate_all(
            "els=>els.map(e=>e.dataset.chartKey)") == ["cpu","gpu","ram","disk:PhysicalDrive0","network"]
        page.locator("#perf-customize").click()
        page.locator('[data-op="reset"]').click()
        page.locator('[data-op="save"]').click()
        assert page.locator("#perf-ram-chart").is_visible()
        base["gpu_controller_state"] = "READY"
        page.locator("#tab-tuning").click()
        page.locator("#mode-apex").click()
        page.wait_for_function("document.getElementById('gpu-controller-state').textContent.includes('READY')")
        assert workload.input_value() == "AI Work"
        assert "480 W / +45 MHz" in page.locator("#apex-plan").inner_text()
        before = len(commands)
        page.locator("#gpu-risk").check()
        assert page.locator("#gpu-tune").is_disabled()
        page.locator("#apex-risk").check()
        assert page.locator("#gpu-tune").is_enabled()
        page.locator("#mode-gaming").click()
        assert workload.input_value() == "Gaming"
        page.locator("#mode-apex").click()
        assert not page.locator("#apex-risk").is_checked()
        page.locator("#apex-risk").check()
        page.once("dialog", lambda d: d.dismiss())
        page.locator("#gpu-tune").click()
        assert len(commands)==before
        page.once("dialog", lambda d: d.accept())
        page.locator("#gpu-tune").click()
        page.wait_for_timeout(250)
        assert commands[-1] == dict(action="tune",profile="Apex",acknowledge_risk=True,acknowledge_upper_power=True)
        page.once("dialog", lambda d: d.accept())
        page.locator("#mode-normal").click()
        page.wait_for_function("document.getElementById('mode-state').textContent.includes('Normal')")
        assert commands[-1] == {"action": "set_normal_mode"}
        page.locator("#mode-hardware summary").click()
        assert page.evaluate("()=>{const e=document.getElementById('tuning-page');return e.scrollWidth<=e.clientWidth+1}")
        assert not errors, errors
        browser.close()
        print("Offline UI checks passed")


if __name__ == "__main__":
    run()
