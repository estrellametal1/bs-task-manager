"""BrainSlayer boot-intro regression checks. Run with Python + Playwright.

ui_smoke.py loads the dashboard with ?nosplash=1, so the splash rig has no
coverage there. This file closes the gap that let boot-intro drift pass
unnoticed: it proves the intro animates, completes its lifecycle, replays on
demand, honors skip paths and degrades gracefully under reduced motion.
No backend, hardware or audio output is required (offline route fixtures).
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

MOTION_JS = r"""async (samples) => {
  const c = document.getElementById('bs-splash-skull');
  const sp = document.getElementById('bs-boot-splash');
  const seen = [];
  for (let k = 0; k < samples; k++) {
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const ctx = c.getContext('2d');
    const d = ctx.getImageData(0, 0, c.width, c.height).data;
    let sum = 0, lit = 0;
    for (let i = 0; i < d.length; i += 160) { const v = d[i] + d[i+1] + d[i+2]; sum += v; if (v > 18) lit++; }
    seen.push({t: Math.round(performance.now()), hidden: !!sp.hidden, sum, lit});
    await new Promise(r => setTimeout(r, 240));
  }
  return seen;
}"""


def run():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True, args=["--mute-audio"])

        def respond(route):
            req = route.request
            if not req.url.startswith("http://localhost/"):
                return route.abort()
            name = req.url.split("localhost/", 1)[1].split("?")[0]
            if name in ("suite.js", "suite.css", "index.html", "portable_ui.js"):
                return route.fulfill(path=str(ROOT / name))
            return route.fulfill(status=503, json={"error": "offline fixture"})

        def fresh_page(**ctx_kwargs):
            context = browser.new_context(viewport={"width": 960, "height": 720}, **ctx_kwargs)
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", respond)
            return context, page, errors

        # 1. Boot intro animates, then completes its lifecycle.
        context, page, errors = fresh_page()
        page.goto("http://localhost/index.html", wait_until="commit")
        samples = page.evaluate(MOTION_JS, 9)
        visible = [s for s in samples if not s["hidden"]]
        assert len(visible) >= 6, samples
        assert max(s["lit"] for s in visible) > 2000, samples          # rig artwork painted
        motion = sum(1 for a, b in zip(visible, visible[1:]) if a["sum"] != b["sum"])
        assert motion >= 5, samples                                    # frames keep changing
        page.wait_for_timeout(3200)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden"), "intro never hid"
        assert not errors, errors
        context.close()

        # 2. Click-to-replay on the brand emblem restarts the intro.
        context, page, errors = fresh_page()
        page.goto("http://localhost/index.html?nosplash=1", wait_until="load")
        page.wait_for_timeout(400)
        page.click("#bs-brand-emblem")
        page.wait_for_timeout(250)
        assert page.evaluate("!document.getElementById('bs-boot-splash').hidden")
        samples = page.evaluate(MOTION_JS, 6)
        visible = [s for s in samples if not s["hidden"]]
        assert len(visible) >= 4 and max(s["lit"] for s in visible) > 2000, samples
        motion = sum(1 for a, b in zip(visible, visible[1:]) if a["sum"] != b["sum"])
        assert motion >= 3, samples
        assert not errors, errors
        context.close()

        # 3. Explicit skip paths stay authoritative.
        context, page, errors = fresh_page()
        page.goto("http://localhost/index.html?nosplash=1", wait_until="commit")
        page.wait_for_timeout(700)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden")
        assert not errors, errors
        context.close()

        # 4. Reduced motion: calm choreography - story still plays, no shake.
        context, page, errors = fresh_page(reduced_motion="reduce")
        page.goto("http://localhost/index.html", wait_until="commit")
        page.wait_for_timeout(1300)
        lit = page.evaluate("""(() => {
            const c = document.getElementById('bs-splash-skull');
            const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
            let lit = 0;
            for (let i = 0; i < d.length; i += 160) { if (d[i] + d[i+1] + d[i+2] > 18) lit++; }
            return lit;
        })()""")
        assert lit > 2000, "reduced-motion frame never painted"
        calm_motion = page.evaluate(MOTION_JS, 2)
        assert calm_motion[0]["sum"] != calm_motion[1]["sum"], ("reduced motion must still animate the story", calm_motion)
        page.wait_for_timeout(4200)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden")
        assert not errors, errors
        context.close()

        # 5. Background launch: a hidden window defers the intro until watched.
        context = browser.new_context(viewport={"width": 960, "height": 720})
        context.add_init_script("""
          window.__hidden = true;
          Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.__hidden});
          Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => window.__hidden ? 'hidden' : 'visible'});
        """)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", respond)
        page.goto("http://localhost/index.html", wait_until="commit")
        page.wait_for_timeout(1200)
        assert not page.evaluate("document.getElementById('bs-boot-splash').hidden"), "hidden-window splash should stay up"
        lit0 = page.evaluate("""(() => {const c=document.getElementById('bs-splash-skull');
            const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
            let lit=0;for(let i=0;i<d.length;i+=160){if(d[i]+d[i+1]+d[i+2]>18)lit++;}return lit})()""")
        assert lit0 < 50, ("rig started while hidden", lit0)
        page.evaluate("window.__hidden=false;document.dispatchEvent(new Event('visibilitychange'))")
        samples = page.evaluate(MOTION_JS, 6)
        visible = [s for s in samples if not s["hidden"]]
        assert len(visible) >= 4 and max(s["lit"] for s in visible) > 2000, samples
        motion = sum(1 for a, b in zip(visible, visible[1:]) if a["sum"] != b["sum"])
        assert motion >= 3, samples
        page.wait_for_timeout(4000)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden"), "deferred intro never hid"
        assert not errors, errors
        context.close()

        # 6. Mid-run occlusion: freeze+hold while hidden, replay fresh when watched.
        context = browser.new_context(viewport={"width": 960, "height": 720})
        context.add_init_script("""
          window.__hidden = false;
          Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.__hidden});
          Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => window.__hidden ? 'hidden' : 'visible'});
        """)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", respond)
        page.goto("http://localhost/index.html", wait_until="commit")
        page.wait_for_timeout(900)
        s1 = page.evaluate(MOTION_JS, 2)
        assert s1[0]["sum"] != s1[1]["sum"], ("intro not animating while visible", s1)
        run0 = page.evaluate("window.bsSplashDiag().runId")
        page.evaluate("window.__hidden=true;document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(900)
        assert not page.evaluate("document.getElementById('bs-boot-splash').hidden"), "occluded intro must hold"
        f1 = page.evaluate(MOTION_JS, 2)
        f2 = page.evaluate(MOTION_JS, 2)
        assert f1[0]["sum"] == f2[0]["sum"], ("canvas should freeze while occluded", f1, f2)
        page.evaluate("window.__hidden=false;document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(400)
        run1 = page.evaluate("window.bsSplashDiag().runId")
        assert run1 == run0, ("resume must continue the same run, not replay", run0, run1)
        samples = page.evaluate(MOTION_JS, 6)
        visible = [s for s in samples if not s["hidden"]]
        assert len(visible) >= 4 and max(s["lit"] for s in visible) > 2000, samples
        motion = sum(1 for a, b in zip(visible, visible[1:]) if a["sum"] != b["sum"])
        assert motion >= 3, ("resumed intro must animate", samples)
        page.wait_for_timeout(4500)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden"), "resumed intro never hid"
        # After completion, visibility churn must never re-fire the intro.
        page.evaluate("window.__hidden=true;document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(300)
        page.evaluate("window.__hidden=false;document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(600)
        assert page.evaluate("document.getElementById('bs-boot-splash').hidden"), "intro re-fired after completion"
        assert not errors, errors
        context.close()

        browser.close()
    print("Boot-intro regression checks passed")


if __name__ == "__main__":
    run()