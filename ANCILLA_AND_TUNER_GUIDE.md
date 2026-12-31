# BS Task Manager 0.14.2 — Ancilla AI & Tuner Quick-Start Guide

**Local Windows x64 monitoring with optional GPU and motherboard controls.**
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

**RAM** tracks memory use over the last minute. **Wi-Fi** shows wireless traffic when Windows provides separate wireless counters. If the heading reads **Network · all adapters**, the totals include wired and virtual adapters too. The **Disk activity** pane groups your physical drives. Each graph shows one drive’s read and write rates over 60 seconds. Multiple letters on one graph share a physical drive.

In **Customize**, move **Disk activity** to place the entire pane. Under **Drives in Disk activity**, choose which drives appear and in what order. Select **Storage details** to open the full drive view.

Use **Hardware** for device details and **Cooling & 3D Rig** for sensors. The **GPU fans** shortcut now opens the cooling controls in both formats.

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

Open **Tuner & Fans** to access the **Tuning & overclocking** console. You can run **Full Auto-Tune · Apex (CPU + RAM + GPU)** or **Restore All to Stock** in one click, or switch between **Ancilla AI**, **Auto-tune**, **Manual GPU** and **CPU & RAM**. Select the open section again to collapse it. Ancilla provides local policy controls. It uses in-process Win32 APIs (`powrprof` for power plans, `winmm.timeBeginPeriod(1)` for the `1.0 ms` kernel timer on a dedicated thread, and `GetSystemCpuSetInformation` / EcoQoS for hybrid P/E-core steering) with zero PowerShell/powercfg subprocesses and `0 MiB VRAM`.

Scroll the page or use the section links to jump between **Ancilla** and **Profiles & Automatic Tuner**. After applying a stance or unified tune, check the **3-Pillar Status Strip (CPU · RAM · GPU)** and **Before → After** receipt to see which changes took effect.

### Single Consolidated Permissions & Options Bar

All tuning permissions and options sit in one always-visible bar inside **Tuner & Fans** (no hidden sub-drawers):

- **Enable GPU Controller** (`#gpu-enable`, shown directly in the bar whenever the controller can be enabled).
- **Allow GPU clock, power & fan controls** (`#gpu-risk`).
- **Allow >450 W Apex GPU power sweep up to 480 W** (`#apex-risk`).
- **Lock Manual GPU Settings** (`#ancilla-gpu-lock`) — prevents stance changes from altering manual GPU settings.
- **Run Workload Hygiene (RAM trim + background priority)** (`#ancilla-hygiene`).

### Full Auto-Tune · Apex (CPU + RAM + GPU) & Restore All to Stock

- **Full Auto-Tune · Apex (CPU + RAM + GPU):** Runs a single coordinated sequence without CPU/RAM tuning clobbering the GPU:
  1. Preflights GPU controller readiness, thermals (`< 65 °C`), VRAM headroom, competing controllers, and idle admission (tolerating harmless WDDM desktop compositor spikes while in `P8`/`P10`/`P12` idle clocks with low board power).
  2. Applies the **CPU Apex** Windows stance (`Ultimate Performance` / `High Performance`, `1.0 ms` kernel timer, P/E-core steering) and runs a read-only **RAM audit** (plus optional working-set hygiene).
  3. Prepares the GPU to Stock (`prepare_stock`) and runs the measured **Apex** CUDA sweep.
  4. Applies the verified winning candidate (`APPLIED_READBACK_VERIFIED`) or retains verified Stock if no consistent speedup is measured.
- **Restore All to Stock:** Cancels any active sweep, exits Autopilot, restores Windows CPU power plan, releases the `1.0 ms` kernel timer (`timeEndPeriod(1)`), restores steered PIDs, resets GPU power/clocks/fans to Stock with readback verification, and optionally resets compatible ASUS Fan Xpert presets.

### Base-State Stances

- **Apex · Low-Latency:** Switches to **Ultimate Performance** (falling back to High Performance / Balanced if unavailable on the PC) and sets the Windows kernel timer resolution to **`1.0 ms`** (`winmm.timeBeginPeriod(1)`) for gaming, 3D work, or low-latency responsiveness.
- **Balanced · Speed Shift:** Standard **Balanced** Windows power plan for everyday mixed workloads.
- **Cryo · Efficiency:** Switches to **Power Saver** (or Balanced fallback) for cool, quiet light use or idle periods.
- **Restore Baseline:** One-click revert to the exact Windows power scheme, kernel timer resolution, and per-PID affinity/EcoQoS state captured before your first modification. Timer resolution is also restored automatically when the app exits.

### Everyday use and hardware tuning

