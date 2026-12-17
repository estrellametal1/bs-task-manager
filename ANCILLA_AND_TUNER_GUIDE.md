# BS Task Manager 0.12.2 — Ancilla AI & Tuner Quick-Start Guide

**Zero-install, zero-cloud, 0 MiB GPU VRAM Windows hardware dashboard.**  
BrainSlayer OS · DNAi Task Manager Suite · EMP Software (Estrella Metal Productions)

---

## Quick Launch & Basic Controls

1. Extract the portable ZIP (or run the installed shortcut) and launch **`BS Task Manager.exe`**.
   - Keeping the `_internal` folder beside `BS Task Manager.exe` is required for portable runs.
   - If Windows SmartScreen displays *"Windows protected your PC"* (expected for an unsigned indie release), click **More info** → **Run anyway**.
2. The dashboard opens automatically at **`http://127.0.0.1:8768`**.
3. **Replay the BrainSlayer Eclipse intro:** Click the **skull emblem** in the top bar anytime to replay the 4.75-second articulated intro and roar.
4. **Clean exit:** Open **Settings → Exit this Task Manager**, or run `"BS Task Manager.exe" --stop` from a terminal.

---

## Arrange your Performance charts

1. Open **Performance** and select **Customize**. Check the charts you want to see and clear the ones you want to hide.
2. Use **↑** and **↓** beside a chart to move it. Choose **Save layout** to apply the changes. The dashboard saves the layout in this browser when local storage is available.
3. To restore all charts in the original order, choose **Reset layout**, then **Save layout**. **Cancel** discards pending changes.

**RAM** tracks memory use over the last minute. **Wi-Fi** shows wireless traffic when Windows provides separate wireless counters. If the heading reads **Network · all adapters**, the totals include wired and virtual adapters too. Each **Disk** chart shows read and write rates for one physical drive. Drive letters on the same chart share that drive.

## Read local AI activity

**Work & Agents** groups local AI processes. A running process can be idle. When a local Hermes sampler supplies live inference data, inspect the lanes to see which ones are processing requests.

**AI Evidence** keeps up to 120 recent samples in this browser. Use the history to review activity over time. It excludes prompts and generated replies, so it cannot establish what an agent produced or whether a task succeeded.

---

## Part 1 — Operating Ancilla AI (Local CPU PC Manager & Hands-Free Voice)

Ancilla runs **100% locally on your CPU** (`0 MiB GPU VRAM`, zero cloud calls, zero clicks required to execute).

### Opening the Command Deck & Voice

- **Command Deck (`Ctrl+K` or `⚡ ANCILLA`):** Opens the Tactical Command Deck (`Esc` closes). Type any command and press **`Enter`** to execute immediately on this PC — no extra confirmation popup.
- **Hands-Free Voice (`🎙️ VOICE`):** Click once in the top bar to toggle the offline Windows speech engine (`System.Speech.Recognition`). Inside the Command Deck, choose your voice mode:
  - **Direct · no wake word** *(default)* — speak commands straight away.
  - **Wake word · "Ancilla"** — prefix commands with **`"Ancilla"`**, **`"Hey Ancilla"`**, **`"Deus"`**, **`"Brain Slayer"`**, or **`"BS"`**.

### Check free memory

Ask **How much memory is free?** for available RAM, or **How much VRAM is free?** for graphics memory. Both questions only read counters. Use **Trim Background RAM** when you actually want Ancilla to reclaim memory.

### 9 One-Click Tactical Chips (inside the Command Deck)

