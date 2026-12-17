# BS Task Manager

**A zero-install, zero-cloud Windows hardware dashboard with a soul.**
BrainSlayer OS · DNAi Task Manager Suite · EMP Software (Estrella Metal Productions)

[![Portable](https://img.shields.io/badge/release-0.12.0%20portable-58d5ff)]()
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-ff5533)]()
[![GPU VRAM](https://img.shields.io/badge/GPU%20VRAM-0%20MiB%20policy-ffd479)]()
[![License](https://img.shields.io/badge/license-MIT-a9b5c5)](LICENSE)

Extract the ZIP, double-click `BS Task Manager.exe`, and a live hardware
dashboard opens at `http://127.0.0.1:8768` — no Python, no installer, no
admin rights, no network calls, and **zero GPU VRAM usage**. Every reading
comes from Windows counters and locally bundled tools; every AI feature runs
on your CPU.

![Dual-jaw proof render](docs/images/bs_dual_jaw_proof.png)

![Die-cut skull icon preview](docs/images/bs_icon_preview.png)

---

## What you get

- **Live hardware telemetry** — CPU (per-core + active), RAM, processes,
  disks, network, and GPU identity via NVIDIA NVML when present. Zero driver
  installs and zero scheduled helpers.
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
- **Tuner (`Tuner & Fans` tab):** Apply **Apex · Low-Latency**, **Balanced · Speed Shift**, or **Cryo · Efficiency** stances with live **Before → After** receipts and 1-click **Restore Baseline**. Keep **Lock Manual GPU Settings** checked to protect manual GPU clocks, optionally pair with **Workload Hygiene**, toggle opt-in **AI Autopilot** (4 s cadence, 20 s cooldown), or click **`0-FX BENCH`** to pause effects, voice, and Autopilot for minimal overhead.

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
```

## Windows SmartScreen note

This is an unsigned free indie open-source release. On first launch Windows
may show *"Windows protected your PC"*. That is expected: click **More info**
then **Run anyway**. The EXE is not publisher-signed; verify your copy against
the SHA-256 in `RELEASE_MANIFEST.json` if you want extra assurance.

## License

MIT — Copyright (c) 2024–2026 Estrella Metal Productions Software (EMP Software).
See [LICENSE](LICENSE).