Select **Normal** under **Tuning & overclocking** to turn off Ancilla Autopilot and workload hygiene, release the timer request and restore Windows CPU settings saved during this session. Windows then manages scheduling. Check the restore receipt for any pending settings. GPU settings and fan curves have their own controls.

The portable ZIP and the installer use the same controller. Start at **Tuner & Fans**.

1. Select the NVIDIA adapter in **Manual GPU**. Check the device, live limits and temperature. Close any other fan or overclock controller before requesting a change.
2. Enable the GPU controller. Approve the Windows prompt if one appears. Enabling alone leaves settings untouched. The dashboard stays open while the controller monitors its own session.
3. Use **Cooling** to set a target. **Firmware Auto** releases the GPU fans to firmware and requests ASUS Standard for a paired change. **Quiet** is available for the GPU alone. **Turbo** runs the GPU curve for 15 minutes and requests ASUS Turbo when paired. **Full Blast** requests 100% GPU duty and ASUS Full Speed for the selected devices. The paired path waits for GPU readback before requesting ASUS. Check both receipts if one device fails. The board may retain its setting after the GPU returns to automatic.
   - Expand **GPU fan curve** for four temperature and duty points. The preview includes 80% at 74 °C. Adjacent points interpolate linearly. Applying a GPU curve starts a 15-minute session. Use Firmware Auto to release it early. At the thermal stop the controller attempts to return control to firmware.
   - The displayed duty is a target. Check the fans and temperatures separately. A competing GPU utility can block GPU changes. A successful request does not guarantee safe temperatures or stability.
4. For manual tuning, review the displayed driver and application limits, confirm the risk and apply. Check the readback receipt. A queued request has no verified effect yet. The **Stock** reset requests factory power, zero offsets and automatic cooling.
5. **Motherboard fans** uses an installed, signed ASUS FanProfile helper and FanStore curves. Configure Fan Xpert in Armoury Crate first. Regular, Turbo and Full Blast are vendor presets. The app reports saved curves separately from physical fan speed. A preset may persist after exit. Use ASUS software to recover a custom curve.
6. Try “Are my fans on Turbo?” for status. “Set ASUS fans to Turbo” is an explicit command. Direct GPU overclocking requires the dashboard. Voice recognition requires a supported Windows language and microphone.

**Automatic GPU profiles** require an idle, cool GPU and space for the workload. The worker runs from the app using the installed NVIDIA CUDA driver. Cancellation stops only the temporary trial. Check stock readback before considering a result.

- **Gaming** compares GPU core offsets of 0, +15, +30 and +45 MHz at factory power using synthetic FP32 work. Confirm actual game performance separately.
- **Math & Science** uses an FP64 test. The older Math and Science names dispatch to this combined profile.
- **AI Work → Apex OC** compares a stock baseline with three combinations of higher GPU core clocks and power limits. The controller shows the actual limits before requesting separate consent. It keeps GPU memory at stock, requests 100% GPU fan duty for all four levels and repeats the levels in three rotated rounds. A candidate must beat stock in each matched round and deliver at least 1% median speedup. Each phase must stay within 5% of stock for median and 90th-percentile latency. A higher ceiling alone does not guarantee a faster result.
- **AI Work → Efficiency** compares 100%, 95%, 90% and 85% of factory power at stock clocks. An eligible lower cap needs at least 3% less measured board power with at most 3% median and 5% p90 slowdown in both phases of every paired round.
- **AI Work baseline** is a separate manual preset. It restores factory power, stock clocks and automatic fans.

The worker compares every element of two synthetic matrix products against exactly representable reference values. AI Work uses FP16 inputs with FP32 accumulation. The timings describe these shapes only. They cannot predict token throughput, frame rate or long-term stability. Save work first. Accepting a measured setting takes a separate action. Driver, OS and power failures can defeat software recovery.

**Low Latency** is the Windows CPU policy also known as the Apex stance. Autopilot cannot start an overclock. **Lock Manual GPU Settings** protects the GPU from stance changes. CPU ratios, RAM profiles, drive firmware and disk write caching are outside these controls.

### Tuner Options (in the Permissions & Options Bar)

- **GPU Base State** shows the controller state. Keep **Lock Manual GPU Settings** checked to isolate manual adjustments. An accepted manual change re-engages the lock. Unlocking only permits linked presets after the controller is enabled.
- **Run Workload Hygiene (RAM trim + background priority)** *(unchecked by default)*: Optionally trims background working-set RAM and lowers background process priority classes alongside a stance or unified tune (tracked separately from base-state tuning).

### AI Autopilot (Opt-In Toggle, Off by Default)

When enabled, **AI Autopilot** evaluates telemetry every **4 seconds** with a **20-second hysteresis cooldown** to avoid rapid oscillation:

