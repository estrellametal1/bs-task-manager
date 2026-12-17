# BS Task Manager

**A zero-install, zero-cloud Windows hardware dashboard with a soul.**
BrainSlayer OS · DNAi Task Manager Suite · EMP Software (Estrella Metal Productions)

[![Portable](https://img.shields.io/badge/release-0.11.0%20portable-58d5ff)]()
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
  disks, network, GPU identity via NVIDIA NVML when present. Read-only by
  design; no fan curves, no driver installs, no scheduled helpers.
- **Ancilla v2 — local PC AI & hands-free voice.** Press `Ctrl+K` or the
  🎙️ VOICE button. A bundled Rust engine (`ancilla_engine/`) routes utterances
  on-CPU with a hard safety floor: negation-aware blocking
  (`BLOCKED_NEGATION`) and protected-process blocking
  (`BLOCKED_PROTECTED_PROCESS`) live in the service, not in the UI.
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

## Repository layout

| Path | Contents |
| --- | --- |
| `index.html`, `suite.css`, `suite.js`, `portable_ui.js` | Frontend (dashboard, splash rig, portable presentation layer) |
| `portable_backend/` | Loopback server, telemetry, hardware inventory, Ancilla v2 service |
| `ancilla_engine/` | Rust voice/PC-AI engine source (`Cargo.toml`, `src/main.rs`) |
| `assets/` | Die-cut skull ICO, combat roar WAV, ancilla model, voice daemon + disk inventory scripts |
| `build_release.py` | Pinned PyInstaller portable build (icon-baked EXE, ZIP, manifests) |
| `tests/` | Portable-compatible unit tests |
| `docs/images/` | Screenshots and proof renders |

## Build the portable release

Requirements: Windows x64, Python 3.12 (any distribution — the build venv is
isolated; the runtime ships inside the package), and network access once for
package install.

```bash
python -m venv .buildvenv
.buildvenv/Scripts/python -m pip install "pyinstaller==6.22.3" "pyinstaller-hooks-contrib==2026.10" psutil nvidia-ml-py
# Stage pinned inputs (name/source/sha256 manifest), then build:
.buildvenv/Scripts/python build_release.py --inputs BUILD_INPUTS.json --release ./release-out
```

Outputs land in `./release-out`: `BSTaskManager/BS Task Manager.exe` (die-cut
skull icon baked into the PE resource section), `BSTaskManager/_internal/`,
`BS-Task-Manager-<version>-Windows-x64-Portable.zip` (folder + `START_HERE.txt`)
and `RELEASE_MANIFEST.json` with exact SHA-256/byte listings for the ZIP, the
EXE and every bundled file. The build refuses owner-specific literals in
staged sources and refuses runtime/build state in the release folder.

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
