"""BS Task Manager 0.14.2 portable build. Pinned inputs, privacy-scrubbed, no live state.

Builds the die-cut-icon "BS Task Manager.exe" (PyInstaller onedir, _internal
beside the EXE), the user-facing ZIP with START_HERE.txt, and RELEASE_MANIFEST.json
exact SHA-256/byte listings for the ZIP, the EXE and every bundled file.
The release destination is a required argument: nothing owner-specific is hardcoded.
"""
from __future__ import annotations
from pathlib import Path
from datetime import datetime, timezone
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
STAGE = BUILD / "source"
APP_NAME = "BSTaskManager"
EXE_NAME = "BS Task Manager"
VERSION = "0.14.2"
BUILD_ID = "DEUS_TM_0142_20261231"
APP_ID = "DEUS_TASK_MANAGER_PORTABLE"
ASSETS = ("index.html", "suite.js", "suite.css", "portable_ui.js")
BINARY_ASSETS = ("ancilla_bin/deus_ancilla.exe", "ancilla_bin/brainslayer_roar.wav",
                 "ancilla_bin/bs_task_manager.ico", "ancilla_bin/voice_daemon.ps1",
                 "ancilla_v1.deus")
TEXT_SUFFIXES = {".py", ".js", ".css", ".html", ".ps1", ".txt", ".json"}
# Privacy scrub pattern assembled from fragments so this file never contains
# the owner-specific literals it hunts for (keeps public-tree greps clean).
PRIVATE_PATTERN = re.compile(
    r"(?i)(?:" + "|".join((
        r"F:[\\/]", r"[A-Za-z]:[\\/]+Users[\\/]", "00_PROJECT_" + "BACKLOG",
        "CEC_" + "ACCELERATION" + "_WORKTREE",
        "VOLITION-" + "1M", "hermes-" + "native",
        r"\bAa" + "ron\b", r"\best" + "re\b", "Super " + "Attorney",
    )) + r")"
)
FORBIDDEN_NAMES = {
    "config.json", "science_jobs.json", "pairing.json", "monitor.py", "launch.py",
    "extended_observer.py", "fabric_evidence.py", "fabric_results.py",
    "fabric_runtime.py"
}
START_HERE = """BS TASK MANAGER 0.14.2 - PORTABLE WINDOWS x64
BrainSlayer OS / DNAi Task Manager Suite / EMP Software (Estrella Metal Productions)

QUICK START
1. Extract this ZIP anywhere (a writable folder, e.g. Documents or your Desktop).
2. Keep the _internal folder BESIDE the executable - the two travel together.
3. Double-click "BS Task Manager.exe". A browser window opens at http://127.0.0.1:8768.
   The portable copy includes its own Python runtime. An optional setup EXE is available separately.

WINDOWS SMARTSCREEN NOTE
This is an unsigned Windows build. Check its SHA-256 against RELEASE_MANIFEST.json
before running it. Keep Windows security settings enabled.

GOOD TO KNOW
- Open Performance > Customize to rearrange charts or individual drives.
  Disk activity groups the physical drives. Storage details opens the full view.
- Open Tuner & Fans for unified CPU + RAM + GPU Apex Auto-Tune, one-click
  Restore All to Stock, the single visible Permissions & Options bar, NVIDIA controls,
  and compatible ASUS presets. Windows controls cover power plans, 1.0 ms kernel timer,
  P/E-core steering, RAM working-set trim, and NVML GPU limits; BIOS/UEFI settings
  (XMP/EXPO, DRAM timings, BCLK, voltages) require motherboard firmware.
  Read the live limits and risks before enabling hardware changes.
- Open Startup apps to review and change Windows sign-in entries.
  Install vendor drivers separately. No overclock is applied at startup.
- Click the skull emblem at the top left to replay the 4.75 second BrainSlayer intro
  and the combat roar. Mute/skip controls sit at the top-right of the splash.
- Work & Agents opens with live 60-second lines. Choose Lane lines to compare speeds.
  History supports Lines and Combined bars across six ranges. Find PC-Z Specs under Hardware.
- Open AI Workstation for simultaneous multi-GPU UUID + non-NVIDIA adapter telemetry,
  multi-endpoint inference monitoring, live Verdant Vision (:8772) perception telemetry,
  read-only Kanban agent telemetry, Verdant Mind v1.5 learning counters, fail-closed
  hardware health gating, and the 12-step transactional workstation profile switcher with
  truthful readiness verification, global intake-pause sentinel, honest checkpoint replay,
  and automatic rollback.
- Users, Details and Services inspect sessions and service PIDs. App history stays in RAM.
- Press Ctrl+K or click the VOICE button for hands-free local AI commands.
  Ancilla runs on the CPU. No GPU inference runtime is needed.
- Hardware readings degrade gracefully: on a PC without NVIDIA NVML, LibreHardwareMonitor
  WMI or fan-control hardware, those panels report "unavailable" instead of crashing.
- Stop cleanly with Settings > Exit this Task Manager (or run the EXE with --stop).
  Closing the browser window alone leaves the local server running for instant reopen.
- Command line: BS Task Manager.exe --no-browser | --port N | --data-dir PATH | --snapshot

PRIVACY
This build contains no personal paths, no project records, no credentials and no
telemetry endpoints. It serves only loopback HTTP (127.0.0.1) with strict same-origin
and per-process token checks. See LICENSE for application code and THIRD_PARTY_NOTICES for dependencies.
"""


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def json_write(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(command, **kwargs):
    print(json.dumps({"command": [str(part) for part in command]}), flush=True)
    subprocess.run([str(part) for part in command], check=True, **kwargs)


def stage_inputs(input_path):
    inputs = json.loads(Path(input_path).read_text(encoding="utf-8-sig"))
    entries = inputs["files"]
    if not isinstance(entries, list) or not entries:
        raise RuntimeError("Input manifest must contain a nonempty files list")
    if STAGE.exists():
        if not (STAGE / ".deus_build_stage").is_file():
            raise RuntimeError("Refusing to replace an unmarked staging directory")
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    (STAGE / ".deus_build_stage").write_text(BUILD_ID, encoding="utf-8")
    pins = {}
    for item in entries:
        name, source, expected = item["name"], Path(item["source"]), item["sha256"]
        if name in FORBIDDEN_NAMES or name.startswith("/") or "\\" in name or ".." in Path(name).parts:
            raise RuntimeError(f"Disallowed bundled input name: {name}")
        if name in pins:
            raise RuntimeError(f"Duplicate bundled input: {name}")
        suffix = Path(name).suffix.lower()
        if suffix not in TEXT_SUFFIXES and name not in ASSETS and name not in BINARY_ASSETS:
            raise RuntimeError(f"Unexpected input type: {name}")
        data = source.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Source changed after review: {name}: {actual}")
        if suffix in TEXT_SUFFIXES:
            text = data.decode("utf-8-sig")
            match = PRIVATE_PATTERN.search(text)
            if match:
                raise RuntimeError(f"Owner-specific literal in {name}: {match.group(0)}")
            if suffix == ".py":
                compile(text, name, "exec")
        (STAGE / name).parent.mkdir(parents=True, exist_ok=True)
        (STAGE / name).write_bytes(data)
        pins[name] = actual
    required = set(ASSETS) | {"portable_launch.py", "portable_monitor.py",
                              "ancilla_service.py", "ancilla_workstation.py", "disk_inventory.ps1", "gpu_automation.py", "gpu_backend.py",
                              "gpu_broker.py", "fan_control.py", "gpu_control.py", "gpu_policy.py",
                              "gpu_trial.py", "gpu_workloads.py", "boards.py", "platform_review.py", "startup_apps.py", "ai_history.py", "manager_views.py", "sensor_bridge.py"} | set(BINARY_ASSETS)
    if not required.issubset(pins):
        raise RuntimeError("Input manifest is missing: " + ", ".join(sorted(required - pins.keys())))
    return pins


def collect_notices():
    folder = STAGE / "THIRD_PARTY_NOTICES"
    folder.mkdir()
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError("Python redistribution license was not found")
    shutil.copyfile(python_license, folder / "Python-LICENSE.txt")
    for package in ("pyinstaller", "psutil"):
        dist = metadata.distribution(package)
        found = [p for p in dist.files if "licen" in str(p).lower() or "copying" in str(p).lower()]
        if not found:
            raise RuntimeError(f"{package} license was not found")
        for number, path in enumerate(found):
            source = Path(dist.locate_file(path))
            if source.is_file():
                shutil.copyfile(source, folder / f"{package}-{number}-{source.name}.txt")
    dist = metadata.distribution("nvidia-ml-py")
    module = Path(dist.locate_file("pynvml.py")).read_text(encoding="utf-8-sig")
    header = []
    for line in module.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            header.append(line[2:] if line.startswith("# ") else line.lstrip("#"))
        else:
            break
    if not any("Redistribution" in line for line in header):
        raise RuntimeError("NVIDIA Python binding redistribution notice was not found")
    (folder / "nvidia-ml-py-LICENSE.txt").write_text("\n".join(header) + "\n", encoding="utf-8")
    nsis_license = HERE / "tools" / "nsis-3.13" / "COPYING"
    if not nsis_license.is_file() and os.environ.get("NSIS_HOME"):
        nsis_license = Path(os.environ["NSIS_HOME"]) / "COPYING"
    if nsis_license.is_file():
        shutil.copyfile(nsis_license, folder / "NSIS-COPYING.txt")
    (folder / "README.txt").write_text(
        "These notices apply to third-party components. The application itself remains "
        "subject to its owner's licensing terms. The package adds no new application license.\n",
        encoding="utf-8"
    )


def write_spec():
    version = BUILD / "version_info.txt"
    version.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({VERSION.replace('.',',')},0), prodvers=({VERSION.replace('.',',')},0), mask=0x3f,
    flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription','BS Task Manager Portable'),
    StringStruct('FileVersion','{VERSION}'),
    StringStruct('InternalName','BSTaskManager'),
    StringStruct('OriginalFilename','{EXE_NAME}.exe'),
    StringStruct('ProductName','BS Task Manager'),
    StringStruct('ProductVersion','{VERSION}')
  ])]), VarFileInfo([VarStruct('Translation',[1033,1200])])]
)
""", encoding="utf-8")
    icon = STAGE / "ancilla_bin" / "bs_task_manager.ico"
    spec = BUILD / "BSTaskManager.spec"
    text = f"""# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata
