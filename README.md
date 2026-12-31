# BS Task Manager

**A zero-install, zero-cloud Windows hardware dashboard with a soul.**
BrainSlayer OS · DNAi Task Manager Suite · EMP Software (Estrella Metal Productions)

**[Download BS Task Manager 0.14.2 for Windows x64](https://github.com/estrellametal1/bs-task-manager/releases/tag/v0.14.2)** · [Changes and qualification](CHANGELOG.md)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-ff5533)]()

[![License](https://img.shields.io/badge/license-MIT-a9b5c5)](LICENSE)

Extract the ZIP and open **BS Task Manager.exe**, or use the per-user installer.
The dashboard opens at http://127.0.0.1:8768 and includes its own runtime.
Ancilla runs on the CPU. Optional GPU trials allocate GPU memory. Hardware changes
require supported drivers and explicit Windows permissions. Start the dashboard
normally and approve only the controller you intend to use.

![Dual-jaw proof render](docs/images/bs_dual_jaw_proof.png)

![Die-cut skull icon preview](docs/images/bs_icon_preview.png)

---

## What you get

- **Ask Ancilla about free memory.** “How much memory is free?” reports available RAM. Ask about VRAM for GPU memory. These questions leave working sets unchanged.
- **Live hardware telemetry** — CPU (per-core + active), RAM, processes,
  disks, network, and GPU identity via NVIDIA NVML when present. Zero driver
  installs and zero scheduled helpers.
- **Compact Performance dashboard.** View CPU, GPU, RAM and Wi-Fi together. One **Disk activity** pane shows separate read and write graphs for each physical drive. If Wi-Fi counters are unavailable, the network graph covers all adapters.
- **Performance → Customize** lets you move the entire disk pane, arrange individual drives within it, and hide or restore charts. Choose **Save layout** to keep your changes in this browser.
- **GPU fans** opens the active cooling panel. The ZIP and installer include the same NVIDIA controller and ASUS Fan Xpert preset integration. The [compatibility table](CHANGELOG.md) distinguishes readback, simulations and unverified hardware changes.
- **AI Workstation & All-GPU Multi-Adapter Telemetry (`0.14.0`–`0.14.2`).** Simultaneous per-UUID NVIDIA telemetry plus non-NVIDIA Windows adapter inventory across all 6 dashboard surfaces (Top Header Bar, Performance, PC-Z Specs, Thermals & Sensors, Tuner & Fans GPU Target Selector, and AI Workstation), 4-profile 12-step transactional workstation switcher with truthful readiness verification (`VM-R1`), global intake-pause sentinel + honest checkpoint replay (`VM-R2`), fail-closed timezone-invariant `-FilterXPath` UTC Windows Event Log hardware health gating (`VM-R4`), live loopback Verdant Vision (`:8772`) perception status, and Verdant Mind `v1.5` learning counters.
- **Work & Agents** groups local AI processes and shows live inference lanes when a local Hermes sampler supplies them. **AI Evidence** keeps up to 120 activity samples in this browser. It excludes prompts and replies and cannot verify that an agent completed a task.
- **Ancilla v2 — local PC AI & hands-free voice.** Press `Ctrl+K` or the
  🎙️ VOICE button. A bundled Rust engine (`ancilla_engine/`) routes utterances
  on-CPU with a hard safety floor: negation-aware blocking
  (`BLOCKED_NEGATION`) and protected-process blocking
  (`BLOCKED_PROTECTED_PROCESS`) live in the service, not in the UI.
- **Ancilla Base-State & AI Auto-Tuner + `0-FX BENCH`.** Switch between
  **Apex**, **Balanced**, and **Cryo** stances (or **Restore Baseline**) via
  in-process Win32 APIs (`powrprof`, `ntdll`/`winmm` timer resolution, hybrid
  P/E-core EcoQoS steering), toggle opt-in **AI Autopilot**, inspect any process
  with **X-Ray**, or enable **`0-FX BENCH`** for zero-overhead monitoring.
- **The BrainSlayer boot intro** — a 6-part articulated Sangheili skull
  canvas rig (cranium + four hinged mandibles) that roars in sync with a real
  recorded Halo Elite combat roar (`assets/brainslayer_roar.wav`, kept in the
  free open-source release by owner decision). Click the skull emblem anytime
  to replay it.
- **Graceful degradation** — on a PC without NVIDIA NVML, LibreHardwareMonitor
  WMI, or fan-control hardware, those panels report *unavailable* explicitly.
  Nothing crashes, nothing is silently zeroed.
- **Strict local security** — loopback-only HTTP with exact `Host` + `Origin`
  checks and a per-process CSRF token (`secrets.compare_digest`), CSP with
  `img-src 'self' data:`, no external URLs, no telemetry endpoints.
- **Privacy by construction** — the portable build contains no personal
  paths, no project records, no credentials, no user data.

## Operating Ancilla AI & the Tuner

For complete commands, voice modes, Process X-Ray details, and Tuner stances, see **[ANCILLA_AND_TUNER_GUIDE.md](ANCILLA_AND_TUNER_GUIDE.md)**.

- **Ancilla Command Deck (`Ctrl+K` / `⚡ ANCILLA`) & Voice (`🎙️ VOICE`):** Runs 100% on-CPU (`0 MiB VRAM`) in **Direct** (no wake word) or **Wake word (`"Ancilla"`)** mode. Supports tactical one-click chips (*Kill Frozen Apps*, *Trim Background RAM*, *PC Sitrep*, *Restart Explorer*, *Why Did It Stutter?*, *Leak & Livelock Scan*), **Process X-Ray**, theme/lighting commands, thermal alerts, and safety guards (`BLOCKED_NEGATION`, `BLOCKED_PROTECTED_PROCESS`).
- **Tuner & Fans** provides unified **Full Auto-Tune · Apex (CPU + RAM + GPU)**, one-click **Restore All to Stock**, a single consolidated **Permissions & Options** bar (including 1-click GPU controller enable), a live 3-pillar **CPU / RAM / GPU** status strip, manual GPU limits, firmware fan control, measured CUDA profiles, and a saved CPU and memory comparison. P8 desktop idle admission tolerates transient Windows DWM/WebView2 compositor spikes at idle P8 clocks without relaxing active-load, VRAM, or thermal guards. Windows-tunable controls cover power plans, the `1.0 ms` kernel timer (`winmm.timeBeginPeriod(1)`), P/E-core steering, RAM working-set trim, and NVML GPU limits; BIOS/UEFI settings (XMP/EXPO, DRAM timings, BCLK, and CPU/RAM voltages) require motherboard firmware. No overclock is applied on startup.

![Tuner showing GPU cooling controls with simulated data](docs/images/ancilla-cooling.png)

The screenshot uses simulated devices. It demonstrates navigation and controls only.

## Performance and local AI activity

On a wide screen, select an AI plot to open **Work & Agents**. Active lanes and queue depth share a count scale. Decode plots each lane in tokens per second, with the aggregate in the heading. Requests shows the counter and the change between samples. Token history estimates output in one-minute buckets using locally observed speeds. Gaps mark missing readings. Live samples move left over sixty seconds. The full history view offers longer ranges and explicit expansion.

In **Tuner & Fans**, the four cooling buttons use the selected target. Paired changes verify the GPU first. Check both results because either device can retain its own state. Quiet and the adjustable curve are GPU-only. **Manual GPU** expands and collapses the manual controls.

## Windows views and privacy

Use the version under the app title to distinguish an older open window. The sidebar has separate Processes, App history, Startup apps, Users, Details and Services pages. In Users, select Details for a session. In Services, select a running PID to inspect its process. Select the PID in Details to see all services hosted by that process. These are read-only views.

App history groups samples by executable name in memory. It shows CPU time observed since the monitor started or since Reset, peak combined working set, and running and observed process counts. It has room for 1,024 names. Short-lived processes between samples can be missed. Closing only the window keeps the monitor running. Settings > Exit clears its memory.

The dashboard has no developer analytics or usage uploads. It reads hardware and Windows counters locally. The Users view requests local session names only when selected. Voice uses the local Windows recognizer on request. If unavailable, typed commands still work. The page has no browser microphone access.

## Startup apps

Select **Startup apps** in the sidebar. Filter by name, scope or source and sort by status. Enable or disable existing desktop entries for the next sign-in. All-user changes require confirmation and an account with sufficient access. The app checks the saved Windows state after each change. Use the Windows Settings link for packaged apps and restricted entries. Startup changes do not start or stop running programs.

## Repository layout

| Path | Contents |
| --- | --- |
| `ANCILLA_AND_TUNER_GUIDE.md` | Plain-English quick-start guide for Ancilla AI, voice, Process X-Ray, and the Tuner |
| `index.html`, `suite.css`, `suite.js`, `portable_ui.js` | Frontend (dashboard, splash rig, portable presentation layer) |
| `portable_backend/` | Loopback server, telemetry, hardware inventory, Ancilla v2 service |
| `ancilla_engine/` | Rust voice/PC-AI engine source (`Cargo.toml`, `src/main.rs`) |
| `assets/` | Die-cut skull ICO, combat roar WAV, ancilla model, voice daemon + disk inventory scripts |
| `build_release.py` | Pinned PyInstaller portable build (icon-baked EXE, ZIP, manifests) |
| `tests/` | Portable-compatible unit tests |
| `docs/images/` | Screenshots and proof renders |

## Build the Windows x64 release

Use Windows x64, Rust and Python 3.12. The installer also needs NSIS 3.13.
Build in a clean checkout with a fresh output directory.

~~~powershell
cargo build --locked --release --manifest-path .\ancilla_engine\Cargo.toml
python -m venv .buildvenv
.\.buildvenv\Scripts\python -m pip install pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.10 psutil==7.2.2 nvidia-ml-py==13.615.71 setuptools==84.2.1
.\.buildvenv\Scripts\python make_inputs.py .\ancilla_engine\target\release\deus_ancilla.exe
.\.buildvenv\Scripts\python build_release.py --inputs build\inputs.json --release release-out --nsis "$env:NSIS_HOME\makensis.exe"
~~~

Omit the NSIS option for the portable ZIP alone. The package manifest lists each payload file. The release manifest covers the finished package manifest, ZIP, EXE and optional installer. Compare the SHA-256 digests with the build outputs. Test both distributions from separate folders before sharing.

## Run & verify

```bash
"release-out/BSTaskManager/BS Task Manager.exe"            # opens the browser window
"release-out/BSTaskManager/BS Task Manager.exe" --no-browser --port 8768
"release-out/BSTaskManager/BS Task Manager.exe" --snapshot --wait-seconds 12
"release-out/BSTaskManager/BS Task Manager.exe" --stop      # clean shutdown
python -m unittest discover -s tests -p "test_*.py"
python tests/ui_smoke.py  # requires Playwright and Microsoft Edge
python tests/splash_smoke.py  # boot-intro animation, replay, skip and reduced-motion checks
python tools/verify_controls.py release-out  # verifies ZIP and optional NSIS installer
```

## Windows SmartScreen note

This is an unsigned free indie open-source release. On first launch Windows
may show *"Windows protected your PC"*. That is expected: click **More info**
then **Run anyway**. The EXE is not publisher-signed; verify your copy against
the SHA-256 in `RELEASE_MANIFEST.json` if you want extra assurance.

## License

MIT — Copyright (c) 2024–2026 Estrella Metal Productions Software (EMP Software).
See [LICENSE](LICENSE).

## Work & Agents

Workload and Lane lines use the Performance chart. The last 60 seconds move left with new readings at the right. Workload plots active lanes against capacity and other metrics against their visible maxima. New requests are differences between successive counts. Toggle individual traces, including free VRAM and GPU power. Lane lines share one tok/s scale. A break longer than five seconds leaves a gap. This live series stays in the window.

Choose Output, Speed, Lines or Combined bars and a window of 1 hour, 24 hours, 7, 14, 30 or 90 days. The chart includes the current partial interval. Hover, tap or use the arrow keys on the chart to inspect a bar. Click Expand for more space. Each browser remembers the last range and metric. Live lanes show context use, generation, draft acceptance and time to first token when reported.

Choose Lane bars to compare the current speeds of individual lanes on one tok/s scale. Combined bars groups peak active lanes, average active decode rate, peak queue and observed new requests. Each color scales to its own maximum in the selected range. Select a color to hide or show it. Inspect a time interval for raw values. Requests are the increase between consecutive readings up to five seconds apart. Gaps, resets and earlier versions cannot supply missing values. A dash indicates no observation.

Daily output uses the existing Hermes aggregate output counters across all routes, in UTC. The app opens the local Hermes metrics database under HERMES_HOME (or ~/.hermes) read-only. It never opens session data or adds input and reasoning counters to the output total. Days without a counter remain blank. The adapter and telemetry sharing settings stay unchanged.

Short windows and systems without daily counters show estimates from local decode rates while Task Manager and the feed run. The collector integrates adjacent samples up to five seconds apart. Local time labels identify minute and hour buckets. Longer ranges use UTC dates. Speed is the mean of active aggregate rate samples and the peak mark is the highest sampled rate. The count of observed intervals includes partial intervals. Missing observations are hatched. Idle intervals have a flat baseline.

The only stored observations are aggregate counts, times, rates and estimated token totals. The two builds share up to 90 UTC dates in %LOCALAPPDATA%/DeusTaskManager/ai-history-v1.sqlite3. The collector runs inside the application without a scheduled task. No prompts, replies, model names, lane identifiers or GPU settings are stored in this database. The history remains after upgrading or uninstalling. To clear sampled history, exit all instances and remove that database. Hermes totals are independent.

## Optional existing CPU sensor feed

The default portable app queries local WMI. A local launcher may set BS_TM_CPU_SENSOR_DIR for this process to the existing sensor build directory. This reads state/status.json and verifies the provider process, age, units and sensor mapping. The package never launches or installs a sensor driver. Unavailable and stale readings are identified.

## Optional Hermes activity feed

Work & Agents groups recognized local applications using Windows process counters.
Per-lane rates need a local Hermes installation that provides
`hermes_cli.web_routers.local_models.local_models_telemetry`. The portable
app never starts a model or this optional adapter. Run
`python tools/sample_hermes.py --parent <monitor-pid>` from the source
checkout with that Hermes environment active and its usual home configured.
Use the Task Manager monitor PID. The adapter exits when that process exits.

The adapter samples about every two seconds and replaces
`%LOCALAPPDATA%\DeusTaskManager\ai-telemetry.json` with a bounded set of
model, queue and lane counters. It excludes prompts, outputs and credentials.
Readings expire after eight seconds. AI Evidence keeps the last 120 observations
in the current browser window. Reloading clears that history.
