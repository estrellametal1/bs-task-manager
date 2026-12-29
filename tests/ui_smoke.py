"""Offline Edge regression check. Run with Python + Playwright, no hardware commands."""
import json
import os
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
        base = dict(normal_mode=False, respect_manual_gpu=True, gpu_controller_state="NOT_ENABLED", autopilot={"enabled": False},
                    ram_audit={"used_gib": 24.0, "total_gib": 96.0, "dimms": [{"configured_speed_raw": 5600, "rated_speed_raw": 5600, "speed_unit": "MT/s"}], "xmp_note": "4 DIMM(s) at 5600 MT/s"})

        gpu = dict(request_token="fixture", apex_available=True, apex_limits_w=[450, 460, 470, 480],
                   controller={"state": "NOT_ENABLED"}, competing_controllers=[], sample={
                       "name": "NVIDIA test adapter", "driver": "simulated",
                       "available": True, "temperature_c": 40, "utilization_percent": 0,
                       "power": {"current_w": 450, "default_w": 450, "limits_w": [150, 480]},
                       "core_offset": {"current": 0}, "memory_offset": {"current": 0},
                       "vram_total_bytes": 24*2**30, "vram_used_bytes": 2**30,
                       "fans": {"limits_percent":[30,100], "values": [{"index":0, "policy":0, "duty":30}, {"index":1, "policy":0, "duty":32}]}})
        fan_test = dict(reject=False, board_error=False)
        def respond(route):
            req = route.request
            if not req.url.startswith("http://localhost/"):
                return route.abort()
            name = req.url.split("localhost/")[1].split("?")[0]
            if name in ("suite.js", "suite.css", "index.html", "portable_ui.js"):
                return route.fulfill(path=str(ROOT / name))
            if name.startswith("api/ai/history/"):
                period=name.rsplit("/",1)[1]
                count={"1h":60,"24h":24,"7d":7,"14d":14,"30d":30,"90d":90}[period]
                duration=60000 if period=="1h" else 3600000 if period=="24h" else 86400000
                points=[dict(at=1797638400000-(count-1-i)*duration,output=None if i==0 else i*10000,
                             mean=100+i if i else None,peak=120+i if i else 0,active=int(i>0),
                             lanes=1+i%5 if i else None,queued=i%3 if i else None,requests=i*2 if i else None,
                             samples=2,seconds=2,estimated=i*60) for i in range(count)]
                return route.fulfill(json=dict(period=period,size=duration,daily=duration==86400000,bars=points))
            if name=="api/ai/activity":
                import time
                return route.fulfill(json=dict(available=True,sampled_at_ms=time.time()*1000,active_slots=1,
                    slots_total=2,aggregate_decode_tok_s=250,slots=[dict(id=1,state="decoding",tok_s=250,
                    is_processing=True,ctx_used=9500,n_ctx=10000,draft_accept_pct=77,generated=512,ttft_s=.5)]))
            if name == "api/startup":
                return route.fulfill(json={"warnings":[],"items":[{"name":"Sample application","source":"Run",
                    "scope":"user","enabled":True,"id":"a"*32,"revision":"b"*32},
                    {"name":"Packaged app","source":"Package","scope":"user","managed":True,"enabled":False}]})
            if name == "api/ancilla/voice":
                return route.fulfill(status=503, json={"error":"no local voice"})
            if name == "api/ancilla/status":
                return route.fulfill(json={"request_token": "fixture", "base_state": base})
            if name == "api/gpu":
                gpu["controller"]["go_cooling"] = False
                gpu["controller"]["state"] = base["gpu_controller_state"]
                return route.fulfill(json=gpu)
            if name == "api/fans":
                return route.fulfill(json=dict(available=True, request_token="fixture"))
            if name == "api/fans/preset":
                commands.append(req.post_data_json)
                if fan_test['board_error']:
                    return route.fulfill(status=503,json=dict(error='simulated board failure'))
                return route.fulfill(json=dict(ok=True))
            if name == "api/gpu/command":
                commands.append(req.post_data_json)
                if commands[-1]["action"] in ("fan_max", "fan_auto", "fan_curve"):
                    gpu["controller"]["id"] = str(len(commands))
                    base["gpu_controller_state"] = "FAILED" if fan_test['reject'] else "APPLIED_READBACK_VERIFIED"
                    return route.fulfill(json={"state":"QUEUED","id":str(len(commands))})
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
                elif data["action"] == "unified_tune":
                    base["unified_tune"] = {"active": True, "phase": "gpu_sweep", "profile": data.get("profile", "Apex"), "job_id": "u1"}
                    return route.fulfill(json={"ok": True, "result": {"ok": True, "summary": "Unified Apex Auto-Tune started"}, **base})
                elif data["action"] == "cancel_unified_tune":
                    base["unified_tune"] = {"active": False, "phase": "cancelled"}
                    return route.fulfill(json={"ok": True, "result": {"ok": True, "summary": "Unified tune cancelled"}, **base})
                elif data["action"] == "restore_all":
                    base.update(normal_mode=True, stance=None, include_hygiene=False, autopilot={"enabled": False},
                                unified_tune={"active": False, "phase": "IDLE", "error": None, "applied": False, "candidate": None})
                    return route.fulfill(json={"ok": True, "result": {"ok": True, "summary": "All restored to Stock"}, **base})
                return route.fulfill(json={"ok": True, **base})
            if req.method != "GET":
                commands.append({"unexpected": name})
            return route.fulfill(status=503, json={"error": "offline fixture"})

        page.add_init_script("window.voiceAttempts=0; window.SpeechRecognition=class{constructor(){window.voiceAttempts++}}")
        page.route("**/*", respond)
        page.goto("http://localhost/index.html?nosplash=1&tab=tuning")
        with page.expect_response(lambda r:r.url.endswith("/api/ancilla/voice")):
            page.locator("#deus-voice-toggle").click()
        page.get_by_text("Local voice is unavailable.",exact=False).first.wait_for()
        assert page.evaluate("window.voiceAttempts")==0
        page.locator("#tab-science").click()
        page.locator(".tm-col.tm-missing").first.wait_for(state="attached")
        assert page.locator(".tm-col").count()==14
        # Use the actual Performance canvas renderer and a controlled clock.
        # A point must move left at 1/60 plot width per second. A feed outage
        # splits the stroke. No synthetic observation is added to live data.
        motion = page.evaluate("""() => {
            const c=document.createElement('canvas');
            c.id='test-time-axis';c.style.cssText='width:644px;height:180px;position:fixed';
            document.body.append(c);
            try{
                const ctx=c.getContext('2d'),out=[];
                const at=1700000000000;
                const samples=[-12000,-10000,-2000,0].map((age,i)=>({at:new Date(at+age).toISOString(),v:10*(i+1)}));
                const move=ctx.moveTo.bind(ctx),line=ctx.lineTo.bind(ctx),arc=ctx.arc.bind(ctx);
                ctx.moveTo=(x,y)=>{if(Math.abs(ctx.lineWidth-1.85)<0.001)out.push(['M',x]);move(x,y)};
                ctx.lineTo=(x,y)=>{if(Math.abs(ctx.lineWidth-1.85)<0.001)out.push(['L',x]);line(x,y)};
                ctx.arc=(x,...rest)=>{out.push(['tip',x]);arc(x,...rest)};
                chart(c.id,samples,[['v','#36e0ff']],100,at);
                const first=out.splice(0);
                chart(c.id,samples,[['v','#36e0ff']],100,at+2000);
                return [first,out];
            }finally{c.remove()}
        }""")
        assert [op for op,x in motion[0]]==['M','L','M','L','tip'],motion
        assert abs(motion[0][-1][1]-634)<.01,motion
        assert all(abs(a[1]-b[1]-20)<.01 for a,b in zip(*motion)),motion
        page.locator("#wa-trend").wait_for()
        page.wait_for_function("()=>+document.querySelector('#wa-trend').dataset.points>0")
        assert page.locator('#wa-trend').get_attribute('data-traces')=='4'
        for w,h in [(1920,1000),(2560,1370),(1440,800),(3840,2160)]:
            page.set_viewport_size(dict(width=w,height=h))
            a=page.locator('.tm-engine').bounding_box()
            b=page.locator('#tm-history').bounding_box()
            assert a['x']+a['width']<b['x'] and abs(a['y']-b['y'])<2 and b['width']<=700
            assert page.locator('#wa-trend').bounding_box()['height']<=150
            assert page.locator('.tm-plot').bounding_box()['height']<=165
        page.set_viewport_size(dict(width=960,height=720))
        page.locator('button[data-view=lines]').click()
        assert page.locator('#wa-trend').get_attribute('data-traces')=='1'
        page.locator('button[data-view=cards]').click()
        page.locator(".tm-full").first.wait_for()
        assert "77% drafts accepted" in page.locator(".tm-lane-rate").inner_text()
        assert page.locator(".tm-col.tm-high").count()==1
        for span,n in [("1h",60),("24h",24),("7d",7),("30d",30),("90d",90),("14d",14)]:
            page.locator(f'.tm-switch button[data-value="{span}"]').click()
            page.wait_for_function("n=>document.querySelectorAll('.tm-col').length===n",arg=n)
            assert page.locator(".tm-fill").count()==n-1
        page.locator('.tm-switch button[data-value="speed"]').click()
        assert page.locator(".tm-peak").count()==13
        page.locator(".tm-bars").press("Home")
        assert "Idle" in page.locator(".tm-detail").inner_text()
        page.locator(".tm-bars").press("ArrowRight")
        assert "101 tok/s" in page.locator(".tm-detail").inner_text()
        page.locator(".tm-expand").click()
        assert page.locator(".tm-expanded").count()==1
        page.locator(".tm-expand").press("Escape")
        assert page.locator(".tm-expanded").count()==0
        for width in [1440,960,720,390]:
            page.set_viewport_size(dict(width=width,height=800))
            assert page.evaluate("['tm-history','science-page'].every(id=>{const e=document.getElementById(id);return e.scrollWidth<=e.clientWidth+1})")
        page.set_viewport_size(dict(width=960,height=720))
        page.locator(".tm-switch button[data-value=output]").click()
        page.get_by_role("button",name="Lane bars",exact=True).click()
        page.locator(".mgr-lane").first.wait_for()
        page.locator('button[data-value=curves]').click()
        assert page.locator('.wa-curves path').count()==4
        page.locator('button[data-value=compare]').click()
        assert page.locator('.wa-curves').count()==0
        page.wait_for_function("()=>document.querySelectorAll('.mgr-bar').length===56")
        assert page.locator('.mgr-bar[data-key=queued][data-raw="0"]').count()==4
        assert page.locator('.mgr-bar.mgr-absent').count()==3
        page.locator(".tm-bars").press("End")
        assert "Requests 26" in page.locator(".tm-detail").inner_text()
        assert "Decode 113 tok/s" in page.locator(".tm-detail").inner_text()
        for key in ("lanes","rate","queued","requests"):
            assert page.locator(".mgr-bar[data-key="+key+"]").evaluate_all(
                "els=>Math.max(...els.map(e=>e.dataset.raw>0?parseFloat(e.style.height):0))") == 100
        page.locator(".mgr-key button[data-series=queued]").click()
        assert page.locator(".mgr-bar").count()==42
        page.locator(".mgr-key button[data-series=queued]").click()
        if os.environ.get("BS_FIXTURE_IMAGE"):
            page.locator("#tm-history").screenshot(path=os.environ["BS_FIXTURE_IMAGE"], type="jpeg",quality=85)
        page.locator("#tab-hardware").click()
        assert "PC-Z Specs" in page.locator('#tab-hardware').inner_text()
        assert page.locator('#hardware-page h2').first.text_content().strip() == 'PC-Z Specs',page.locator('#hardware-page').inner_text()[:90]
        page.locator("#tab-startup").click()
        page.get_by_role("button",name="Disable Sample application").wait_for()
        assert page.locator("#startup-list .startup-entry").count()==3
        page.locator("#startup-search").fill("Sample")
        assert page.locator("#startup-list .startup-entry").count()==2
        page.locator("#startup-search").fill("")
        page.locator("#startup-filter").select_option("off")
        assert page.locator("#startup-list .startup-entry").count()==2
        page.locator("#tab-tuning").click()
        page.locator("#tune-ancilla").wait_for()
        # Consolidated visible permissions bar & 3-pillar strip & unified actions (no hidden drawers)
        assert page.locator("#ai-options-more").count() == 0
        for sel in ("#gpu-risk", "#apex-risk", "#ancilla-gpu-lock", "#ancilla-hygiene", "#gpu-enable",
                    "#bs-three-pillars", "#unified-tune-apex", "#restore-all-stock"):
            assert page.locator(sel).is_visible(), f"Expected {sel} to be immediately visible"
        assert page.locator("#gpu-enable").is_enabled()
        page.wait_for_function("document.querySelector('#pillar-ram-usage').textContent.includes('5600 MT/s')")
        assert "24.0 / 96.0 GiB" in page.locator("#pillar-ram-usage").inner_text()
        assert page.locator("#gpu-manual").is_hidden()
        page.locator("#tune-hand").click()
        page.locator("#gpu-manual").wait_for()
        page.locator("#tune-hand").click()
        assert page.locator("#gpu-manual").is_hidden()
        page.locator("#tune-test").click()
        workload = page.locator("#tune-profile")
        assert workload.locator("option").all_text_contents() == ["Gaming", "Math & Science", "AI Work"]
        workload.select_option(label="AI Work")
        assert "FP16" in page.locator("#tune-description").inner_text()
        assert page.locator("#gpu-tune").is_disabled()
        workload.select_option(label="Math & Science")
        assert "FP64" in page.locator("#tune-description").inner_text()
        assert not commands
        page.locator("#tune-ancilla").click()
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
        for width, height in [(1920,1080),(2560,1440),(3840,2160),(1366,768),(960,640),(810,580),(720,600),(390,760)]:
            page.set_viewport_size(dict(width=width,height=height))
            page.wait_for_timeout(250)
            result = page.evaluate("""()=>{
                const root=document.getElementById('tuning-page'),mark=document.getElementById('bs-brand-emblem');
                const frame=mark.getBoundingClientRect(),image=mark.querySelector('canvas,svg').getBoundingClientRect();
                root.scrollTop=root.scrollHeight;
                const last=root.querySelector('#mode-hardware').getBoundingClientRect();
                return [root.scrollWidth<=root.clientWidth+1, root.scrollTop>0||root.scrollHeight<=root.clientHeight+2,
                 last.bottom<=root.getBoundingClientRect().bottom+2,
                 [...root.querySelectorAll('.panel')].every(e=>!e.offsetWidth||e.scrollHeight<=e.clientHeight+2),
                 image.top>=frame.top && image.bottom<=frame.bottom && image.width<=frame.width,
                 document.documentElement.scrollWidth<=innerWidth]
            }""")
            assert all(result), (width, result)
        page.locator("#tab-performance").click()
        disks = [{"key":f"PhysicalDrive{i}", "volumes":[f"{letter}:"], "read_bps":65536, "write_bps":1024}
                 for i, letter in enumerate("CDEF")]
        draw = "(disks)=>drawDiskHistory({disk_io:disks,history:[]},true)"
        page.evaluate(draw, disks)
        page.evaluate("document.body.classList.remove('nav-collapsed')")
        assert page.locator(".perf-charts > .disk-group").count() == 1
        assert page.locator("#disk-traces canvas:visible").count() == 4
        for width, height in [(1920,1080),(2560,1440),(3840,2160),(1366,768),(1280,720),(931,973),(960,720),(800,720),(760,720)]:
            page.set_viewport_size(dict(width=width,height=height))
            page.wait_for_timeout(220)
            result = page.evaluate("""()=>{
                const page=document.getElementById("performance-page"),box=page.getBoundingClientRect();
                const charts=[...page.querySelectorAll(".perf-charts canvas")].map(e=>e.getBoundingClientRect());
                return [page.scrollWidth<=page.clientWidth+1,page.scrollHeight<=page.clientHeight+1,
                        charts.length===8,charts.every(c=>c.width>90&&c.height>=50&&c.bottom<=box.bottom+1)]
            }""")
            assert all(result), (width, height, result)
            if width>=1366:
                size=page.locator('#perf-cpu-pane').bounding_box()
                assert size['width']<=440 and size['height']<200, size
                assert page.locator('.perf-ai canvas:visible').count()==4
                if height>=1110:
                    page.locator('.perf-context .lane-chip').first.wait_for()
                    assert '95%' in page.locator('.perf-context .lane-chip').first.inner_text()
                page.wait_for_function("()=>document.querySelector('#perf-ai-tokens').dataset.points==='60'")
                assert page.locator('#perf-ai-speed').get_attribute("data-points")!='0'
                assert page.locator('.perf-ai').evaluate("e=>e.getBoundingClientRect().bottom<=document.querySelector('#performance-page').getBoundingClientRect().bottom")
        page.locator("#perf-customize").click()
        page.locator('[data-key="disks"] [data-step="-1"]').click()
        page.locator('[data-key="disk:PhysicalDrive1"] [data-step="-1"]').click()
        page.locator('[data-key="disk:PhysicalDrive2"] input').uncheck()
        page.locator('[data-key="ram"] input').uncheck()
        page.locator('[data-op="save"]').click()
        page.reload()
        page.evaluate(draw, disks)
        assert page.locator("#perf-ram-chart").is_hidden()
        assert page.locator(".perf-charts > section").evaluate_all(
            "els=>els.map(e=>e.dataset.chartKey)") == ["cpu","gpu","ram","disks","network"]
        assert page.locator("#disk-traces > section:visible").evaluate_all(
            "els=>els.map(e=>e.dataset.chartKey)") == ["disk:PhysicalDrive1","disk:PhysicalDrive0","disk:PhysicalDrive3"]
        page.locator("#perf-customize").click()
        page.locator('[data-op="reset"]').click()
        page.locator('[data-op="save"]').click()
        assert page.locator("#perf-ram-chart").is_visible()
        assert page.locator("#disk-traces canvas:visible").count() == 4
        page.evaluate(draw, disks[:2])
        assert page.locator("#disk-traces canvas:visible").count() == 2
        page.evaluate(draw, disks)
        assert page.locator("#disk-traces canvas:visible").count() == 4
        page.locator("#perf-hardware").click()
        assert page.locator("dialog[open] #perf-resources").is_visible()
        page.keyboard.press("Escape")
        page.locator("#perf-rig-toggle").click()
        assert page.locator("dialog[open] #perf-lower-deck").is_visible()
        page.keyboard.press("Escape")
        base["gpu_controller_state"] = "READY"
        page.locator("#tab-tuning").click()
        page.locator("#tune-test").click()
        page.locator("#mode-apex").click()
        page.wait_for_function("document.getElementById('gpu-controller-state').textContent.includes('READY')")
        assert workload.input_value() == "AI Work"
        assert "480 W / +45 MHz" in page.locator("#apex-plan").inner_text()
        assert page.locator("#gpu-cooling").is_visible()
        assert page.locator("#gpu-manual").is_hidden()
        assert page.locator(".bs-fours button").count()==4
        page.select_option("#cool-scope","gpu")
        page.locator("#cool-curve summary").click()
        page.wait_for_function("()=>document.querySelector('#fan-chart')?.getAttribute('aria-label')?.includes('74°C → 80%')")
        assert "74°C → 80%" in page.locator("#fan-chart").get_attribute("aria-label")
        page.locator("#cool-curve summary").click()
        assert page.locator("#fan-go").is_enabled()
        if os.environ.get("BS_CAPTURE_FIXTURE"):
            page.set_viewport_size({"width":1300, "height":860})
            page.locator('#gpu-cooling').scroll_into_view_if_needed()
            page.wait_for_timeout(500)
            page.screenshot(path=os.environ["BS_CAPTURE_FIXTURE"])
        page.once("dialog", lambda d: d.accept())
        page.locator("#fan-go").click()
        page.wait_for_timeout(250)
        assert commands[-1] == {"action":"fan_max","acknowledge_risk":True}
        page.wait_for_function("()=>document.querySelector('#cool-result').textContent.includes('GPU target verified')")
        page.select_option("#cool-scope","both")
        assert page.locator("#fan-quiet").is_disabled()
        page.once("dialog",lambda d:d.accept())
        page.locator("#fan-turbo").click()
        page.wait_for_function("()=>document.querySelector('#cool-result').textContent.includes('GPU verified.')")
        page.wait_for_timeout(150)
        assert commands[-2]==dict(action="fan_curve",settings=[[40,70],[60,82],[74,96],[79,100]],acknowledge_risk=True)
        assert commands[-1]==dict(preset="Turbo")
        fan_test.update(board_error=True)
        page.once("dialog",lambda d:d.accept())
        page.locator("#fan-auto").click()
        page.wait_for_function("()=>document.querySelector('#cool-result').textContent.includes('simulated board failure')")
        assert commands[-1]==dict(preset="Regular")
        fan_test.update(reject=True,board_error=False)
        start=len(commands)
        page.once("dialog",lambda d:d.accept())
        page.locator("#fan-go").click()
        page.wait_for_function("()=>document.querySelector('#cool-result').textContent.includes('ASUS command withheld')")
        assert len(commands)==start+1 and commands[-1]["action"]=="fan_max"
        base["gpu_controller_state"]="READY"
        page.evaluate("()=>gpuRefresh()")
        assert page.locator("#gpu-enable").is_hidden()
        assert page.locator("#gpu-risk").is_visible()
        assert page.locator("#apex-risk").is_visible()
        before = len(commands)
        page.locator("#gpu-risk").check()
        assert page.locator("#gpu-tune").is_disabled()
        page.locator("#apex-risk").check()
        assert page.locator("#gpu-tune").is_enabled()
        # P8 compositor-spike rule: P8 + low power + <= 60% util does NOT block Start Tune
        gpu["sample"].update(pstate="P8", power_w=44.0, utilization_percent=38)
        page.evaluate("()=>gpuRefresh()")
        page.wait_for_function("document.querySelector('#tune-checks').textContent.includes('Idle P8')")
        assert page.locator("#gpu-tune").is_enabled()
        assert page.locator("#unified-tune-apex").is_enabled()
        # P8 with high power_w > 112.5 blocks Start Tune
        gpu["sample"].update(pstate="P8", power_w=120.0, utilization_percent=20)
        page.evaluate("()=>gpuRefresh()")
        assert page.locator("#gpu-tune").is_disabled()
        assert "board power" in page.locator("#tune-checks").inner_text()
        # > 60% in P8 still blocks
        gpu["sample"].update(pstate="P8", power_w=44.0, utilization_percent=75)
        page.evaluate("()=>gpuRefresh()")
        assert page.locator("#gpu-tune").is_disabled()
        # Absent pstate + > 10% util still blocks
        gpu["sample"].pop("pstate", None)
        gpu["sample"].pop("power_w", None)
        gpu["sample"]["utilization_percent"] = 25
        page.evaluate("()=>gpuRefresh()")
        assert page.locator("#gpu-tune").is_disabled()
        gpu["sample"]["utilization_percent"] = 0
        page.evaluate("()=>gpuRefresh()")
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
        # Non-Stock state attaches prepare_stock: True
        gpu["sample"]["core_offset"]["current"] = 30
        page.evaluate("()=>gpuRefresh()")
        assert page.locator("#gpu-tune").is_enabled()
        page.once("dialog", lambda d: d.accept())
        page.locator("#gpu-tune").click()
        page.wait_for_timeout(250)
        assert commands[-1] == dict(action="tune",profile="Apex",acknowledge_risk=True,acknowledge_upper_power=True,prepare_stock=True)
        gpu["sample"]["core_offset"]["current"] = 0
        page.evaluate("()=>gpuRefresh()")
        # Unified Full Auto-Tune Apex & Restore All to Stock
        page.locator("#ancilla-hygiene").check()
        page.locator("#unified-tune-apex").click()
        page.wait_for_function("document.querySelector('#unified-tune-cancel').hidden === false")
        assert commands[-1] == dict(action="unified_tune", profile="Apex", acknowledge_risk=True, acknowledge_upper_power=True, include_hygiene=True, auto_apply=True)
        page.locator("#unified-tune-cancel").click()
        page.wait_for_function("document.querySelector('#unified-tune-cancel').hidden === true")
        assert commands[-1] == dict(action="cancel_unified_tune")
        page.locator("#restore-all-stock").click()
        page.wait_for_function("document.getElementById('mode-state').textContent.includes('Normal')")
        assert commands[-1] == dict(action="restore_all", include_board_fans=True)
        assert "All restored to Stock" in page.locator("#unified-tune-status").inner_text()
        assert not page.locator("#ancilla-hygiene").is_checked()
        page.select_option("#cool-scope", "gpu")
        page.locator("#restore-all-stock").click()
        page.wait_for_timeout(150)
        assert commands[-1] == dict(action="restore_all", include_board_fans=False)
        page.once("dialog", lambda d: d.accept())
        page.locator("#mode-normal").click()
        page.wait_for_function("document.getElementById('mode-state').textContent.includes('Normal')")
        assert commands[-1] == {"action": "set_normal_mode"}
        page.locator("#mode-hardware summary").click()
        assert page.evaluate("()=>{const e=document.getElementById('tuning-page');return e.scrollWidth<=e.clientWidth+1}")
        # Topbar vital-chip[data-jump] clicks work cleanly before & after latest is populated
        page.set_viewport_size(dict(width=1440, height=900))
        page.locator(".vital-chip[data-jump='gpu']").click()
        page.evaluate("latest = {hardware:{}, system:{}}")
        for target, page_id in [("gpu", "gpu-page"), ("memory", "memory-page"), ("cooling", "cooling-page"), ("performance", "performance-page")]:
            page.locator(f".vital-chip[data-jump='{target}']").click()
            assert page.locator(f"#{page_id}").is_visible(), f"Expected #{page_id} visible after vital-chip click"
        assert not errors, errors
        browser.close()
        print("Offline UI checks passed")


if __name__ == "__main__":
    run()