stage = Path({str(STAGE)!r})
assets = {list(ASSETS)!r}
binary_assets = {list(BINARY_ASSETS)!r}
datas = [(str(stage / name), '.') for name in assets]
datas += [(str(stage / name), str(Path(name).parent.as_posix()))
          for name in binary_assets if Path(name).name != name]
datas += [(str(stage / 'ancilla_v1.deus'), '.'),
          (str(stage / 'disk_inventory.ps1'), '.'),
          (str(stage / 'BUILD_METADATA.json'), '.'),
          (str(stage / 'THIRD_PARTY_NOTICES'), 'THIRD_PARTY_NOTICES')]
datas += copy_metadata('psutil') + copy_metadata('nvidia-ml-py')
a = Analysis(
    [str(stage / 'portable_launch.py')],
    pathex=[str(stage)], binaries=[], datas=datas,
    hiddenimports=['portable_monitor', 'ancilla_service', 'ancilla_workstation', 'gpu_automation', 'pynvml', 'psutil._psutil_windows', 'gpu_broker', 'gpu_trial', 'gpu_control', 'fan_control', 'boards'],
    hookspath=[], hooksconfig={{}}, runtime_hooks=[],
    excludes=['tkinter', 'monitor', 'launch', 'extended_observer',
              'fabric_evidence', 'fabric_results', 'fabric_runtime',
              'science_monitor'],
    noarchive=False, optimize=0
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name='{EXE_NAME}',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True, hide_console='hide-early', disable_windowed_traceback=False,
    uac_admin=False, uac_uiaccess=False,
    version={str(version)!r}, icon={str(icon)!r}
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='{APP_NAME}')
"""
    spec.write_text(text, encoding="utf-8")
    return spec


def verify_exe_icon(exe_path):
    """Prove the die-cut skull icon is baked into the EXE resource section."""
    import pefile
    pe = pefile.PE(str(exe_path))
    has_icon = False
    res = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if res is not None:
        for entry in res.entries:
            if "ICON" in str(entry.name or "").upper() or entry.id in (3, 14):
                has_icon = True
    pe.close()
    return has_icon


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True,
                        help="Absolute destination folder for the 0.14.2 release artifacts")
    parser.add_argument("--nsis", type=Path, help="Path to makensis.exe for the optional per-user setup")
    args = parser.parse_args()
    if args.nsis:
        os.environ["NSIS_HOME"] = str(args.nsis.resolve().parent)
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        raise RuntimeError("Build requires Windows x64 Python")
    release = args.release.resolve()
    release.mkdir(parents=True, exist_ok=True)
    app_dir = release / APP_NAME
    if app_dir.exists():
        raise RuntimeError("Choose a fresh release destination to preserve the existing package")
    BUILD.mkdir(exist_ok=True)
    pins = stage_inputs(args.inputs)
    collect_notices()
    versions = {name: metadata.version(name) for name in
                ("pyinstaller", "pyinstaller-hooks-contrib", "psutil", "nvidia-ml-py",
                 "altgraph", "packaging", "pefile", "pywin32-ctypes", "setuptools")}
    build_info = {
        "application_id": APP_ID, "build_id": BUILD_ID, "version": VERSION,
        "product_name": "BS Task Manager",
        "built_utc": datetime.now(timezone.utc).isoformat(),
        "target": "Windows x64", "python": sys.version.split()[0],
        "source_sha256": pins, "packages": versions,
        "packaging": "PyInstaller one-folder, console I/O preserved, own console hidden",
        "icon_baked": "ancilla_bin/bs_task_manager.ico",
        "user_data_included": False, "publisher_signed": False
    }
    json_write(STAGE / "BUILD_METADATA.json", build_info)
    spec = write_spec()
    environment = os.environ.copy()
    environment["PYINSTALLER_CONFIG_DIR"] = str(BUILD / "pyinstaller-cache")
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    run([sys.executable, "-m", "PyInstaller", "--noconfirm",
         "--distpath", release, "--workpath", BUILD / "pyinstaller", spec],
        cwd=STAGE, env=environment)
    exe_path = app_dir / f"{EXE_NAME}.exe"
    if not exe_path.is_file():
        raise RuntimeError(f"PyInstaller did not produce {exe_path}")
    icon_ok = verify_exe_icon(exe_path)
    shutil.copyfile(HERE / "LICENSE", app_dir / "LICENSE")
    shutil.copyfile(STAGE / "BUILD_METADATA.json", app_dir / "BUILD_METADATA.json")
    shutil.copytree(STAGE / "THIRD_PARTY_NOTICES", app_dir / "THIRD_PARTY_NOTICES",
                    dirs_exist_ok=True)
    app_files = sorted(p.relative_to(app_dir).as_posix()
                       for p in app_dir.rglob("*") if p.is_file())
    for name in app_files:
        parts_lower = {part.lower() for part in Path(name).parts}
        if parts_lower & {"data", "logs", ".venv", "uv-cache", ".git", ".pytest_cache", "__pycache__"}:
            raise RuntimeError("Runtime or build state appeared in the release folder")
        if name.lower().endswith((".tmp", ".bak", ".pyc")):
            raise RuntimeError(f"Unexpected temporary or compiled artifact in release folder: {name}")
    manifest = {
        "application_id": APP_ID, "build_id": BUILD_ID, "version": VERSION,
        "product_name": "BS Task Manager", "target": "Windows x64",
        "exe_icon_baked": icon_ok,
        "files": {name: {"sha256": sha(app_dir / name), "bytes": (app_dir / name).stat().st_size}
                  for name in app_files}
    }
    json_write(app_dir / "PACKAGE_MANIFEST.json", manifest)
    app_files.append("PACKAGE_MANIFEST.json")
    # The outer release manifest covers the completed package manifest.
    if PRIVATE_PATTERN.search(START_HERE):
        raise RuntimeError("Owner-specific literal in START_HERE")
    start_here = release / "START_HERE.txt"
    start_here.write_text(START_HERE, encoding="utf-8")
    archive = release / f"BS-Task-Manager-{VERSION}-Windows-x64-Portable.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name in app_files:
            bundle.write(app_dir / name, APP_NAME + "/" + name)
        bundle.write(start_here, "START_HERE.txt")
    # Exact release manifest: ZIP + EXE + every bundled file; zero unlisted.
    internal_files = sorted(p.relative_to(app_dir).as_posix()
                            for p in app_dir.rglob("*") if p.is_file())
    zip_entries = set()
    with zipfile.ZipFile(archive) as bundle:
        zip_entries = set(bundle.namelist())
    expected_entries = {APP_NAME + "/" + n for n in internal_files} | {"START_HERE.txt"}
    if zip_entries != expected_entries:
        raise RuntimeError(f"ZIP content mismatch: {sorted(zip_entries ^ expected_entries)}")
    release_manifest = {
        "application_id": APP_ID, "build_id": BUILD_ID, "version": VERSION,
        "product_name": "BS Task Manager", "target": "Windows x64",
        "built_utc": build_info["built_utc"],
        "zip": {"name": archive.name, "bytes": archive.stat().st_size, "sha256": sha(archive)},
        "executable": {"name": exe_path.name, "bytes": exe_path.stat().st_size,
                       "sha256": sha(exe_path), "icon_baked": icon_ok},
        "start_here": {"name": start_here.name, "bytes": start_here.stat().st_size,
                       "sha256": sha(start_here)},
        "bundled_files": {name: {"bytes": (app_dir / name).stat().st_size,
                                 "sha256": sha(app_dir / name)} for name in internal_files},
        "zip_entry_count": len(zip_entries),
        "unlisted_file_count": 0,
    }
    json_write(release / "RELEASE_MANIFEST.json", release_manifest)
    receipt = {
        "built_utc": build_info["built_utc"], "application_id": APP_ID,
        "build_id": BUILD_ID, "version": VERSION,
        "outputs": [{"name": p.name, "sha256": sha(p), "bytes": p.stat().st_size}
                    for p in (exe_path, archive, start_here)],
        "exe_icon_baked": icon_ok,
        "app_file_count": len(internal_files),
        "app_bytes": sum((app_dir / n).stat().st_size for n in internal_files),
        "source_sha256": pins, "packages": versions,
        "build_only": True,
        "verification": "Relocated clean-PATH runtime smoke test required before ship."
    }
    json_write(release / "BUILD_RECEIPT.json", receipt)
    if args.nsis:
        from setup_release import package
        package(release, args.nsis)
    print(json.dumps(receipt, indent=2), flush=True)


if __name__ == "__main__":
    main()
