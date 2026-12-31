# BS Task Manager 0.14.2

## AI Workstation 4-Profile Switcher, All-GPU Telemetry, Vision/Verdant Mind Panels & VM-R4 UTC XPath Health Gate (`0.14.0`–`0.14.2`)
- **AI Workstation 4-Profile Transactional Switcher (`portable_backend/ancilla_workstation.py`):** Config-driven (`workstation_profiles.json`) 4-profile Ancilla workstation resource manager (`max_ai_swarm`, `max_intelligence`, `creative_studio`, `game_development`) executing a 12-step transactional switch with persistent JSON journal, managed-engine-only unload safety (never touches unrelated user apps), VRAM release confirmation per hardware UUID, automatic rollback on smoke/VRAM/UUID failures, and strictly read-only (`?mode=ro`) local Kanban telemetry.
- **All-GPU Multi-Adapter Telemetry across 6 Surfaces (`telemetry.py`, `hardware_inventory.py`, `portable_gpu.py`, `suite.js`, `index.html`, `suite.css`):** Simultaneous multi-UUID NVIDIA NVML telemetry alongside non-NVIDIA Windows display adapters (`Win32_VideoController`, marked read-only) rendered consistently across the Top Header Bar, Performance strip, PC-Z Specs / Hardware, Thermals & Sensors, Tuner & Fans GPU Target Selector, and AI Workstation without double-counting.
- **Live Verdant Vision (`:8772`) & Verdant Mind `v1.5` Telemetry Cards:** Loopback-only, proxy-free, redirect-refusing probes showing live capture backend, FPS, sensitive-window redaction guard, event ring cap, and Verdant Mind `v1.5` learning counters (`model_weight_changes_active`, `auto_weight_promotion_allowed`, experiences, lessons, skills, hypotheses, experiments, rollbacks, unresolved questions) with graceful unavailable fallback.
- **Hardened Readiness, Global Intake Sentinel & Honest Replay (`VM-R1`, `VM-R2`):** Enforced truthful `STARTING`/`READY`/`DEGRADED`/`FAILED` engine readiness verification, cross-process `%LOCALAPPDATA%\BSTaskManager\ancilla_intake_paused.json` intake-pause sentinel, and honest separation between `verified_context_replay` and `metadata_checkpoint_receipt`.
- **Fail-Closed Timezone-Invariant Event Log Health Gate (`VM-R4`, `portable_backend/platform_review.py`):** Replaced PowerShell 5.1 `Get-WinEvent -FilterHashtable` (`StartTime` UTC double-offset bug) with explicit UTC ISO-8601 `-FilterXPath` (`TimeCreated[@SystemTime>='...Z']`, `query_mode="xpath_utc"`) across both since-boot and 7-day queries, tracking `WHEA-Logger`, `nvlddmkm`, `Display 4101`, and `Kernel-Power 41` with honest `boot_window_faults` (`<= boot+120s`) vs. `post_boot_runtime_faults` (`>= boot+120s`) breakdown while remaining strictly fail-closed whenever `total_faults > 0`.
- **GPU Automation & Cooling Controls (`portable_backend/gpu_automation.py`, `gpu_control.py`, `gpu_broker.py`):** Expanded multi-GPU target selection, automation tests, and quick-action tuner controls (`310/310` Python unit tests + `14/14` Node tuner quick-action tests PASS, `0` PII/secret hits).

# BS Task Manager 0.13.8

## Sustained GPU-Timed CUDA Trials, Apex Apply Race Fix & Tuner Polish
- **Sustained GPU-timed CUDA trials (`portable_backend/gpu_trial.py`):** Upgraded the synthetic matrix trial PTX kernel with a tiled inner repeat loop (`reps`) and CUDA hardware event timing (`cuEventRecord` / `cuEventElapsedTime`) after a short thermal/power steady-state warmup. Keeps 100% bit-exact binary-representable matrix verification (`fixture()` unchanged) while eliminating WDDM CPU scheduling noise and low-wattage under-loading on high-TDP GPUs so Apex OC, AI Work Efficiency, Gaming, and Math & Science sweeps measure repeatable hardware performance and stability.
- **Post-sweep Apex apply stock-readback sync (`portable_backend/ancilla_service.py`):** Unified Auto-Tune now waits briefly for the 1 Hz GPU sampler to observe the broker's Stock restoration before validating `apex_authority` and retries transient stock-readback lag in `_submit_gpu_spaced`, preventing premature apply rejection right after a winning Apex sweep.
- **Tuner UI state & banner polish (`suite.js`):** Synchronized `#ancilla-hygiene` with live `base_state.include_hygiene` (matching the RAM pillar badge), clarified GPU fan status text when the controller is `NOT_ENABLED`, and eliminated duplicate stacked controller-off warning banners.

# BS Task Manager 0.13.7