| Chip | What it does |
| --- | --- |
| **Kill Frozen Apps** | Terminates hung / "Not Responding" application windows (`IsHungAppWindow`). |
| **Scan Frozen** | Checks for hung windows without closing them. |
| **Trim Background RAM** | Reclaims idle working-set memory (`K32EmptyWorkingSet`) from background apps. |
| **PC Sitrep** | Live diagnostic summary of CPU, RAM, GPU, thermals, and bottlenecks. |
| **Restart Explorer** | Restarts `explorer.exe` to recover a frozen taskbar or desktop shell. |
| **Why Did It Stutter?** | Reads the 60-second flight recorder to explain recent hitches or lag spikes. |
| **Leak & Livelock Scan** | Flags steady memory leaks (≥ +96 MiB over ≥ 6 consecutive rises) and silent CPU spin/livelocks (≥ 85% of a core for ≥ 30 s with < 16 KiB/s I/O). |
| **Apex Stance** | Applies the low-latency **Apex** base-state performance stance. |
| **Restore Baseline** | Reverts all base-state tuning back to your original pre-tuning snapshot. |

### Voice & Typed Command Examples

- **Diagnostics & Forensics:**
  - `diagnose pc`, `status report`, `system health check`, `bottleneck report`
  - `what is eating my ram`, `what is using my gpu`
  - `why did my pc just stutter`, `explain the last stutter`, `flight recorder report`
  - `check for memory leaks`, `scan for leaks and livelocks`, `anomaly report`
- **Process Control & X-Ray:**
  - `kill frozen apps`, `scan for stuck windows`, `trim working sets`, `restart explorer`
  - `kill <app>`, `close <app>`, `terminate <app>`
  - `throttle <app>`, `boost <app> priority`, `filter processes by <app>`
  - `xray <app>`, `inspect <app>`, `is <app> safe to kill`
  - **Processes Tab Row Buttons:** Every row has **X-Ray**, **End**, and **Trim** buttons. **X-Ray** is strictly read-only and works even on protected Windows processes to show publisher, file description, executable path, parent PID, sockets/listening ports, affinity/EcoQoS, plain-English role, and kill impact.
- **Tuner, Autopilot & Zero-Overhead Mode:**
  - `set stance to apex` / `low latency gaming stance`
  - `balanced base state`
  - `cryo efficiency stance` / `cool and quiet stance`
  - `restore baseline` / `undo base state changes`
  - `enable autopilot` / `disable autopilot`
  - `enable zero overhead mode` / `turn off bench mode`
- **Navigation, Themes, Lighting & Alerts:**
  - `go to performance`, `show processes`, `sort processes by memory` / `cpu`, `open specs`, `open sensors`, `open tuner`, `open lighting studio`, `open settings`
  - `switch theme to brainslayer` *(also `cybermetal`, `cryocore`, `hellforge`, `synthwave`, `thermalsync`)*
  - `make the rig crimson`, `set gpu lights emerald`, `set lighting to thermal overdrive`, `change lighting effect to thrash pulse`
  - `show all logical processors`, `switch cpu graph to overall`, `toggle 3d rig`, `collapse sidebar`
  - `export sensors to csv`, `alert me if cpu temp hits 85`, `set alert gpu above 80`

### Service-Enforced Safety Floor

- **`BLOCKED_NEGATION`:** Any negative phrasing (such as `"don't kill notepad"` or `"never close chrome"`) is always refused instead of executed.
- **`BLOCKED_PROTECTED_PROCESS`:** Core Windows and self-protection processes (`system`, `lsass`, `csrss`, `smss`, `wininit`, `winlogon`, `services`, `svchost`, `dwm`, `deus_ancilla`, etc.) are permanently blocked from termination.

---

## Part 2 — Operating the Tuner (`Tuner & Fans` Tab)

Open **Tuner & Fans** to access the **⚡ Ancilla Base-State & AI Auto-Tuner**. It uses in-process Win32 APIs (`powrprof` for power plans, `ntdll`/`winmm` for kernel timer resolution on a dedicated thread, and `GetSystemCpuSetInformation` / EcoQoS for hybrid P/E-core steering) with zero PowerShell/powercfg subprocesses and `0 MiB VRAM`.

Scroll the page or use the section links to jump between **Ancilla** and **Profiles & Automatic Tuner**. After applying a stance, check the **Before → After** receipt to see which changes took effect.

### Base-State Stances