- **GPU utilization ≥ 55%** or a **foreground 3D / game / creative app** → **Apex**
- **Prolonged idle** (< 8% CPU and < 10% GPU for ≥ 60 s) → **Cryo**
- **Elevated thermals** (CPU ≥ 84 °C or GPU ≥ 80 °C while load < 30%) → **Balanced**

Autopilot uses workload signals to choose a Windows stance. When explicitly unlocked and enabled, the controller can also request the linked GPU preset. Autopilot does not initiate a GPU sweep.

### `0-FX BENCH` (Zero-Overhead Mode)

Toggling **`0-FX BENCH`** strips heavy UI effects/animations, pauses AI Autopilot, stops microphone capture, and unloads the local neural worker so monitoring adds near-zero overhead during benchmarks or gaming.

### Windows-Tunable vs. BIOS/UEFI Safety Boundaries

- **Windows-tunable (what BS Task Manager 0.13.7 controls):** Windows power plan (`Ultimate Performance` / `Balanced` / `Power Saver`), `1.0 ms` kernel timer (`winmm.timeBeginPeriod(1)`), hybrid P/E-core affinity and EcoQoS steering, background working-set RAM trim, NVML GPU power limit / clock offsets / fan targets (within driver & verified safety bounds), and compatible ASUS Fan Xpert presets.
- **BIOS/UEFI & firmware boundaries (never modified):** BS Task Manager never modifies Vcore / GPU / DRAM voltages, CPU ratios/multipliers, BCLK, DDR5 timings, XMP/EXPO profiles, > 100% factory TDP limits outside explicit Apex consent, or unattended synthetic stress sweeps. Memory frequency and XMP/EXPO changes require motherboard BIOS/UEFI setup.

---

## Part 3 — Portable Build Notes (Out-of-the-Box vs. Hardware-Dependent)

- **Works out of the box on any Windows x64 PC:** CPU/RAM/disk/network/process telemetry, Ancilla Command Deck & offline voice, Process X-Ray, Base-State stances (`Apex` / `Balanced` / `Cryo` / `Restore Baseline`), Workload Hygiene, opt-in AI Autopilot, `0-FX BENCH`, and Color Themes.
- **Hardware and host dependencies**
  - **Live NVIDIA GPU readback** requires an installed NVIDIA driver (NVML).
  - **CPU package temperatures** require an already-running LibreHardwareMonitor or OpenHardwareMonitor WMI provider.
  - **ASUS presets** require the vendor components above. Other board adapters, custom motherboard curve editing and AMD or Intel GPU writes remain unavailable.

## CPU and RAM comparison

Open **CPU & RAM** in the tuner. Wait for the board, BIOS and slot data. Save a baseline before changing modules. Compare after a restart using the same app data directory. A match covers reported fields only. The firmware values do not establish channel wiring, XMP compatibility, voltage at the die or memory stability. The last seven days of WHEA and unexpected restart counts are diagnostic context. Unknown counts remain unknown.

CPU ratio, CPU voltage, memory voltage, frequency, timings and XMP changes require a separately qualified vendor or firmware interface. This version does not program those settings. For a manual stock check, record existing firmware settings, select the board's CPU defaults and automatic memory settings, save, reboot and compare. Keep mixed kits separate during fault isolation. Use the board manual for a failed POST.

## Recovery

- Cancel active trials before closing. Use **Firmware Auto** or a deliberate **Stock** reset, then verify the live settings. **Normal** restores Windows policy independently.
- Choose **Settings → Exit this Task Manager** to stop the server. Closing a browser tab alone can leave it running. The controller attempts to restore session-owned offsets and power and release manual GPU fans when its parent exits.
- If recovery is uncertain, inspect the vendor utility before continuing. The local GPU session directory under %LOCALAPPDATA%\DeusTaskManager\GPU contains before snapshots and receipts. Keep its contents private. An interrupted session can require explicit stock reset. No saved overclock is replayed automatically.
- Keep the prior release available. Exit this version before switching back. Use a separate folder for portable versions. A program downgrade cannot undo a firmware setting.

## Startup apps

Use the sidebar to review sign-in entries. Choose **Disable** to prevent an existing desktop entry from starting at a future sign-in, or **Enable** to restore it. Computer-wide changes affect other users. Choose **Settings** for packaged apps. Select **Refresh** after making changes outside this app. A readback confirms the saved flag only. It cannot guarantee that a future login will run the app or that separate scheduled tasks will respect that flag.

## Checking the effect of a tuning change

Open **Work & Agents**. Record the GPU power, free VRAM, draft acceptance, lane count and remaining context. Switch **Token history** to **Speed** to inspect active averages and sampled peaks. Compare the same model, prompt, cache state and task before attributing a speed change to clocks. **Output** shows volume. Day totals can include other Hermes routes. Minute and hour estimates use live local samples only. Hatched gaps mean missing data.