## Unified Apex Auto-Tune, P8 Idle Admission & Streamlined Tuner
- **P8 / WDDM desktop idle admission & inter-trial settle:** Fixed false Auto-Tune rejections caused by transient Windows DWM / WebView2 compositor spikes while the GPU sits in `P8`/`P10`/`P12` idle clocks with low board power (`utilization_percent <= 60` allowed only when P-state is idle and `power_w` is within the idle power cap; active states and `FakeGPU` remain strictly `<= 10%`, and thermal `< 65 C` admission / `< 75 C` inter-trial stops and VRAM headroom guards are preserved). Unified `Gaming` and `Math & Science` inter-trial waits on `wait_between_trials()`.
- **Unified CPU + RAM + GPU Apex Auto-Tune (`AncillaService.run_unified_tune`):** Added single-action coordinated tuning (`CPU Apex` power plan + `1.0 ms` kernel timer via `winmm.timeBeginPeriod(1)` + P/E-core affinity/EcoQoS steering, `RAM audit` + optional working-set hygiene, transparent `prepare_stock` GPU prep, measured CUDA sweep, and verified winner apply) with single-instance locking and cancellation safety.
- **One-Click Restore All to Stock (`AncillaService.restore_all`):** Cancels any active sweep, exits Autopilot, releases the `1.0 ms` kernel timer and steered PIDs back to captured Windows baselines, resets GPU power/clocks/fans to Stock with readback verification, and optionally resets ASUS Fan Xpert presets.
- **Single-spot visible permissions bar & 3-pillar status UI:** Consolidated all four permission/option toggles (`#gpu-risk`, `#apex-risk`, `#ancilla-gpu-lock`, `#ancilla-hygiene`) plus `#gpu-enable` into one always-visible Permissions & Options bar in `#mode-board` (removing `#ai-options-more` and hidden per-tab drawers), paired with a compact 3-pillar **CPU / RAM / GPU** status strip and **Full Auto-Tune · Apex (CPU + RAM + GPU)** / **Restore All to Stock** primary buttons.
- **Live observer wiring & leak/hygiene fixes:** Wired live `hardware` + `system` telemetry observer into `AncillaService` so `FlightRecorder`, `Autopilot`, leak/livelock detection, and `diagnose pc` run live in the portable app; bounded closed `%LOCALAPPDATA%\DeusTaskManager\GPU\session_*` directory retention; pruned exited PIDs from `_touched`; removed duplicate broken `play_boot_roar` methods; fixed `r10CpuExpiryTimer` cleanup; synced `assets/voice_daemon.ps1` with idempotent writes.
- **Honest tuning boundaries & release verification:** Documented explicit `1.0 ms` kernel timer behavior and Windows-tunable vs. BIOS/UEFI boundaries (no BIOS/UEFI, XMP/EXPO, DRAM timing, BCLK, or voltage writes). Updated `tools/verify_controls.py` with `--help` support and clean ZIP-only verification when NSIS `makensis.exe` is omitted.

# BS Task Manager 0.13.6

## Boot intro & desktop experience
- Boot intro never burns unseen: splash holds while the window is unwatched, continues the paused timeline when watched again, and never re-fires after completion (regression cases 5-6).
- Reduced-motion hosts (embedded WebView2) get calm choreography: full jaw story (closed -> roar -> closed) without tremor/shake/flicker.
- Art direction: jaws start fully closed; orange mouth/cheek/scene glows removed; throat cavity art removed (open jaw reads clean).
- Native desktop window launcher (WebView2 host) replaces the browser app-window; launcher starts the local server fully detached so no console window can surface or kill the dashboard.
- hermes-plugin package added (loopback-only status/metrics/ancilla/launch tools).
- Boot-intro regression smoke test suite (motion, replay, skip, reduced motion, hidden-window, occlusion).

# BS Task Manager 0.13.5

- Performance fits four hardware plots across wide windows. Live lanes, queue depth, per-lane decode rates, requests and estimated hourly output share the existing local data sources. Taller windows also show lane context. Selecting an AI chart opens Work & Agents.
- Work & Agents puts live activity beside Token history. The standard chart heights and page width are capped. Expand still enlarges history on request.
- Tuner & Fans combines Ancilla, trial setup and manual controls in one collapsible console. A common cooling toolbar supports GPU, motherboard and paired requests. The GPU must confirm the target before the app requests a paired motherboard change.
- The editable GPU curve uses a 15-minute lease and individual fan readback. Quiet and custom curves are GPU-only. The supported ASUS adapter has Standard, Turbo and Full Speed. ASUS changes persist independently.
- GPU and board command paths were tested with simulations. Hardware-specific stability, live overclocking, voltage writes and a trained tuning model have not been qualified.

# BS Task Manager 0.13.4 local candidate

- Work & Agents now opens with a rolling 60-second line chart using the same renderer as Performance. Toggle individual metrics or switch to Lane lines for per-lane speeds. Retained Cards and Lane bars.
- Added combined history lines over all six time ranges. Gaps are left blank.
- Compacted the selected sensor plot and moved it above the readings for split-screen use. Read the optional CPU packet every second to stay within its existing freshness limit.
- Renamed the hardware page and navigation to PC-Z Specs.

# BS Task Manager 0.13.3 local candidate