- **Apex · Low-Latency:** Switches to **Ultimate Performance** (falling back to High Performance / Balanced if unavailable on the PC) and tightens kernel timer resolution for gaming, 3D work, or low-latency responsiveness.
- **Balanced · Speed Shift:** Standard **Balanced** Windows power plan for everyday mixed workloads.
- **Cryo · Efficiency:** Switches to **Power Saver** (or Balanced fallback) for cool, quiet light use or idle periods.
- **Restore Baseline:** One-click revert to the exact Windows power scheme, kernel timer resolution, and per-PID affinity/EcoQoS state captured before your first modification. Timer resolution is also restored automatically when the app exits.

### Measured GPU tuning in installations with a local controller

The public ZIP and installer provide GPU monitoring only. If the separate controller is installed, open **Profiles & Automatic Tuner** and choose **Gaming**, **Math & Science** (FP64), or **AI Work**. Previous Math and Science selections use the same FP64 workload.

**AI Work** has two distinct controls. The manual preset sets stock clocks, automatic fans and a 90% power ceiling. The measured tuner compares 100%, 95%, 90% and 85% of factory power over three rounds. It checks synthetic FP16 prompt processing and decoding against FP64 reference samples. It recommends a lower cap only if measured board power drops by at least 3% and both phases stay within the timing limits in every paired round (median +3%, 90th percentile +5%). Actual model throughput depends on the workload.

Close competing tuners, unload resident models and start from stock. The test restores stock settings and checks the result. Applying a measured candidate requires a separate action. **Lock Manual GPU Settings** protects against automatic changes by Ancilla stances and Autopilot. Explicit controller commands are separate.

### Tuner Options

- **GPU Base State** shows **Monitor only** in both the portable ZIP and the installer. These builds can show GPU readings, but they omit GPU and fan controls, including **Lock Manual GPU Settings**. Applying a stance leaves GPU clocks, power limits and fan curves unchanged.
- **Run Workload Hygiene with stance** *(unchecked by default)*: Optionally trims background working-set RAM and lowers background process priority classes alongside a stance change (tracked separately from base-state tuning).

### AI Autopilot (Opt-In Toggle, Off by Default)

When enabled, **AI Autopilot** evaluates telemetry every **4 seconds** with a **20-second hysteresis cooldown** to avoid rapid oscillation:

- **GPU utilization ≥ 55%** or a **foreground 3D / game / creative app** → **Apex**
- **Prolonged idle** (< 8% CPU and < 10% GPU for ≥ 60 s) → **Cryo**
- **Elevated thermals** (CPU ≥ 84 °C or GPU ≥ 80 °C while load < 30%) → **Balanced**

Autopilot can use GPU activity to choose a Windows CPU profile. Both public builds leave GPU and fan settings unchanged.

### `0-FX BENCH` (Zero-Overhead Mode)

Toggling **`0-FX BENCH`** strips heavy UI effects/animations, pauses AI Autopilot, stops microphone capture, and unloads the local neural worker so monitoring adds near-zero overhead during benchmarks or gaming.

### Non-Tuned Safety Boundaries

BS Task Manager never modifies Vcore / voltages, BIOS multipliers, DDR5 timings, > 100% factory TDP limits, or unattended synthetic stress sweeps.

---

## Part 3 — Portable Build Notes (Out-of-the-Box vs. Hardware-Dependent)

- **Works out of the box on any Windows x64 PC:** CPU/RAM/disk/network/process telemetry, Ancilla Command Deck & offline voice, Process X-Ray, Base-State stances (`Apex` / `Balanced` / `Cryo` / `Restore Baseline`), Workload Hygiene, opt-in AI Autopilot, `0-FX BENCH`, and Color Themes.
- **Hardware- or host-dependent (read-only / optional in portable mode):**
  - **Live NVIDIA GPU readback** requires an installed NVIDIA driver (NVML).
  - **CPU package temperatures** require an already-running LibreHardwareMonitor or OpenHardwareMonitor WMI provider.
  - **Motherboard fan-curve writes and direct GPU hardware controls** are not bundled in the standalone portable copy because it installs no kernel drivers or scheduled helpers.