- Promoted Services to the navigation rail. Added Users, Details and App history with local counters, session filtering, service-to-process links and an in-memory reset.
- Added Lane bars for measured speeds and Combined bars for four engine counters across six ranges. Old samples have no fabricated queue, lane or request data.
- Exposed the running build in the app and derived the Windows numeric version from the package version. Default to expanded navigation on desktop.
- No external analytics, changes to hardware policies or new background service.

# BS Task Manager 0.13.2 candidate

- Added an interactive output and decode speed chart to Work & Agents. Six ranges cover the latest hour through 90 days. Arrow keys, tap, hover and an expanded view support close inspection.
- Display daily Hermes output totals when available. Label estimates and distinguish gaps, observed zero and partial intervals. Both formats share deduplicated minute history while running.
- Show GPU power and available VRAM alongside live lanes. Show context use, output, time to first token and draft acceptance when supplied by the engine.
- Removed the unavailable science archive shortcut from the portable and installed dashboards.
- The hardware qualifications and limitations in 0.13.1 continue to apply. No tuning defaults have changed.

# BS Task Manager 0.13.1 candidate

- Added a Startup apps page to portable and installed builds. It lists user and computer Run entries, 32-bit machine entries, Startup folders and per-user packaged task records.
- The local interface changes approval flags for existing desktop items only. The app checks for concurrent changes and reads the result back. Unrecognized approval formats and packaged apps are delegated to Windows Settings. The Windows approval storage format is implementation-dependent.
- The page leaves command lines private. It cannot create, delete or launch startup programs. Login policies, services, scheduled tasks and boot drivers are outside its scope.
- The controller close path now waits for a final restoration receipt. Verify the actual driver state in the vendor utility if shutdown is unconfirmed.

## Windows verification for 0.13.1

Both unsigned packages were built from commit 7705c78. The tests ran on one Windows host with an RTX 4090. The 165 automated tests and offline browser checks passed. The ZIP and the installer extraction had identical 104-file payloads. Both loaded the seven required modules. The per-user installer passed clean installation, first launch, upgrade from 0.13.0 and uninstall with an unrelated file preserved.

| Feature | Observed in both packages | Still unverified |
| --- | --- | --- |
| Startup apps | Enabled and disabled an isolated desktop item in the UI and checked Windows after each change. Packaged tasks appeared alongside desktop entries. | Behavior across a real sign-out and other Windows builds |
| Ancilla | Local intent recognition and memory status queries | Physical microphone and recognition in a noisy room |
| NVIDIA fans | Set both fan targets to 100 percent, independently observed rising duty and restored both to automatic control | Other boards and sustained thermal testing |
| GPU tuning | Wrote and read back stock power and zero clock offsets. Short FP16, FP32 and FP64 CUDA checks passed. | Nonzero offsets, changed power limits, prolonged stability and performance gains |
| ASUS Fan Xpert | Reapplied the active Full Blast preset using the vendor helper and verified the same five stored full-duty curves | RPM response or changing to a different preset |

These checks ran with elevated access. Testing on a second clean machine, standard-user elevation and recovery from a real driver crash remain open. CPU voltage, memory voltage and memory timings remain outside the available write controls.

# BS Task Manager 0.13.0 candidate (historical)

## Hardware control

Both Windows formats use the same code for Ancilla, NVIDIA GPU controls, ASUS presets and the CPU and memory review. The frozen app can run the controller and CUDA trial worker without a separate Python or PyTorch installation. No personal profiles or vendor drivers are bundled.

| Capability | Evidence and remaining limits |
| --- | --- |
| Ancilla | Local classifier and memory questions exercised. Simulated voice transcripts cover questions, negation and explicit fan commands. A physical microphone test is pending. |
| NVIDIA | One Windows RTX 4090 host. Two GPU fan readbacks, power and clock ranges, competing controller detection and packaged broker startup. Device selection beyond one adapter tested with fixtures. |
| CUDA worker | Short FP16, FP32 and FP64 correctness checks on hardware. Full thermal sweeps, gains, sustained stability and physical clock, fan and power changes remain unverified. |
| ASUS Fan Xpert | Signed helper discovery and stored curve readback. Preset dispatch and failure paths tested with fixtures. Physical preset change and RPM verification pending. |
| CPU and memory | Windows policy controls and local hardware comparison. No direct CPU multiplier, CPU or DDR voltage, memory timing or firmware writes. A real memory change across reboot is pending. |
| Additional devices | No AMD or Intel GPU writes, generic motherboard fan writes or custom curve editor. A sensor alone does not establish write support. |
| Packaging | Unsigned candidate. Test the ZIP and installer separately. Clean second-host, standard-user Windows consent and post-crash recovery remain open. |

## Checks before distribution

Run the unit suite, offline browser checks and package verifier in the README. Verify the SHA-256 values against the exact release manifest. Exercise the real controls and rollback on a stable, supported host with other hardware controllers closed. Keep v0.12.4 for rollback. No user setting changes are required to run the automated checks.

[User guide](ANCILLA_AND_TUNER_GUIDE.md) · [NVIDIA device controls](https://docs.nvidia.com/deploy/nvml-api/group__nvmlDeviceCommands.html)
