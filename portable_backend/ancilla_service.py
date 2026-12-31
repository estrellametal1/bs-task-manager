"""Deus Ancilla Local Tiny-AI & Hands-Free Voice PC Manager (MIT / Apache-2.0).

Clean-room CPU-only PC management & voice execution service:
- Zero-copy `.deus` neural router bridge (`deus_ancilla.exe --serve ancilla_v1.deus`, 0 MiB GPU VRAM)
- Real Win32 `IsHungAppWindow` frozen/unresponsive window scanner & terminator
- Win32 `K32EmptyWorkingSet` background RAM trimmer, process killer, priority tuner & Explorer restarter
- Zero-hallucination live PC bottleneck / thermal / VRAM diagnostic sitrep
- 100% offline Windows `System.Speech.Recognition` hands-free voice daemon (zero clicks to approve)
- Hardcoded OS-critical + Deus self + CEC science-worker protection floor

Ancilla v2 additions (base-state tuning, explicitly separate from workload hygiene):
- Base-state stance engine (apex/balanced/cryo): powrprof power schemes, ntdll
  NtQueryTimerResolution + winmm timeBeginPeriod/timeEndPeriod owned by ONE dedicated
  thread, hybrid P/E-core topology via GetSystemCpuSetInformation, SetProcessAffinityMask
  + SetProcessInformation EcoQoS steering — ALL in-process Win32 FFI. Zero
  powershell.exe / powercfg.exe / wmic subprocesses anywhere. 0 MiB GPU VRAM.
- Exact 1-click/1-voice Restore Baseline: user baseline snapshotted once before first
  modification; per-PID original affinity/EcoQoS/priority captured before any steering;
  clean timer-resolution teardown in stop().
- GPU broker linkage ONLY when 'Lock Manual GPU Settings' is unchecked AND the controller
  is already active/ready (preset requests only — never the 12-trial 450W sweep).
- Opt-in workload autopilot: 4s evaluation cadence, >=20s hysteresis cooldown,
  paused instantly in 0-FX BENCH mode; manual GPU lock preserved while enabled.
- 60-second flight recorder piggybacking on observer.snapshot() at 2.0s cadence:
  monotonic memory-leak (>=+96 MiB over >=6 rises), silent-livelock/spin detection
  (>=0.85*(100/logical_cpus)% CPU >=30s with <16 KiB/s I/O, science workers excluded),
  hitch forensics — no extra background process_iter loops (~0.15-0.25 ms/sec budget).
- On-demand Process X-Ray (<10 ms class): live psutil + version.dll CompanyName/
  FileDescription + curated 60-entry knowledge map; never a fleet-wide Authenticode scan.
"""
from __future__ import annotations

import collections
import ctypes
from ctypes import wintypes
import datetime as dt
import functools
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
from typing import Any

import psutil
from gpu_broker import competing_controller
from gpu_policy import apex_for_probe
from gpu_workloads import APEX, OWNER_WORKLOADS, canonical_profile, idle_for_sweep, is_idle_utilization

if os.name == "nt":
    import winsound
else:
    winsound = None  # type: ignore[assignment]

HERE = Path(__file__).resolve().parent
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

PROTECTED_PROCESS_STEMS = frozenset({
    "system", "registry", "idle", "smss", "csrss", "wininit", "services", "lsass",
    "lsm", "winlogon", "svchost", "dwm", "fontdrvhost", "sihost", "taskhostw",
    "spoolsv", "audiodg", "wudfhost", "msmpeng", "nissrv", "securityhealthservice",
    "memory compression", "vmmem", "vmmemwsl", "searchindexer", "ctfmon",
    "runtimebroker", "applicationframehost", "shellexperiencehost",
    "startmenuexperiencehost", "textinputhost", "dllhost", "conhost",
    "WmiPrvSE".lower(), "deustaskmanager", "deussensorhelper", "deus_ancilla",
})

APP_ALIASES = {
    "edge": "msedge",
    "microsoft edge": "msedge",
    "calculator": "calculatorapp",
    "calc": "calculatorapp",
    "vscode": "code",
    "vs code": "code",
    "terminal": "windowsterminal",
    "obs": "obs64",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "word": "winword",
}


# ---- Win32 Hung Window & Working-Set FFI ----
if os.name == "nt":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsHungAppWindow.argtypes = [wintypes.HWND]
    user32.IsHungAppWindow.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_SET_QUOTA = 0x0100
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    _empty_ws = getattr(kernel32, "K32EmptyWorkingSet", None) or getattr(psapi, "EmptyWorkingSet", None)
    if _empty_ws is not None:
        _empty_ws.argtypes = [wintypes.HANDLE]
        _empty_ws.restype = wintypes.BOOL
else:
    _empty_ws = None


def _utc_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _stem(name: str) -> str:
    s = (name or "").strip().lower()
    if s.endswith(".exe"):
        s = s[:-4]
    return s


def _empty_process_working_set(pid: int) -> bool:
    if os.name != "nt" or _empty_ws is None or pid <= 4:
        return False
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SET_QUOTA, False, int(pid))
    if not handle:
        return False
    try:
        return bool(_empty_ws(handle))
    finally:
        kernel32.CloseHandle(handle)


_WAKE_PREFIX_RE = re.compile(
    r"^(?:(?:hey|yo|ok|okay)\s+)?"
    r"(?:(?:brain\s+slayer|brainslayer)\s+task\s+manager|bs\s+task\s+manager|brain\s+slayer|brainslayer|bs)"
    r"[\s,:;-]+(?=\S)",
    re.IGNORECASE,
)


# An older or stale neural worker can label a capacity question as a trim.
# This independent gate applies to natural language only, never button actions.
_TRIM_REQUEST = re.compile(
    r"(?:(?:can|could|would|will) you )?(?:please )?"
    r"(?:trim|clean|reclaim|purge|flush|optimize|reduce|free) "
    r"(?:(?:up|the|my|some|all|idle|background|app|system) )*"
    r"(?:ram|memory|working sets?)(?: usage)?(?: (?:please|now))*"
)


def _explicit_trim_request(text: str) -> bool:
    text = _WAKE_PREFIX_RE.sub("", text.strip(), count=1)
    words = re.findall(r"[a-z0-9_-]+", text.lower().replace("'", "").replace("’", ""))
    if words and words[0] in {"hey", "yo", "ok", "okay"}:
        words.pop(0)
    if words and words[0] in {"ancilla", "deus", "computer"}:
        words.pop(0)
    if "free" in words and not {"up", "please", "you", "now"}.intersection(words):
        return False
    if "usage" in words and "reduce" not in words:
        return False
    return _TRIM_REQUEST.fullmatch(" ".join(words)) is not None


def resolve_roar_wav(base_dir: Path = HERE) -> Path | None:
    """Locate the BrainSlayer boot combat roar WAV in ancilla_bin/ or root."""
    for candidate in (base_dir / "ancilla_bin" / "brainslayer_roar.wav", base_dir / "brainslayer_roar.wav"):
        try:
            if candidate.is_file() and candidate.stat().st_size > 44:
                return candidate
        except OSError:
            continue
    return None


class AncillaEngineWorker:
    """Thread-safe persistent JSONL bridge to `deus_ancilla.exe --serve ancilla_v1.deus`."""

    def __init__(self, exe_path: Path, model_path: Path):
        self.exe_path = exe_path
        self.model_path = model_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    @property
    def available(self) -> bool:
        return self.exe_path.is_file() and self.model_path.is_file()

    @property
    def loaded(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _ensure_started_locked(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self.available:
            raise RuntimeError("Ancilla neural engine binary or .deus model file is missing")
        self._proc = subprocess.Popen(
            [str(self.exe_path), "--serve", str(self.model_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )
        return self._proc

    def route(self, utterance: str) -> dict[str, Any]:
        clean = " ".join((utterance or "").splitlines()).strip()
        if not clean:
            return {"ok": False, "decision": "NOOP", "intent": "none", "confidence": 0.0, "latency_us": 0, "message": "Empty command."}
        clean = _WAKE_PREFIX_RE.sub("", clean, count=1).strip() or clean
        with self._lock:
            proc = self._ensure_started_locked()
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(clean + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
            except OSError:
                self._stop_locked()
                proc = self._ensure_started_locked()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(clean + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
            if not line:
                raise RuntimeError("Ancilla neural worker returned empty response")
            return json.loads(line)

    def unload(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write("__EXIT__\n")
                proc.stdin.flush()
                proc.wait(timeout=0.5)
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=0.3)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass


VOICE_PS_SCRIPT = r"""
param(
  [string]$WakeMode = "direct",
  [string]$ExtraApps = ""
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech

$culture = [System.Globalization.CultureInfo]::GetCultureInfo('en-US')
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
try {
  $rec.SetInputToDefaultAudioDevice()
} catch {
  Write-Output ('{"status":"ERROR","error":' + ($_.Exception.Message | ConvertTo-Json -Compress) + '}')
  exit 2
}

$coreCommands = @(
  "kill frozen apps", "kill all frozen applications", "close stuck programs", "terminate unresponsive windows",
  "kill not responding apps", "fix frozen apps", "end frozen tasks",
  "check for frozen apps", "scan for stuck windows", "are any apps frozen", "list hung applications",
  "how much memory is free", "how much ram is available", "how much vram is free", "show memory usage",
  "clean memory", "free up ram", "clean background ram", "trim working sets", "optimize memory", "reclaim ram",
  "restart explorer", "restart windows explorer", "fix frozen taskbar", "reset taskbar",
  "diagnose pc", "status report", "whats slowing down my pc", "what is eating my ram", "what is using my gpu",
  "system health check", "bottleneck report", "give me a tactical sitrep",
  "go to performance", "open performance dashboard", "show performance",
  "show processes", "open processes tab", "sort processes by memory", "sort processes by cpu", "show top memory processes",
  "open cpu z", "open specs", "show hardware specifications", "show memory slots",
  "open sensors", "show thermals and sensors", "check temperatures",
  "open tuner", "go to tuner and fans", "open fan controller",
  "open lighting studio", "show lighting controls",
  "open work and agents", "open fabric view", "show science jobs",
  "open evidence", "open settings",
  "switch theme to forerunner", "halo forerunner mode", "set theme to hellforge", "use cyber metal theme",
  "change palette to cryo core", "switch to synthwave overdrive", "enable thermal sync theme",
  "set lighting to thermal overdrive", "make the rig crimson", "set rgb to gold", "make cpu block azure",
  "set gpu lights emerald", "change lighting effect to thrash pulse", "lighting load reactive", "dual tone lighting",
  "show all 32 logical cores", "show all logical processors", "switch cpu graph to overall", "all cores view",
  "collapse sidebar", "expand sidebar", "toggle navigation rail", "toggle 3d rig",
  "enable zero overhead mode", "turn off bench mode",
  "set fans to turbo", "fans full blast", "set motherboard fans regular",
  "export sensors to csv", "alert me if cpu temp hits 85", "set alert gpu above 80",
  "set stance to apex", "max performance base state", "low latency gaming stance", "balanced base state",
  "cryo efficiency stance", "cool and quiet stance", "performance stance", "efficiency stance", "apex stance",
  "restore baseline", "restore stock base state", "revert tuning", "undo base state changes",
  "enable autopilot", "turn on auto tuner", "disable autopilot", "stop auto tuning", "autopilot on", "autopilot off",
  "why did my pc just stutter", "what caused that lag spike", "flight recorder report", "what just hitched", "explain the last stutter",
  "check for memory leaks", "scan for leaks and livelocks", "any runaway threads", "anomaly report", "leak scan", "livelock scan",
  "xray process", "inspect process", "what process is this", "is it safe to kill", "process details", "what is basalt"
)

$appList = @("notepad", "chrome", "msedge", "edge", "discord", "steam", "spotify", "vlc", "blender", "code", "firefox", "calculator", "paint", "obs", "slack", "teams", "terminal", "python")
if ($ExtraApps) {
  foreach ($a in ($ExtraApps -split ',')) {
    $clean = $a.Trim().ToLowerInvariant()
    if ($clean -and ($appList -notcontains $clean)) { $appList += $clean }
  }
}

$dynCommands = New-Object System.Collections.Generic.List[string]
foreach ($c in $coreCommands) { $dynCommands.Add($c) }
foreach ($app in $appList) {
  $dynCommands.Add("close $app")
  $dynCommands.Add("kill $app")
  $dynCommands.Add("terminate $app")
  $dynCommands.Add("throttle $app")
  $dynCommands.Add("boost $app priority")
  $dynCommands.Add("filter processes by $app")
  $dynCommands.Add("xray $app")
  $dynCommands.Add("what is $app")
  $dynCommands.Add("is $app safe to kill")
  $dynCommands.Add("inspect $app")
}

$cmdChoices = New-Object System.Speech.Recognition.Choices
$cmdChoices.Add($dynCommands.ToArray())

$wakes = New-Object System.Speech.Recognition.Choices
$wakes.Add(@(
  "ancilla", "hey ancilla", "deus", "hey deus",
  "brain slayer", "hey brain slayer", "brain slayer task manager",
  "bs", "hey bs", "bs task manager"
))

# Always load Wake + Command grammar
$gbWake = New-Object System.Speech.Recognition.GrammarBuilder
$gbWake.Culture = $culture
$gbWake.Append($wakes)
$gbWake.Append($cmdChoices)
$gWake = New-Object System.Speech.Recognition.Grammar($gbWake)
$gWake.Name = "WakeCommand"
$rec.LoadGrammar($gWake)

if ($WakeMode -ne "wake_only") {
  $gbDirect = New-Object System.Speech.Recognition.GrammarBuilder
  $gbDirect.Culture = $culture
  $gbDirect.Append($cmdChoices)
  $gDirect = New-Object System.Speech.Recognition.Grammar($gbDirect)
  $gDirect.Name = "DirectCommand"
  $rec.LoadGrammar($gDirect)
}

$rec.InitialSilenceTimeout = [TimeSpan]::Zero
$rec.BabbleTimeout = [TimeSpan]::Zero
$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(320)

Write-Output ('{"status":"LISTENING","mode":' + ($WakeMode | ConvertTo-Json -Compress) + ',"phrases":' + $dynCommands.Count + '}')
[Console]::Out.Flush()

while ($true) {
  $res = $rec.Recognize([TimeSpan]::FromSeconds(4))
  if ($null -ne $res -and $res.Text) {
    $conf = [Math]::Round([double]$res.Confidence, 4)
    $gram = $res.Grammar.Name
    $minConf = if ($gram -eq "WakeCommand") { 0.48 } else { 0.62 }
    if ($conf -ge $minConf) {
      $payload = @{
        status = "RECOGNIZED"
        transcript = $res.Text
        confidence = $conf
        grammar = $gram
      } | ConvertTo-Json -Compress
      Write-Output $payload
      [Console]::Out.Flush()
    }
  }
}
"""


# ==========================================================================
# ANCILLA v2 — Base-State Stance Engine / Flight Recorder / Autopilot / X-Ray
# All Win32 FFI is in-process (powrprof/ntdll/winmm/version/kernel32/user32):
# ZERO powershell.exe / powercfg.exe / wmic subprocesses anywhere.
# Background cadence budget: recorder+autopilot share one 2.0s observer
# snapshot (~0.15-0.25 ms/sec pure-Python math) — under the 0.4 ms/sec cap.
# 0 MiB GPU VRAM is preserved: no CUDA/NVML handles are opened here.
# ==========================================================================
import queue as _queue
import uuid as _uuid
if os.name == "nt":
    import winreg as _winreg

STANDARD_POWER_SCHEMES = {
    "ultimate": "39b96981-34f3-4b02-91f9-d140cecd17e5",
    "high performance": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "power saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
}
STANCE_POWER_CHAIN = {
    "apex": ("ultimate", "high performance", "balanced"),
    "balanced": ("balanced", "high performance"),
    "cryo": ("power saver", "balanced"),
}
STANCE_GPU_PRESET = {"apex": "Stock", "balanced": "Developing", "cryo": "Quiet"}
GPU_PRESET_READY = frozenset({
    "READY", "IDLE", "APPLIED_READBACK_VERIFIED", "CANDIDATE_MEASURED",
    "NO_CONSISTENT_GAIN", "FIRMWARE_FANS_RESTORED", "BASELINE_RESTORED",
})
GPU_JOB_STATES = frozenset({
    "PREPARED", "TUNING", "CANDIDATE_MEASURED", "NO_CONSISTENT_GAIN",
    "APPLIED_READBACK_VERIFIED", "RECOVERY_REQUIRED", "FAILED",
})
NON_TUNED_BOUNDARIES = [
    "No Vcore / voltage changes",
    "No BIOS multipliers",
    "No DDR5 timings",
    "No >100% factory TDP",
    "No unattended 450W synthetic sweep (that stays an explicit 12-trial manual action)",
    "Manual GPU clocks/power preserved unless 'Lock Manual GPU Settings' is unchecked",
]
AUTOPILOT_3D_STEMS = frozenset({
    "blender", "obs64", "obs", "unity", "unreal", "unrealengine", "godot", "cyberpunk2077",
    "eldenring", "baldur3", "callofduty", "warzone", "fortnite", "valorant", "cs2", "dota2",
    "leagueoflegends", "riotclient", "epicgameslauncher", "battleye", "vgc", "handbrake",
    "resolve", "davinciresolve", "aftereffects", "maya", "houdini", "cinema4d", "substance",
    "zbrush", "3dsmax", "sketchup", "halo", "starfield", "quake", "doom",
})

# Curated plain-English knowledge map (stem -> role, kill impact, risk level).
PROCESS_KNOWLEDGE = {
    "system": ("Windows kernel / hardware abstraction", "Kernel process — termination panics the system.", "unsafe"),
    "registry": ("Registry hive worker", "Core registry I/O — killing destabilizes Windows.", "unsafe"),
    "memory compression": ("Windows memory manager", "System memory compression; OS-protected.", "unsafe"),
    "idle": ("System idle thread", "CPU idle accounting — never touch.", "unsafe"),
    "smss": ("Session manager subsystem", "Core security subsystem.", "unsafe"),
    "csrss": ("Client/server runtime", "Win32 subsystem — termination crashes the session.", "unsafe"),
    "wininit": ("Windows initialization", "Core startup process.", "unsafe"),
    "services": ("Service control manager host", "Killing it takes down every service.", "unsafe"),
    "lsass": ("Local security authority", "Passwords/Kerberos — protected; killing logs out the session.", "unsafe"),
    "lsm": ("Local session manager", "Session management core.", "unsafe"),
    "winlogon": ("Windows logon UI", "Secure logon process — protected.", "unsafe"),
    "svchost": ("Shared Windows service host", "Hosts multiple services; one kill can take many down.", "unsafe"),
    "dwm": ("Desktop Window Manager", "Screen compositing; Windows restarts it, UI flashes.", "caution"),
    "fontdrvhost": ("Font driver host", "Core font rendering.", "unsafe"),
    "sihost": ("Shell infrastructure host", "Taskbar/start-menu infrastructure.", "caution"),
    "taskhostw": ("Scheduled-task host worker", "Background task hosting.", "caution"),
    "spoolsv": ("Print spooler", "Queued print jobs drop; restarts cleanly.", "safe"),
    "audiodg": ("Windows audio engine", "Audio processing; restarts with next sound.", "caution"),
    "wudfhost": ("User-mode driver host", "Driver hosting; device may misbehave.", "caution"),
    "msmpeng": ("Microsoft Defender engine", "Killing disables real-time protection.", "unsafe"),
    "nissrv": ("Defender network inspection", "Antivirus network service.", "unsafe"),
    "securityhealthservice": ("Defender health service", "Security posture reporting.", "unsafe"),
    "searchindexer": ("Search indexing", "Index rebuild I/O bursts are normal.", "caution"),
    "ctfmon": ("Text services / language bar", "Input & handwriting UI.", "caution"),
    "runtimebroker": ("UWP runtime broker", "Modern-app infrastructure.", "caution"),
    "applicationframehost": ("UWP app frame host", "Hosts modern apps.", "caution"),
    "shellexperiencehost": ("Shell experience host", "Start menu / search UI.", "caution"),
    "startmenuexperiencehost": ("Start menu host", "Start menu rendering.", "caution"),
    "textinputhost": ("Touch keyboard host", "On-screen keyboard / text input.", "caution"),
    "dllhost": ("COM+ DLL surrogate", "Instance-specific impact.", "caution"),
    "conhost": ("Console window host", "Killing closes hosted consoles.", "caution"),
    "wminprvse": ("WMI provider host", "Telemetry/providers; some monitoring breaks.", "caution"),
    "wmiprvse": ("WMI provider host", "Telemetry/providers; some monitoring breaks.", "caution"),
    "explorer": ("Windows shell (taskbar/desktop)", "Restarts automatically — disruptive but safe.", "safe"),
    "taskmgr": ("Task Manager itself", "Killing closes this very window.", "safe"),
    "notepad": ("Notepad editor", "Unsaved notes are lost.", "safe"),
    "chrome": ("Google Chrome", "Session restored next launch; web-form data may be lost.", "safe"),
    "msedge": ("Microsoft Edge", "Session restored next launch.", "safe"),
    "firefox": ("Firefox", "Session restored; unsaved form data lost.", "safe"),
    "brave": ("Brave browser", "Session restored.", "safe"),
    "discord": ("Discord", "Restarts cleanly; messages missed while down.", "safe"),
    "spotify": ("Spotify", "Restarts cleanly.", "safe"),
    "steam": ("Steam client", "Downloads pause; restarts cleanly.", "safe"),
    "steamwebhelper": ("Steam embedded web UI", "Restarts with Steam.", "caution"),
    "code": ("Visual Studio Code", "Unsaved buffers lost (hot-exit usually saves).", "safe"),
    "windowsterminal": ("Windows Terminal", "Hosted shell sessions die.", "safe"),
    "calculator": ("Calculator", "Trivial.", "safe"),
    "calculatorapp": ("Calculator", "Trivial.", "safe"),
    "mspaint": ("Paint", "Unsaved image lost.", "safe"),
    "obs64": ("OBS Studio", "Recordings/stream abort; unsaved scenes lost.", "safe"),
    "python": ("Python interpreter", "Running scripts/jobs die — check what it serves.", "caution"),
    "pythonw": ("Python (no console)", "Background Python jobs die.", "caution"),
    "powershell": ("PowerShell host", "Automations/scripts die.", "caution"),
    "pwsh": ("PowerShell Core", "Automations/scripts die.", "caution"),
    "cmd": ("Command Prompt host", "Consoles die with it.", "caution"),
    "ollama": ("Ollama LLM server", "Local model serving stops; restarts on demand.", "safe"),
    "ollama app": ("Ollama tray app", "Companion to the ollama server.", "safe"),
    "node": ("Node.js runtime", "Dev servers/tools die.", "caution"),
    "java": ("Java runtime", "Java apps/servers die.", "caution"),
    "blender": ("Blender 3D", "Unsaved .blend work lost; renders abort.", "safe"),
    "onedrive": ("OneDrive sync", "Sync pauses; cloud files safe.", "safe"),
    "dropbox": ("Dropbox sync", "Sync pauses.", "safe"),
    "zoom": ("Zoom", "Active calls drop.", "safe"),
    "teams": ("Microsoft Teams", "Calls/chat drop.", "safe"),
    "slack": ("Slack desktop", "Restarts cleanly.", "safe"),
    "outlook": ("Outlook mail", "Mail session drops.", "caution"),
    "winword": ("Microsoft Word", "Unsaved documents lost (AutoRecover helps).", "safe"),
    "excel": ("Microsoft Excel", "Unsaved workbooks lost.", "safe"),
    "powerpnt": ("PowerPoint", "Unsaved decks lost.", "safe"),
    "acrord32": ("Adobe Reader", "PDF session closes.", "safe"),
    "widgets": ("Windows widgets board", "Widgets panel closes.", "safe"),
    "msedgewebview2": ("Edge WebView2 runtime", "Embedded app web views break visually.", "caution"),
    "deustaskmanager": ("Deus Task Manager backend", "This dashboard's own service — protected.", "unsafe"),
    "deussensorhelper": ("Deus CPU-sensor helper", "Sensor provider — protected.", "unsafe"),
    "deus_ancilla": ("Deus Ancilla neural engine", "Ancilla router — protected.", "unsafe"),
    "sensor_bridge": ("Deus sensor bridge", "CPU telemetry provider — protected.", "unsafe"),
}

if os.name == "nt":
    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", wintypes.BYTE * 8)]

    class _POWER_THROTTLING_STATE(ctypes.Structure):
        _fields_ = [("Version", wintypes.DWORD), ("ControlMask", wintypes.DWORD), ("StateMask", wintypes.DWORD)]

    class SYSTEM_CPU_SET_INFORMATION(ctypes.Structure):
        """Exact Win64 winnt.h SYSTEM_CPU_SET_INFORMATION (32 bytes, zero implicit padding):
        Size [0..4], Type [4..8], Id [8..12], Group [12..14], LogicalProcessorIndex [14],
        CoreIndex [15], LastLevelCacheIndex [16], NumaNodeIndex [17], EfficiencyClass [18],
        AllFlags [19], Reserved [20..24], AllocationTag [24..32].
        """
        _fields_ = [
            ("Size", wintypes.DWORD),
            ("Type", ctypes.c_int),
            ("Id", wintypes.DWORD),
            ("Group", wintypes.WORD),
            ("LogicalProcessorIndex", wintypes.BYTE),
            ("CoreIndex", wintypes.BYTE),
            ("LastLevelCacheIndex", wintypes.BYTE),
            ("NumaNodeIndex", wintypes.BYTE),
            ("EfficiencyClass", wintypes.BYTE),
            ("AllFlags", wintypes.BYTE),
            ("Reserved", wintypes.DWORD),
            ("AllocationTag", ctypes.c_ulonglong),
        ]

    powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    winmm = ctypes.WinDLL("winmm", use_last_error=True)
    versionlib = ctypes.WinDLL("Version", use_last_error=True)

    powrprof.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_GUID))]
    powrprof.PowerGetActiveScheme.restype = wintypes.ULONG
    powrprof.PowerSetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID)]
    powrprof.PowerSetActiveScheme.restype = wintypes.ULONG
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    ntdll.NtQueryTimerResolution.argtypes = [ctypes.POINTER(wintypes.ULONG), ctypes.POINTER(wintypes.ULONG),
                                             ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQueryTimerResolution.restype = wintypes.LONG

    winmm.timeBeginPeriod.argtypes = [wintypes.UINT]
    winmm.timeBeginPeriod.restype = wintypes.UINT
    winmm.timeEndPeriod.argtypes = [wintypes.UINT]
    winmm.timeEndPeriod.restype = wintypes.UINT

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND

    PROCESS_SET_INFORMATION = 0x0200
    PROCESS_SET_LIMITED_INFORMATION = 0x2000
    PROCESS_POWER_THROTTLING = 4
    PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
    _STEERING_ACCESS = 0x0400 | PROCESS_SET_INFORMATION | PROCESS_SET_LIMITED_INFORMATION | 0x0100 | 0x1000
    _STEERING_FALLBACK_ACCESS = PROCESS_SET_INFORMATION | PROCESS_SET_LIMITED_INFORMATION | 0x1000

    kernel32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_ulonglong]
    kernel32.SetProcessAffinityMask.restype = wintypes.BOOL
    kernel32.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulonglong),
                                                ctypes.POINTER(ctypes.c_ulonglong)]
    kernel32.GetProcessAffinityMask.restype = wintypes.BOOL
    kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetProcessInformation.restype = wintypes.BOOL
    kernel32.GetProcessInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    kernel32.GetProcessInformation.restype = wintypes.BOOL
    _get_cpu_sets = getattr(kernel32, "GetSystemCpuSetInformation", None)
    if _get_cpu_sets is not None:
        _get_cpu_sets.argtypes = [ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
                                  wintypes.HANDLE, wintypes.ULONG]
        _get_cpu_sets.restype = wintypes.BOOL

    versionlib.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    versionlib.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    versionlib.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    versionlib.GetFileVersionInfoW.restype = wintypes.BOOL
    versionlib.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                          ctypes.POINTER(wintypes.UINT)]
    versionlib.VerQueryValueW.restype = wintypes.BOOL


def _guid_to_ctype(text: str) -> "_GUID":
    raw = _uuid.UUID(text).bytes_le
    g = _GUID()
    g.Data1 = int.from_bytes(raw[0:4], "little")
    g.Data2 = int.from_bytes(raw[4:6], "little")
    g.Data3 = int.from_bytes(raw[6:8], "little")
    g.Data4 = (wintypes.BYTE * 8)(*raw[8:16])
    return g


def _ctype_to_guid(g: "_GUID") -> str:
    raw = (g.Data1.to_bytes(4, "little") + g.Data2.to_bytes(2, "little")
           + g.Data3.to_bytes(2, "little") + bytes(g.Data4))
    return str(_uuid.UUID(bytes_le=raw))


def _popcount(mask: int) -> int:
    return bin(int(mask) & ((1 << 64) - 1)).count("1")


def _mask_hex(mask) -> str | None:
    if mask is None:
        return None
    return format(int(mask) & ((1 << 64) - 1), "x")


def _timer_ms_now() -> float | None:
    """Kernel timer tick via ntdll NtQueryTimerResolution (100-ns units -> ms)."""
    if os.name != "nt":
        return None
    try:
        mn, mx, cur = wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
        if ntdll.NtQueryTimerResolution(ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(cur)) == 0:
            return round(cur.value / 10000.0, 3)
    except Exception:
        pass
    return None


def _friendly_name(raw) -> str | None:
    """Power scheme names are often MUI refs like
    '@%SystemRoot%\\system32\\powrprof.dll,-19,Ultimate Performance' — take the tail."""
    if not raw:
        return None
    text = str(raw).strip()
    if text.startswith("@"):
        parts = text.split(",")
        return parts[-1].strip() if len(parts) >= 2 else None
    return text or None


def _registry_power_key_path() -> str:
    return r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes"


def _registry_active_scheme() -> str | None:
    if os.name != "nt":
        return None
    try:
        with _winreg.OpenKey(_winreg.HKEY_LOCAL_MACHINE, _registry_power_key_path()) as key:
            return str(_winreg.QueryValueEx(key, "ActivePowerScheme")[0]).strip("{}").lower() or None
    except OSError:
        return None


def _installed_power_schemes() -> tuple[dict[str, str | None], str | None]:
    """(guid->friendly name or None, active guid) discovered from the registry — zero subprocesses."""
    schemes: dict[str, str | None] = {}
    if os.name != "nt":
        return schemes, None
    try:
        with _winreg.OpenKey(_winreg.HKEY_LOCAL_MACHINE, _registry_power_key_path()) as key:
            active = None
            try:
                active = str(_winreg.QueryValueEx(key, "ActivePowerScheme")[0]).strip("{}").lower() or None
            except OSError:
                pass
            i = 0
            while True:
                try:
                    sub = _winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                guid = sub.strip("{}").lower()
                name = None
                try:
                    with _winreg.OpenKey(key, sub) as sk:
                        for value_name in ("FriendlyName", "(default)", ""):
                            try:
                                name = _friendly_name(_winreg.QueryValueEx(sk, value_name)[0])
                            except OSError:
                                name = None
                            if name:
                                break
                except OSError:
                    pass
                schemes[guid] = name
    except OSError:
        pass
    return schemes, active


def _active_power_guid() -> str | None:
    """Active Windows power scheme GUID via PowerGetActiveScheme(NULL, &pGuid) + LocalFree,
    with HKLM ActivePowerScheme registry fallback."""
    if os.name != "nt":
        return None
    try:
        pguid = ctypes.POINTER(_GUID)()
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(pguid)) == 0 and pguid:
            try:
                return _ctype_to_guid(pguid.contents).lower()
            finally:
                kernel32.LocalFree(ctypes.cast(pguid, wintypes.HLOCAL))
    except Exception:
        pass
    return _registry_active_scheme()


def _cpu_model_name() -> str | None:
    """In-process registry read of CPU0 ProcessorNameString (zero subprocesses)."""
    if os.name != "nt":
        return None
    try:
        with _winreg.OpenKey(_winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            val = str(_winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
            return val or None
    except OSError:
        return None


def _foreground_pid() -> int | None:
    if os.name != "nt":
        return None
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) or None
    except Exception:
        return None


def _hybrid_cpu_topology() -> dict[str, Any]:
    """P/E logical-processor masks via Win32 GetSystemCpuSetInformation.

    Parses exact Win64 SYSTEM_CPU_SET_INFORMATION records (32-byte stride, advancing by
    entry.Size per MSDN contract; LogicalProcessorIndex @ byte 14, CoreIndex @ byte 15,
    EfficiencyClass @ byte 18). Verified on host 13th Gen Intel Core i9-13900KF:
    EfficiencyClass 1 -> 16 P-core logical processors [0..15] (8 physical cores, 0x0000ffff),
    EfficiencyClass 0 -> 16 E-core logical processors [16..31] (16 physical cores, 0xffff0000).
    Homogeneous CPUs (single EfficiencyClass across all cores) return homogeneous=True.
    """
    total = os.cpu_count() or 8
    full = ((1 << total) - 1) if total < 64 else ((1 << 64) - 1)
    cpu_model = _cpu_model_name()
    homo = {"homogeneous": True, "p_mask": full, "e_mask": 0, "p_count": total, "e_count": 0,
            "cpu_model": cpu_model, "source": "homogeneous-fallback"}
    if os.name != "nt" or _get_cpu_sets is None:
        return homo
    try:
        cap = 8192
        buf = ctypes.create_string_buffer(cap)
        retlen = wintypes.ULONG(0)
        ok = _get_cpu_sets(buf, cap, ctypes.byref(retlen), None, 0)
        if not ok and retlen.value > cap and retlen.value <= 262144:
            cap = int(retlen.value)
            buf = ctypes.create_string_buffer(cap)
            ok = _get_cpu_sets(buf, cap, ctypes.byref(retlen), None, 0)
        if not ok:
            return homo
        raw = buf.raw
        n_bytes = min(int(retlen.value or 0), len(raw))
        min_struct = ctypes.sizeof(SYSTEM_CPU_SET_INFORMATION)
        if n_bytes < min_struct:
            return homo
        records: list[tuple[int, int, int]] = []  # (lpi, core_idx, eff_class)
        off = 0
        while off + 20 <= n_bytes:
            entry_size = int.from_bytes(raw[off:off + 4], "little")
            if entry_size < 20 or off + entry_size > n_bytes:
                return homo
            if entry_size >= min_struct:
                entry = SYSTEM_CPU_SET_INFORMATION.from_buffer_copy(raw, off)
                etype, group = int(entry.Type), int(entry.Group)
                lpi, core_idx, eff = int(entry.LogicalProcessorIndex), int(entry.CoreIndex), int(entry.EfficiencyClass)
            else:
                etype = int.from_bytes(raw[off + 4:off + 8], "little", signed=True)
                group = int.from_bytes(raw[off + 12:off + 14], "little")
                lpi, core_idx, eff = raw[off + 14], raw[off + 15], raw[off + 18]
            off += entry_size
            if etype != 0:  # CpuSetInformation == 0
                continue
            if group != 0 or not (0 <= lpi < 64):
                return homo
            records.append((lpi, core_idx, eff))
        if not records:
            return homo
        classes = {eff for _, _, eff in records}
        if len(classes) < 2:
            return {**homo, "source": "GetSystemCpuSetInformation"}
        max_eff = max(classes)
        p_mask = e_mask = 0
        p_cores: set[int] = set()
        e_cores: set[int] = set()
        for lpi, core_idx, eff in records:
            bit = 1 << lpi
            if eff == max_eff:
                p_mask |= bit
                p_cores.add(core_idx)
            else:
                e_mask |= bit
                e_cores.add(core_idx)
        p_count = _popcount(p_mask)
        e_count = _popcount(e_mask)
        if p_count == 0 or e_count == 0 or (p_mask & e_mask) != 0 or p_count + e_count != total:
            return homo
        return {
            "homogeneous": False,
            "p_mask": p_mask,
            "e_mask": e_mask,
            "p_mask_hex": _mask_hex(p_mask),
            "e_mask_hex": _mask_hex(e_mask),
            "p_count": p_count,
            "e_count": e_count,
            "p_physical_cores": len(p_cores),
            "e_physical_cores": len(e_cores),
            "cpu_model": cpu_model,
            "source": "GetSystemCpuSetInformation",
        }
    except Exception:
        return homo


def _open_proc_steering(pid: int):
    if os.name != "nt":
        return None
    handle = kernel32.OpenProcess(_STEERING_ACCESS, False, int(pid))
    if not handle:
        handle = kernel32.OpenProcess(_STEERING_FALLBACK_ACCESS, False, int(pid))
    return handle or None


def _get_affinity(handle) -> tuple[int | None, int | None]:
    cur, allowed = ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if kernel32.GetProcessAffinityMask(handle, ctypes.byref(cur), ctypes.byref(allowed)):
        return int(cur.value), int(allowed.value)
    return None, None


def _set_affinity(handle, mask: int) -> bool:
    return bool(kernel32.SetProcessAffinityMask(handle, ctypes.c_ulonglong(int(mask))))


def _throttling_state(handle):
    st = _POWER_THROTTLING_STATE()
    st.Version = 1
    if kernel32.GetProcessInformation(handle, PROCESS_POWER_THROTTLING, ctypes.byref(st), ctypes.sizeof(st)):
        return st
    return None


def _get_ecoqos(handle) -> bool | None:
    st = _throttling_state(handle)
    return bool(st.StateMask & PROCESS_POWER_THROTTLING_EXECUTION_SPEED) if st is not None else None


def _set_ecoqos(handle, on: bool | None) -> bool:
    # None gives execution-speed policy back to Windows. Preserve unrelated flags.
    st = _throttling_state(handle)
    if st is None:
        return False
    bit = PROCESS_POWER_THROTTLING_EXECUTION_SPEED
    st.ControlMask = (st.ControlMask & ~bit) | (bit if on is not None else 0)
    st.StateMask = (st.StateMask & ~bit) | (bit if on else 0)
    return bool(kernel32.SetProcessInformation(handle, PROCESS_POWER_THROTTLING, ctypes.byref(st),
                                               ctypes.sizeof(st)))


@functools.lru_cache(maxsize=256)
def _version_metadata(exe_path: str | None) -> tuple[str | None, str | None]:
    """(CompanyName, FileDescription) via version.dll — on-demand, zero subprocesses."""
    if os.name != "nt" or not exe_path:
        return None, None
    try:
        size = versionlib.GetFileVersionInfoSizeW(str(exe_path), None)
        if not size:
            return None, None
        buf = ctypes.create_string_buffer(int(size))
        if not versionlib.GetFileVersionInfoW(str(exe_path), 0, int(size), buf):
            return None, None

        def _string(subblock: str) -> str | None:
            ptr, slen = ctypes.c_void_p(), wintypes.UINT()
            if not versionlib.VerQueryValueW(buf, subblock, ctypes.byref(ptr), ctypes.byref(slen)):
                return None
            if not ptr or not slen.value:
                return None
            # VerQueryValueW lengths proved to be UTF-16 CHARACTERS on this host
            # (26 -> 13 chars when read as bytes). Read slen*2 bytes clamped to
            # the buffer remainder, then cut at the null CHARACTER.
            addr = ctypes.cast(ptr, ctypes.c_void_p).value or 0
            base = ctypes.addressof(buf)
            remaining = max(0, len(buf.raw) - (addr - base)) if addr > base else len(buf.raw)
            nbytes = min(int(slen.value) * 2, remaining) or int(slen.value)
            raw = ctypes.string_at(ptr, nbytes)
            text = raw.decode("utf-16-le", "replace").split("\x00")[0].strip()
            return text or None

        lang_cp = "040904b0"
        ptr, slen = ctypes.c_void_p(), wintypes.UINT()
        if versionlib.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(slen)) \
                and ptr and slen.value >= 4:
            pair = int.from_bytes(ctypes.string_at(ptr, 4), "little")
            lang_cp = f"{pair & 0xFFFF:04x}{(pair >> 16) & 0xFFFF:04x}"
        company = _string(f"\\StringFileInfo\\{lang_cp}\\CompanyName")
        description = _string(f"\\StringFileInfo\\{lang_cp}\\FileDescription")
        return company, description
    except Exception:
        return None, None


_PRIO_LABELS = {}
if os.name == "nt":
    _PRIO_LABELS = {psutil.IDLE_PRIORITY_CLASS: "IDLE", psutil.BELOW_NORMAL_PRIORITY_CLASS: "BELOW_NORMAL",
                    psutil.NORMAL_PRIORITY_CLASS: "NORMAL", psutil.ABOVE_NORMAL_PRIORITY_CLASS: "ABOVE_NORMAL",
                    psutil.HIGH_PRIORITY_CLASS: "HIGH", psutil.REALTIME_PRIORITY_CLASS: "REALTIME"}


class TimerResolutionWorker:
    """Dedicated thread that exclusively owns timeBeginPeriod(1)/timeEndPeriod(1).

    Win32 requires begin/end on the SAME thread; this worker is the only thread
    that ever calls them. Blocked on a queue between commands (~0 CPU at idle),
    and torn down cleanly by AncillaService.stop().
    """

    def __init__(self):
        self._q: "_queue.Queue[tuple[str, threading.Event | None]]" = _queue.Queue()
        self._active = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="Ancilla-Timer-Resolution", daemon=True)
        self._thread.start()

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def set_period(self, on: bool) -> bool:
        done = threading.Event()
        self._q.put(("begin" if on else "end", done))
        return done.wait(timeout=1.0) and self.active == on

    def teardown(self) -> None:
        self._q.put(("stop", None))
        try:
            self._thread.join(timeout=2.0)
        except Exception:
            pass

    def _run(self) -> None:
        while True:
            try:
                cmd, done = self._q.get(timeout=0.5)
            except _queue.Empty:
                continue
            if cmd == "stop":
                with self._lock:
                    if self._active and os.name == "nt":
                        try:
                            winmm.timeEndPeriod(1)
                        except Exception:
                            pass
                    self._active = False
                break
            try:
                with self._lock:
                    if os.name == "nt" and cmd == "begin" and not self._active:
                        self._active = winmm.timeBeginPeriod(1) == 0
                    elif os.name == "nt" and cmd == "end" and self._active:
                        self._active = winmm.timeEndPeriod(1) != 0
            except Exception:
                pass
            finally:
                done.set()


class FlightRecorder:
    """60-second rolling flight recorder + leak/silent-livelock forensics.

    Piggybacks on the ALREADY-COLLECTED observer.snapshot() at a 2.0s cadence —
    pure-Python math over cached aggregates (~0.15-0.25 ms/sec, under the 0.4
    ms/sec budget). ZERO extra process_iter loops: the only targeted per-PID
    reads are io_counters() on <=3 livelock candidates per cycle.
    """

    LEAK_MIN_RISES = 6
    LEAK_MIN_NET_MIB = 96.0
    LIVELOCK_CPU_RATIO = 0.85
    LIVELOCK_MIN_S = 30.0
    LIVELOCK_IO_KIB_S = 16.0
    HITCH_CPU_DELTA = 15.0
    HITCH_DISK_MIB_S = 200.0

    def __init__(self, service: Any):
        self._svc = service
        observer = getattr(service, "observer", None)
        self._snap_fn = (lambda: observer.snapshot()) if observer is not None else None
        self._io_fn = self._default_io
        self._lock = threading.Lock()
        self._frames: collections.deque[dict[str, Any]] = collections.deque(maxlen=30)
        self._latest: dict[str, Any] | None = None
        self._hitches: collections.deque[dict[str, Any]] = collections.deque(maxlen=10)
        self._mem: dict[int, collections.deque] = {}
        self._spin: dict[int, dict[str, Any]] = {}
        self._leaks: dict[int, dict[str, Any]] = {}
        self._livelocks: dict[int, dict[str, Any]] = {}
        self._logical = max(1, os.cpu_count() or 8)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="Ancilla-Flight-Recorder", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._thread.join(timeout=2.5)
        except Exception:
            pass

    def _default_io(self, pid: int) -> int | None:
        try:
            io = psutil.Process(pid).io_counters()
            return int(io.read_bytes) + int(io.write_bytes)
        except Exception:
            return None

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(2.0):
                break
            try:
                self.sample()
            except Exception:
                pass

    def latest_frame(self, max_age_s: float = 10.0) -> dict[str, Any] | None:
        with self._lock:
            frame = self._latest
        if not frame:
            return None
        if time.monotonic() - frame["t"] > max_age_s:
            return None
        return frame

    def sample(self) -> None:
        if self._snap_fn is None:
            return
        snap = self._snap_fn()
        if not isinstance(snap, dict):
            return
        frame = self._build_frame(snap)
        with self._lock:
            prev = self._latest
            self._frames.append(frame)
            self._latest = frame
            self._update_leaks(frame)
            self._update_spin(frame)
            self._record_hitch(frame, prev)
            self._prune(frame["t"])

    def _build_frame(self, snap: dict[str, Any]) -> dict[str, Any]:
        hw = snap.get("hardware") or {}
        sysd = snap.get("system") or {}
        cpu_sensors = hw.get("cpu_sensors") or {}
        cpu = hw.get("cpu") or {}
        gpu = hw.get("gpu") or {}
        mem = hw.get("memory") or {}
        cpu_pct = hw.get("cpu_active_percent")
        if not isinstance(cpu_pct, (int, float)):
            cpu_pct = cpu.get("total_percent")
        gpu_util = gpu.get("utilization_percent")
        if not isinstance(gpu_util, (int, float)):
            gpu_util = gpu.get("utilization_gpu_percent")
        cpu_temp = (cpu_sensors.get("package_temp_c")
                    if cpu_sensors.get("package_temp_c") is not None
                    else cpu_sensors.get("cpu_temperature_c")) if cpu_sensors.get("available") else None
        gpu_temp = gpu.get("temperature_c")
        ram_used = hw.get("ram_used_bytes")
        if not isinstance(ram_used, (int, float)):
            ram_used = mem.get("used_bytes")
        ram_total = hw.get("ram_total_bytes")
        if not isinstance(ram_total, (int, float)):
            ram_total = mem.get("total_bytes")
        disk_mib_s = None
        for key in ("disk_write_mib_s", "disk_mib_s", "disk_mb_s", "disk_total_mib_s"):
            value = hw.get(key, sysd.get(key))
            if isinstance(value, (int, float)):
                disk_mib_s = float(value)
                break
        if disk_mib_s is None:
            wbps = (sysd.get("io") or {}).get("disk_write_bps")
            if isinstance(wbps, (int, float)):
                disk_mib_s = float(wbps) / 1048576.0
        per_pid: dict[int, dict[str, Any]] = {}
        for row in (sysd.get("processes") or []):
            try:
                pid = int(row.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid <= 4:
                continue
            per_pid[pid] = {
                "name": str(row.get("name") or "?"),
                "cpu": float(row.get("cpu_percent") or 0.0),
                "kernel": float(row.get("kernel_percent") or 0.0),
                "ram_mib": round((row.get("ram_bytes") or 0) / 1048576.0, 1),
            }
        fg_pid = _foreground_pid() if os.name == "nt" else None
        fg_name = None
        if fg_pid:
            cached_fg = per_pid.get(fg_pid)
            if cached_fg and cached_fg.get("name") not in (None, "?"):
                fg_name = _stem(cached_fg["name"])
            else:
                try:
                    fg_name = _stem(psutil.Process(fg_pid).name())
                except Exception:
                    fg_name = None
        return {
            "t": time.monotonic(), "wall": _utc_iso(),
            "cpu_pct": cpu_pct if isinstance(cpu_pct, (int, float)) else None,
            "gpu_util": gpu_util if isinstance(gpu_util, (int, float)) else None,
            "cpu_temp": cpu_temp if isinstance(cpu_temp, (int, float)) else None,
            "gpu_temp": gpu_temp if isinstance(gpu_temp, (int, float)) else None,
            "ram_used_mib": round(ram_used / 1048576.0, 1) if isinstance(ram_used, (int, float)) else None,
            "ram_total_mib": round(ram_total / 1048576.0, 1) if isinstance(ram_total, (int, float)) else None,
            "disk_mib_s": disk_mib_s, "fg_pid": fg_pid, "fg_name": fg_name, "per_pid": per_pid,
        }

    def _update_leaks(self, frame: dict[str, Any]) -> None:
        now = frame["t"]
        for pid, row in frame["per_pid"].items():
            series = self._mem.setdefault(pid, collections.deque(maxlen=8))
            # Compare the (t, value) pair: rapid sub-tick sampling can repeat
            # time.monotonic() values, and a t-only guard would swallow real rises.
            if not series or series[-1] != (now, row["ram_mib"]):
                series.append((now, row["ram_mib"]))
        active: dict[int, dict[str, Any]] = {}
        for pid, series in self._mem.items():
            if pid not in frame["per_pid"] or len(series) < self.LEAK_MIN_RISES + 1:
                continue
            vals = [v for _, v in series]
            rises = 0
            for i in range(len(vals) - 1, 0, -1):
                if vals[i] > vals[i - 1]:
                    rises += 1
                else:
                    break
            if rises < self.LEAK_MIN_RISES:
                continue
            base_val = vals[len(vals) - 1 - rises]
            base_t = series[len(series) - 1 - rises][0]
            net = vals[-1] - base_val
            if net < self.LEAK_MIN_NET_MIB:
                continue
            span_min = max(1e-6, (now - base_t) / 60.0)
            slope = net / span_min
            total = frame.get("ram_total_mib")
            eta = ((0.9 * total - vals[-1]) / slope) if (slope > 0 and total) else None
            active[pid] = {
                "pid": pid, "name": frame["per_pid"].get(pid, {}).get("name", "?"),
                "net_mib": round(net, 1), "rises": rises, "slope_mib_per_min": round(slope, 1),
                "current_mib": round(vals[-1], 1),
                "eta_90_pct_min": round(eta) if isinstance(eta, float) and eta > 0 else None,
            }
        for pid in list(self._leaks):
            if pid not in active and now - self._leaks[pid].get("last_seen", now) > 30.0:
                del self._leaks[pid]
        for pid, entry in active.items():
            entry["last_seen"] = now
            self._leaks[pid] = entry

    def _update_spin(self, frame: dict[str, Any]) -> None:
        now = frame["t"]
        threshold = self.LIVELOCK_CPU_RATIO * (100.0 / self._logical)
        protected = self._svc._protected_pids() if hasattr(self._svc, "_protected_pids") else set()
        for pid in list(self._spin):
            row = frame["per_pid"].get(pid)
            if row is None or now - self._spin[pid].get("last", now) > 30.0:
                del self._spin[pid]
                self._livelocks.pop(pid, None)
                continue
            if row["cpu"] < threshold * 0.7:
                del self._spin[pid]
                self._livelocks.pop(pid, None)
        io_probes = 0
        for pid, row in frame["per_pid"].items():
            if pid in protected or pid <= 4:
                continue
            if row["cpu"] >= threshold:
                state = self._spin.get(pid)
                if state is None:
                    io_init = None
                    if io_probes < 3:
                        io_val = self._io_fn(pid)
                        io_probes += 1
                        if io_val is not None:
                            io_init = (now, io_val)
                    state = {"since": now, "name": row["name"], "cpu": row["cpu"], "io_prev": io_init, "last": now}
                    self._spin[pid] = state
                state["cpu"] = row["cpu"]
                state["name"] = row["name"]
                state["last"] = now
                sustained = now - state["since"]
                if sustained >= self.LIVELOCK_MIN_S:
                    io_now = self._io_fn(pid)
                    rate = None
                    if io_now is not None and state["io_prev"] is not None:
                        dt = max(1e-6, now - state["io_prev"][0])
                        rate = max(0.0, io_now - state["io_prev"][1]) / dt / 1024.0
                    if io_now is not None:
                        state["io_prev"] = (now, io_now)
                    if rate is None or rate < self.LIVELOCK_IO_KIB_S:
                        self._livelocks[pid] = {
                            "pid": pid, "name": row["name"], "cpu_pct": round(row["cpu"], 1),
                            "sustained_s": round(sustained), "threshold_pct": round(threshold, 2),
                            "io_kib_s": round(rate, 1) if rate is not None else None,
                            "note": "not flagged hung by IsHungAppWindow",
                        }
                    else:
                        self._livelocks.pop(pid, None)
            elif pid in self._livelocks and row["cpu"] < threshold:
                self._livelocks.pop(pid, None)

    def _record_hitch(self, frame: dict[str, Any], prev: dict[str, Any] | None) -> None:
        if prev is None:
            return
        cpu_delta = None
        if isinstance(frame["cpu_pct"], (int, float)) and isinstance(prev["cpu_pct"], (int, float)):
            cpu_delta = frame["cpu_pct"] - prev["cpu_pct"]
        disk = frame.get("disk_mib_s")
        triggered = (cpu_delta is not None and cpu_delta >= self.HITCH_CPU_DELTA) or \
                    (isinstance(disk, (int, float)) and disk >= self.HITCH_DISK_MIB_S)
        if not triggered:
            return
        deltas = []
        prev_pid = prev["per_pid"]
        for pid, row in frame["per_pid"].items():
            prow = prev_pid.get(pid)
            if prow is None:
                continue
            d_cpu = row["cpu"] - prow["cpu"]
            d_ram = row["ram_mib"] - prow["ram_mib"]
            score = abs(d_cpu) + abs(d_ram) / 10.0
            if abs(d_cpu) > 1.0 or abs(d_ram) > 20.0:
                deltas.append((score, pid, row["name"], round(d_cpu, 1), round(d_ram, 1)))
        deltas.sort(reverse=True)
        drivers = [{"pid": p, "name": n, "delta_cpu": d, "delta_ram_mib": r} for _, p, n, d, r in deltas[:3]]
        self._hitches.append({
            "t": frame["t"], "wall": frame["wall"],
            "cpu_delta": round(cpu_delta, 1) if cpu_delta is not None else None,
            "disk_mib_s": round(disk, 1) if isinstance(disk, (int, float)) else None,
            "drivers": drivers, "foreground": frame.get("fg_name"),
        })

    def _prune(self, now: float) -> None:
        for pid in list(self._mem):
            series = self._mem[pid]
            if not series or now - series[-1][0] > 60.0:
                del self._mem[pid]

    def why_stutter(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            recent = [h for h in self._hitches if now - h["t"] <= 60.0]
            frames = len(self._frames)
        if not recent:
            return {"ok": True, "summary": f"No significant hitches in the last 60 seconds — recorder holds {frames} frame(s) (~{frames * 2}s of history).",
                    "hitches": []}
        hitch = max(recent, key=lambda h: (h["cpu_delta"] or 0.0) + (h["disk_mib_s"] or 0.0))
        age = round(now - hitch["t"])
        parts = []
        if hitch["cpu_delta"] is not None:
            parts.append(f"CPU jumped +{hitch['cpu_delta']:.0f}%")
        if hitch["disk_mib_s"] is not None:
            parts.append(f"Disk Write hit {hitch['disk_mib_s']:.0f} MiB/s")
        driven = ""
        if hitch["drivers"]:
            d0 = hitch["drivers"][0]
            driven = f" driven by {d0['name']} (PID {d0['pid']})"
        elif hitch.get("foreground"):
            driven = f" while '{hitch['foreground']}' was foreground"
        return {"ok": True, "summary": f"{age}s ago {' & '.join(parts)}{driven}.",
                "hitches": [dict(h, age_s=round(now - h["t"])) for h in recent]}

    def scan_anomalies(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            leaks = sorted(self._leaks.values(), key=lambda e: e.get("net_mib", 0), reverse=True)
            livelocks = sorted(self._livelocks.values(), key=lambda e: e.get("sustained_s", 0), reverse=True)
            hitches = [h for h in self._hitches if now - h["t"] <= 120.0]
        if not leaks and not livelocks and not hitches:
            summary = "Anomaly scan clean: no monotonic leaks, no silent livelocks/spins, no hitches in the last 120s."
        else:
            bits = []
            if leaks:
                bits.append(f"{len(leaks)} monotonic leak(s): " + "; ".join(
                    f"{e['name']} (PID {e['pid']}) +{e['net_mib']} MiB @ {e['slope_mib_per_min']} MiB/min" for e in leaks[:3]))
            if livelocks:
                bits.append(f"{len(livelocks)} silent livelock(s): " + "; ".join(
                    f"{e['name']} (PID {e['pid']}) {e['cpu_pct']}% CPU for {e['sustained_s']}s" for e in livelocks[:3]))
            if hitches:
                bits.append(f"{len(hitches)} hitch(es) in last 120s")
            summary = "Anomalies detected — " + " · ".join(bits) + "."
        return {"ok": True, "summary": summary, "leaks": leaks, "livelocks": livelocks,
                "recent_hitches": [dict(h, age_s=round(now - h["t"])) for h in hitches[-5:]]}

    def anomalies(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            frames = len(self._frames)
            span = (self._frames[-1]["t"] - self._frames[0]["t"]) if frames >= 2 else 0.0
            return {
                "leaks": sorted(self._leaks.values(), key=lambda e: e.get("net_mib", 0), reverse=True),
                "livelocks": sorted(self._livelocks.values(), key=lambda e: e.get("sustained_s", 0), reverse=True),
                "recent_hitches": [dict(h, age_s=round(now - h["t"])) for h in self._hitches if now - h["t"] <= 120.0],
                "frames": frames, "history_s": round(span, 1),
            }


class Autopilot:
    """Opt-in workload autopilot: 4s evaluation cadence, >=20s hysteresis cooldown.

    gpu-heavy (>=55%) or foreground 3D/compute -> apex (manual GPU lock preserved);
    prolonged idle (<8% CPU & <10% GPU for >=60s) -> cryo;
    thermal elevation (CPU>=84C or GPU>=80C while util<30%) -> balanced.
    Never oscillates: cooldown gates every switch; paused instantly in 0-FX BENCH.
    """

    COOLDOWN_S = 20.0
    EVAL_S = 4.0
    IDLE_NEED_S = 60.0

    def __init__(self, service: Any):
        self._svc = service
        self._enabled = False
        self._paused = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_switch = 0.0
        self._regime = "idle"
        self._idle_since: float | None = None

    def is_enabled(self) -> bool:
        return self._enabled

    def enable(self) -> None:
        with self._lock:
            self._enabled = True
            self._paused = False
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="Ancilla-Autopilot", daemon=True)
                self._thread.start()

    def disable(self) -> None:
        with self._lock:
            self._enabled = False

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._stop.set()
        thread = self._thread
        if thread is not None:
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass

    def state(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            return {
                "enabled": self._enabled, "paused": self._paused, "regime": self._regime,
                "cooldown_remaining_s": round(max(0.0, self.COOLDOWN_S - (now - self._last_switch)), 1),
                "eval_interval_s": self.EVAL_S, "idle_need_s": self.IDLE_NEED_S,
            }

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(self.EVAL_S):
                break
            try:
                self._evaluate()
            except Exception:
                pass

    def _evaluate(self) -> None:
        with self._lock:
            if not self._enabled or self._paused:
                return
        frame = self._svc.flight.latest_frame(max_age_s=10.0)
        if not frame:
            return
        now = time.monotonic()
        cpu, gpu = frame.get("cpu_pct"), frame.get("gpu_util")
        ct, gt = frame.get("cpu_temp"), frame.get("gpu_temp")
        target = None
        fg3d = bool(frame.get("fg_name")) and frame["fg_name"].lower() in AUTOPILOT_3D_STEMS
        if isinstance(gpu, (int, float)) and gpu >= 55.0:
            self._regime = "gpu-heavy"
            target = "apex"
        elif fg3d:
            self._regime = "foreground-3d"
            target = "apex"
        elif isinstance(cpu, (int, float)) and isinstance(gpu, (int, float)) and cpu < 8.0 and gpu < 10.0:
            self._regime = "idle"
            if self._idle_since is None:
                self._idle_since = now
            if now - self._idle_since >= self.IDLE_NEED_S:
                target = "cryo"
        else:
            self._idle_since = None
            hot = (isinstance(ct, (int, float)) and ct >= 84.0) or (isinstance(gt, (int, float)) and gt >= 80.0)
            low_load = (not isinstance(cpu, (int, float)) or cpu < 30.0) and \
                       (not isinstance(gpu, (int, float)) or gpu < 30.0)
            if hot and low_load:
                self._regime = "thermal"
                target = "balanced"
            else:
                self._regime = "normal"
        if target and target != getattr(self._svc, "_stance", None) \
                and now - self._last_switch >= self.COOLDOWN_S:
            self._last_switch = now
            self._svc._apply_and_record(target, source="autopilot", query=f"[autopilot:{target}]")


class ProcessXRay:
    """On-demand single-process X-Ray (<10 ms class): live psutil + version.dll
    metadata + curated knowledge map. NEVER a fleet-wide Authenticode scan."""

    def __init__(self, service: Any):
        self._svc = service

    def _core_class(self, mask: int | None) -> str:
        topo = self._svc.topology()
        if mask is None:
            return "unknown"
        if topo.get("homogeneous", True):
            return "all-core (homogeneous silicon)"
        p, e = topo.get("p_mask", 0), topo.get("e_mask", 0)
        on_p, on_e = bool(mask & p), bool(mask & e)
        if on_p and not on_e:
            return "P-core affinity"
        if on_e and not on_p:
            return "E-core affinity"
        if on_p and on_e:
            return "hybrid (P+E) affinity"
        return "full mask"

    def xray(self, pid: int | None = None, name: str | None = None) -> dict[str, Any]:
        proc = None
        if pid is not None:
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                return {"ok": False, "summary": "Invalid PID."}
            if pid <= 4:
                return {"ok": False, "summary": f"PID {pid} is a system kernel process — X-Ray of kernel PIDs is not meaningful."}
            try:
                proc = psutil.Process(pid)
            except psutil.NoSuchProcess:
                return {"ok": False, "summary": f"PID {pid} is not running."}
            except psutil.AccessDenied:
                return {"ok": False, "summary": f"Access denied inspecting PID {pid}."}
            except Exception:
                return {"ok": False, "summary": f"PID {pid} is not accessible."}
        elif name:
            query = _stem(APP_ALIASES.get(name.strip().lower(), name.strip()))
            if not query:
                return {"ok": False, "summary": "X-Ray needs a PID or a process name."}
            matches = []
            try:
                for candidate in psutil.process_iter(["pid", "name"]):
                    if _stem(candidate.info.get("name") or "") == query:
                        matches.append(candidate)
            except Exception:
                pass
            if not matches:
                return {"ok": False, "summary": f"No running process matched '{name}'."}
            proc = matches[0]
        else:
            return {"ok": False, "summary": "X-Ray needs a PID or a process name."}

        pname = f"PID {proc.pid}"
        try:
            with proc.oneshot():
                pname = proc.name()
                try:
                    exe = proc.exe()
                except Exception:
                    exe = None
                try:
                    cmdline = " ".join(proc.cmdline())
                except Exception:
                    cmdline = ""
                rss = proc.memory_info().rss
                threads = proc.num_threads()
                try:
                    prio_raw = proc.nice()
                except Exception:
                    prio_raw = None
                established = None
                listening: list[int] = []
                try:
                    conn_fn = getattr(proc, "net_connections", None) or proc.connections
                    conns = conn_fn(kind="inet")
                    established = sum(1 for c in conns if c.status == "ESTABLISHED")
                    listening = sorted({int(c.laddr.port) for c in conns
                                        if c.status == "LISTEN" and getattr(c, "laddr", None)})[:12]
                except Exception:
                    pass
                parent = None
                try:
                    pproc = proc.parent()
                    parent = {"pid": pproc.pid, "name": pproc.name()} if pproc is not None \
                        else {"pid": 0, "name": "System (kernel parent)"}
                except Exception:
                    parent = {"pid": None, "name": "unknown (access denied)"}
        except psutil.NoSuchProcess:
            return {"ok": False, "summary": "Process exited during X-Ray."}
        except psutil.AccessDenied:
            return {"ok": False, "summary": f"Access denied inspecting {pname}."}

        cpu_pct = None
        try:
            observer = getattr(self._svc, "observer", None)
            if observer is not None:
                snap = observer.snapshot()
                for row in (snap.get("system") or {}).get("processes") or []:
                    try:
                        if int(row.get("pid") or -1) == proc.pid:
                            cpu_pct = row.get("cpu_percent")
                            break
                    except (TypeError, ValueError):
                        continue
        except Exception:
            pass

        affinity_hex = None
        ecoqos = None
        if os.name == "nt":
            handle = _open_proc_steering(proc.pid)
            if handle:
                try:
                    cur, _allowed = _get_affinity(handle)
                    if cur is not None:
                        affinity_hex = _mask_hex(cur)
                    eco = _get_ecoqos(handle)
                    if eco is not None:
                        ecoqos = eco
                finally:
                    kernel32.CloseHandle(handle)

        company, description = _version_metadata(exe)
        stem = _stem(pname)
        role, impact, risk = PROCESS_KNOWLEDGE.get(stem, (
            "Unrecognized application — verify the publisher before acting.",
            "Unknown impact; inspect the X-Ray details first.", "unknown"))
        blocked, reason = self._svc.is_protected_process(proc.pid, pname, cmdline)
        return {
            "ok": True, "pid": proc.pid, "name": pname,
            "description": description, "publisher": company, "exe_path": exe,
            "cmdline_preview": (cmdline or "")[:160], "parent": parent,
            "memory_mib": round(rss / 1048576.0, 1), "cpu_percent": cpu_pct, "threads": threads,
            "priority": _PRIO_LABELS.get(prio_raw, str(prio_raw) if prio_raw is not None else None),
            "ecoqos": ecoqos, "affinity_hex": affinity_hex, "core_class": self._core_class(int(affinity_hex, 16) if affinity_hex else None),
            "open_connections_count": established, "listening_ports": listening,
            "role_summary": role, "kill_impact": impact,
            "kill_safe": (risk == "safe" and not blocked), "kill_risk": risk,
            "protected": blocked, "protection_reason": reason,
            "summary": f"{pname} (PID {proc.pid}) — {role}"
                       + (f" · Publisher: {company}" if company else "")
                       + (" · PROTECTED: " + reason if blocked else f" · Kill risk: {risk}"),
        }


class AncillaService:
    """Out-of-the-box local PC AI & Hands-Free Voice Manager for Deus Task Manager."""

    def __init__(self, observer: Any = None, fans: Any = None, gpu: Any = None,
                 exe_path: Path | None = None, model_path: Path | None = None):
        self.observer = observer
        self.fans = fans
        self.gpu = gpu
        self.token = secrets.token_urlsafe(24)

        cand_exe = exe_path or (HERE / "ancilla_bin" / "deus_ancilla.exe")
        if not cand_exe.is_file():
            alt = HERE / "deus_ancilla.exe"
            if alt.is_file():
                cand_exe = alt
        cand_mdl = model_path or (HERE / "ancilla_v1.deus")

        self.engine = AncillaEngineWorker(cand_exe, cand_mdl)
        self._events_lock = threading.Lock()
        self._seq = 0
        self._recent_events: collections.deque[dict[str, Any]] = collections.deque(maxlen=35)

        self._frozen_lock = threading.Lock()
        self._frozen_cache: list[dict[str, Any]] = []
        self._frozen_cached_at = 0.0
        self._total_windows_checked = 0

        self._voice_lock = threading.Lock()
        self._voice_proc: subprocess.Popen[str] | None = None
        self._voice_thread: threading.Thread | None = None
        self._voice_mode = "direct"  # "direct" (no wake word needed) or "wake_only"
        self._voice_status = "IDLE"
        self._voice_error: str | None = None
        self._last_voice_transcript: str = ""
        self._last_voice_at: str | None = None

        # ---- Ancilla v2: base-state stance engine / recorder / autopilot / X-Ray ----
        self._stance: str | None = None
        self._mode_lock = threading.Lock()
        self._normal_mode = False
        self._restore_pending = False
        self._baseline: dict[str, Any] | None = None      # captured ONCE before first modification
        self._touched: dict[int, dict[str, Any]] = {}    # pid -> original affinity/ecoqos/priority
        self._respect_manual_gpu = True                  # manual GPU offsets/power are NEVER clobbered by default
        self._gpu_policy_lock = threading.Lock()
        self._gpu_policy_revision = 0
        self._gpu_job: dict[str, Any] | None = None
        self._include_hygiene = False                    # workload hygiene is opt-in & separately receipted
        self._last_receipt: dict[str, Any] | None = None
        self._last_stance_at: str | None = None
        self._bench_paused = False
        self._topo_cache: dict[str, Any] | None = None
        self._schemes_cache: dict[str, str] = {}
        self._schemes_at = 0.0
        self._readback_cache: dict[str, Any] | None = None
        self._readback_at = 0.0
        self._timer_worker = TimerResolutionWorker()
        self.flight = FlightRecorder(self)
        self.autopilot = Autopilot(self)
        self.xray = ProcessXRay(self)
        self._unified_lock = threading.Lock()
        self._unified_gen = 0
        self._unified_stop = threading.Event()
        self._unified_thread: threading.Thread | None = None
        self._unified_state: dict[str, Any] = {
            "active": False,
            "phase": "IDLE",
            "profile": None,
            "job_id": None,
            "started_at": None,
            "finished_at": None,
            "error": None,
            "cpu_summary": None,
            "ram_audit": None,
            "gpu_summary": None,
            "candidate": None,
            "applied": None,
            "boundaries": list(NON_TUNED_BOUNDARIES),
        }
        if os.name == "nt":
            self._scheme_names(force=True)  # discover/validate installed power GUIDs once at init

    def play_boot_roar(self) -> dict[str, Any]:
        """Play the BrainSlayer combat roar asynchronously via Windows winsound.

        Used on localhost launch when Chromium suspends Web Audio autoplay before the
        first user click. Never blocks and never raises.
        """
        if self._bench_paused:
            return {"ok": False, "played": False, "reason": "0-FX BENCH mode active"}
        wav_path = resolve_roar_wav(HERE)
        if wav_path is None:
            return {"ok": False, "played": False, "reason": "brainslayer_roar.wav not found"}
        if os.name != "nt" or winsound is None:
            return {"ok": False, "played": False, "reason": "winsound requires Windows"}
        try:
            winsound.PlaySound(
                str(wav_path),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
            return {"ok": True, "played": True, "file": wav_path.name}
        except Exception as exc:
            return {"ok": False, "played": False, "reason": f"{type(exc).__name__}: {exc}"}

    def stop(self) -> None:
        with self._unified_lock:
            self._unified_gen += 1
            self._unified_stop.set()
            ut = self._unified_thread
        if ut is not None and ut.is_alive():
            try:
                ut.join(timeout=3.0)
            except Exception:
                pass
        self.stop_voice()
        try:
            self.autopilot.stop()
        except Exception:
            pass
        try:
            self.flight.stop()
        except Exception:
            pass
        self._timer_worker.teardown()  # clean same-thread timeEndPeriod teardown
        self.engine.unload()

    # ---- Ancilla v2: topology & base-state readback (in-process Win32, zero subprocesses) ----
    def topology(self) -> dict[str, Any]:
        if self._topo_cache is not None:
            return self._topo_cache
        topo = _hybrid_cpu_topology()
        if topo.get("homogeneous") and self.observer is not None:
            # extended_observer.providers.topology fallback (defensive shape probing:
            # providers may be an attribute object or the v3 schema's dict)
            try:
                ext = getattr(self.observer, "extended_observer", None)
                providers = getattr(ext, "providers", None) if ext is not None else None
                candidate = None
                if isinstance(providers, dict):
                    candidate = providers.get("topology")
                elif providers is not None:
                    candidate = getattr(providers, "topology", None)
                if callable(candidate):
                    try:
                        candidate = candidate()
                    except Exception:
                        candidate = None
                if isinstance(candidate, dict) and candidate.get("status") == "READY":
                    data = candidate.get("data")
                    if isinstance(data, dict):
                        p = data.get("performance_mask") or data.get("p_mask") or data.get("p_cores_mask")
                        e = data.get("efficiency_mask") or data.get("e_mask") or data.get("e_cores_mask")
                        if isinstance(p, int) and isinstance(e, int) and p and e:
                            topo = {"homogeneous": False, "p_mask": p, "e_mask": e,
                                    "p_count": _popcount(p), "e_count": _popcount(e), "source": "observer-topology"}
            except Exception:
                pass
        self._topo_cache = topo
        return topo

    def _scheme_names(self, force: bool = False) -> dict[str, str]:
        now = time.monotonic()
        if not force and self._schemes_cache and now - self._schemes_at < 60.0:
            return self._schemes_cache
        raw, _active = _installed_power_schemes()
        if raw:
            std_labels = {guid: friendly for friendly, guid in STANDARD_POWER_SCHEMES.items()}
            self._schemes_cache = {guid: (name or std_labels.get(guid) or guid[:8])
                                   for guid, name in raw.items()}
            self._schemes_at = now
        return self._schemes_cache

    def _prune_touched(self) -> None:
        for pid, entry in list(self._touched.items()):
            try:
                proc = psutil.Process(pid)
                if proc.create_time() != entry.get("created") or not proc.is_running():
                    self._touched.pop(pid, None)
            except psutil.NoSuchProcess:
                self._touched.pop(pid, None)
            except psutil.Error:
                continue

    def _read_base_state(self) -> dict[str, Any]:
        self._prune_touched()
        state: dict[str, Any] = {"stance": self._stance, "power_scheme": None, "power_scheme_guid": None,
                                 "timer_ms": _timer_ms_now(), "topology": self.topology(),
                                 "ecoqos_pids": [], "steered_pids": sorted(self._touched.keys()),
                                 "gpu_power_w": None, "gpu_core_offset_mhz": None,
                                 "gpu_controller_state": "NO_BROKER" if self.gpu is None else "UNKNOWN"}
        if os.name == "nt":
            guid = _active_power_guid()
            state["power_scheme_guid"] = guid
            if guid:
                state["power_scheme"] = self._scheme_names().get(guid)
            eco: list[int] = []
            for pid in list(self._touched):
                handle = _open_proc_steering(pid)
                if not handle:
                    continue
                try:
                    if _get_ecoqos(handle):
                        eco.append(pid)
                finally:
                    kernel32.CloseHandle(handle)
            state["ecoqos_pids"] = sorted(eco)
        if self.gpu is not None:
            try:
                with self._gpu_policy_lock:
                    snapshot = self.gpu.snapshot() or {}
                    observed = self._controller_state(snapshot)
                    state["gpu_controller_state"] = observed
                    job = self._gpu_job
                    if (job and observed in GPU_JOB_STATES
                            and job["id"] == (snapshot.get("controller") or {}).get("id")):
                        job["state"] = observed
                sample = snapshot.get("sample") or {}
                if sample.get("available"):
                    power = sample.get("power") or {}
                    offset = sample.get("core_offset") or {}
                    if isinstance(power.get("current_w"), (int, float)):
                        state["gpu_power_w"] = power["current_w"]
                    if isinstance(offset.get("current"), (int, float)):
                        state["gpu_core_offset_mhz"] = offset["current"]
            except Exception:
                pass
        return state

    def _read_base_state_cached(self, ttl: float = 1.5) -> dict[str, Any]:
        now = time.monotonic()
        if self._readback_cache is not None and now - self._readback_at < ttl:
            return self._readback_cache
        value = self._read_base_state()
        self._readback_cache = value
        self._readback_at = now
        return value

    # ---- Ancilla v2: base-state stance application (explicitly separate from hygiene) ----
    def _resolve_scheme(self, stance: str) -> tuple[str | None, str | None]:
        schemes = self._scheme_names()
        lowered = {name.lower(): guid for guid, name in schemes.items()}
        for friendly in STANCE_POWER_CHAIN.get(stance, ()):
            # Standard GUID first: hosts can carry duplicate OEM schemes with the
            # same friendly name; the owner-task standard GUID is authoritative.
            std = STANDARD_POWER_SCHEMES.get(friendly)
            if std and std in schemes:
                return std, schemes.get(std)
            for key, guid in lowered.items():
                if friendly in key:
                    return guid, schemes.get(guid)
        return None, None

    def _base_power_step(self, stance: str) -> dict[str, Any]:
        if os.name != "nt":
            return {"part": "power", "ok": False, "note": "Power schemes require Windows."}
        guid, name = self._resolve_scheme(stance)
        if not guid:
            return {"part": "power", "ok": False, "note": f"No installed power scheme matched the '{stance}' chain."}
        current = _active_power_guid()
        if current == guid:
            return {"part": "power", "ok": True, "from": current, "to": guid,
                    "note": f"Power scheme already '{name}'."}
        try:
            rc = powrprof.PowerSetActiveScheme(None, ctypes.byref(_guid_to_ctype(guid)))
        except Exception as exc:
            return {"part": "power", "ok": False, "note": f"PowerSetActiveScheme failed: {exc}"}
        if rc != 0:
            return {"part": "power", "ok": False, "note": f"PowerSetActiveScheme returned {rc}."}
        self._scheme_names(force=True)
        verify = _active_power_guid()
        return {"part": "power", "ok": verify == guid, "from": current, "to": guid,
                "note": f"Power scheme -> '{name}'." + ("" if verify == guid else f" Readback shows '{verify}' — verifying failed.")}

    def _base_timer_step(self, stance: str) -> dict[str, Any]:
        if stance == "apex":
            ok = self._timer_worker.set_period(True)
            note = "Kernel timer -> 1.0 ms requested via timeBeginPeriod(1) on the dedicated timer thread."
        else:
            ok = self._timer_worker.set_period(False)
            note = "Kernel timer 1.0 ms lock released via timeEndPeriod(1) on the dedicated timer thread."
        return {"part": "timer", "ok": ok, "note": note if ok else "Timer change not confirmed.",
                "target_ms": 1.0 if stance == "apex" else None}

    def _process_originals(self, proc) -> dict[str, Any]:
        created = proc.create_time()
        entry = self._touched.get(proc.pid)
        if entry is None or entry["created"] != created:
            return {"created": created}
        return entry

    def _steer_process(self, pid: int, eco: bool, mask: int | None = None) -> bool:
        """Only change settings we can restore, and remember only successful writes."""
        if pid <= 4:
            return False
        handle = _open_proc_steering(pid)
        if not handle:
            return False
        try:
            entry = self._process_originals(psutil.Process(pid))
            changed = False
            if mask is not None:
                cur, _ = _get_affinity(handle)
                if cur and _set_affinity(handle, mask):
                    entry.setdefault("affinity", cur)
                    self._touched[pid] = entry
                    changed = True
            state = _throttling_state(handle)
            if state is not None and _set_ecoqos(handle, eco):
                bit = PROCESS_POWER_THROTTLING_EXECUTION_SPEED
                # False is explicitly disabled. None is Windows-managed.
                entry.setdefault("ecoqos", bool(state.StateMask & bit) if state.ControlMask & bit else None)
                self._touched[pid] = entry
                changed = True
            return changed
        except (psutil.Error, OSError):
            return False
        finally:
            kernel32.CloseHandle(handle)

    def _bloat_candidates(self, min_rss_mib: float = 120.0, cap: int = 24) -> tuple[list[tuple[int, str, int]], int | None]:
        """On-demand enumeration (stance apply is user-triggered, never a background loop)."""
        self._prune_touched()
        fg = _foreground_pid() if os.name == "nt" else None
        protected = self._protected_pids()
        out: list[tuple[int, str, int]] = []
        try:
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    pid = int(p.info["pid"])
                    minfo = p.info.get("memory_info")
                    rss = int(minfo.rss) if minfo else 0
                    if rss < min_rss_mib * 1048576:
                        continue
                    if pid in protected or pid == fg:
                        continue
                    cmdline_str = ""
                    try:
                        cmdline_str = " ".join(p.cmdline())
                    except Exception:
                        pass
                    blocked, _reason = self.is_protected_process(pid, p.info.get("name") or "", cmdline_str)
                    if blocked:
                        continue
                    out.append((pid, str(p.info.get("name") or "?"), rss))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception:
            pass
        out.sort(key=lambda item: item[2], reverse=True)
        return out[:cap], fg

    def _restore_touched_processes(self) -> list[int]:
        restored: list[int] = []
        for pid, entry in list(self._touched.items()):
            try:
                proc = psutil.Process(pid)
                if proc.create_time() != entry["created"]:
                    # Never apply an exited process's settings to a reused PID.
                    self._touched.pop(pid)
                    continue
                if "affinity" in entry or "ecoqos" in entry:
                    handle = _open_proc_steering(pid)
                    if handle:
                        try:
                            if proc.is_running():
                                if "affinity" in entry and _set_affinity(handle, entry["affinity"]):
                                    del entry["affinity"]
                                if "ecoqos" in entry and _set_ecoqos(handle, entry["ecoqos"]):
                                    del entry["ecoqos"]
                        finally:
                            kernel32.CloseHandle(handle)
                if "priority" in entry:
                    proc.nice(entry["priority"])
                    del entry["priority"]
                if len(entry) == 1:  # Only creation time remains.
                    self._touched.pop(pid)
                    restored.append(pid)
            except psutil.NoSuchProcess:
                self._touched.pop(pid, None)
            except (psutil.Error, OSError):
                continue  # Retain unresolved originals for a later retry.
        return restored

    def _base_topology_step(self, stance: str) -> dict[str, Any]:
        if os.name != "nt":
            return {"part": "topology", "ok": False, "note": "Topology steering requires Windows."}
        topo = self.topology()
        result: dict[str, Any] = {"part": "topology", "ok": True, "steered": [], "note": ""}
        if stance == "balanced":
            restored = self._restore_touched_processes()
            result["steered"] = restored
            result["ok"] = not self._touched
            result["note"] = f"Restored {len(restored)} previously steered process(es). {len(self._touched)} pending."
            return result
        candidates, fg = self._bloat_candidates()
        if not candidates:
            result["note"] = "No background bloat candidates (rss > 120 MiB, non-protected, non-foreground)."
            return result
        steered: list[int] = []
        if stance == "apex" and not topo.get("homogeneous"):
            e_mask, p_mask = int(topo["e_mask"]), int(topo["p_mask"])
            for pid, _name, _rss in candidates:
                if self._steer_process(pid, True, e_mask):
                    steered.append(pid)
            if fg and fg > 4:
                fg_name = ""
                fg_cmd = ""
                try:
                    fg_proc = psutil.Process(fg)
                    fg_name = fg_proc.name()
                    fg_cmd = " ".join(fg_proc.cmdline())
                except Exception:
                    pass
                blocked_fg, _r = self.is_protected_process(fg, fg_name, fg_cmd)
                if fg_name and not blocked_fg and self._steer_process(fg, False, p_mask):
                    steered.append(fg)
            result["note"] = (f"Background steering applied to {len([p for p in steered if p != fg])} PID(s). "
                              + ("Foreground steering applied." if fg in steered else "No foreground steering."))
        else:
            for pid, _name, _rss in candidates:
                if self._steer_process(pid, True):
                    steered.append(pid)
            result["note"] = ("Homogeneous silicon: EcoQoS execution-speed throttling on "
                              f"{len(steered)} background bloat PID(s) — no E-core mask exists to steer to."
                              if stance == "apex" else
                              f"EcoQoS enabled on {len(steered)} heavy background user process(es) (cool efficiency).")
        result["steered"] = steered
        return result

    @staticmethod
    def _controller_state(snapshot: dict[str, Any]) -> str:
        state = (snapshot.get("controller") or {}).get("state")
        return state if isinstance(state, str) and state else "UNKNOWN"

    def _gpu_policy(self, locked: bool | None = None) -> int:
        """Capture the policy for a stance, optionally applying an explicit user choice."""
        with self._gpu_policy_lock:
            if locked is not None:
                if not isinstance(locked, bool):
                    raise ValueError("respect_manual_gpu must be a boolean")
                if locked != self._respect_manual_gpu:
                    self._respect_manual_gpu = locked
                    self._gpu_policy_revision += 1
            return self._gpu_policy_revision

    def _automation_blocked(self) -> bool:
        guard = getattr(self, "automation_busy", None)
        return bool(guard()) if callable(guard) else False

    def _require_manual_tuning_access(self) -> None:
        if self._automation_blocked():
            raise RuntimeError("Automatic GPU tuning owns performance controls. Stop it first or use its Reset action.")

    def request_gpu_control(self, value: dict[str, Any]) -> dict[str, Any]:
        """Forward the authenticated dashboard command unchanged to its existing broker."""
        self._require_manual_tuning_access()
        if self.gpu is None:
            raise RuntimeError("No GPU controller configured")
        if not isinstance(value, dict) or value.get("action") not in ("apply", "preset", "tune", "reset", "fan_max", "fan_auto", "fan_curve"):
            return self.gpu.request(value)
        with self._gpu_policy_lock:
            return self._submit_gpu_job(value, manual=True)

    def _submit_gpu_job(self, value: dict[str, Any], *, manual: bool) -> dict[str, Any]:
        """Caller holds the policy lock. The broker retains all admission checks."""
        reply = self.gpu.request(value)
        if isinstance(reply, dict) and reply.get("state") == "QUEUED":
            if manual and not self._respect_manual_gpu:
                self._respect_manual_gpu = True
                self._gpu_policy_revision += 1
            action = value["action"]
            profile = value.get("profile") if action in ("preset", "tune") else None
            job_id = reply.get("id")
            self._gpu_job = None
            if isinstance(job_id, str) and job_id:
                self._gpu_job = {"id": job_id, "state": "QUEUED", "action": action,
                                 "profile": "Stock" if action == "reset" else profile}
            self._readback_cache = None
        return reply

    def _base_gpu_step(self, stance: str) -> str:
        if self._respect_manual_gpu:
            return ("Manual GPU settings LOCKED — GPU base state untouched. Uncheck 'Lock Manual GPU Settings' "
                    "to let AI stances link GPU power ceilings.")
        if self.gpu is None:
            return "No GPU controller wired into this service process — GPU untouched."
        try:
            state = self._controller_state(self.gpu.snapshot() or {})
        except Exception:
            state = "UNKNOWN"
        if state not in GPU_PRESET_READY:
            note = f"GPU unlocked. Controller state '{state}'. No GPU preset requested."
            if state in {"NOT_ENABLED", "STOPPED", "UNAVAILABLE", "CONTROLLER_FAILED", "ENABLE_CANCELLED_OR_FAILED"}:
                note += " Enable the controller on Tuner & Fans, approve Windows, then select the stance again."
            return note
        preset = STANCE_GPU_PRESET[stance]
        try:
            job = self._submit_gpu_job({"action": "preset", "profile": preset, "acknowledge_risk": True},
                                       manual=False)
        except Exception as exc:
            return f"GPU preset '{preset}' was rejected: {exc}"
        fraction = {"Stock": 100, "Developing": 80, "Quiet": 70}[preset]
        if not isinstance(job, dict) or job.get("state") != "QUEUED":
            return f"GPU preset '{preset}' queue acknowledgement unavailable. Check controller status."
        return (f"GPU preset '{preset}' queued. Requested {fraction}% factory power ceiling, "
                "stock clocks and firmware auto fans. Await controller readback.")

    def _run_hygiene_pass(self) -> dict[str, Any]:
        """Workload hygiene — explicitly SEPARATE from base-state tuning (own receipt)."""
        fg = _foreground_pid() if os.name == "nt" else None
        protected = self._protected_pids()
        trimmed = lowered = 0
        reclaimed = 0
        pids: list[int] = []
        try:
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                if len(pids) >= 32:
                    break
                try:
                    pid = int(p.info["pid"])
                    minfo = p.info.get("memory_info")
                    rss = int(minfo.rss) if minfo else 0
                    if rss < 40 * 1048576:
                        continue
                    if pid in protected or pid == fg:
                        continue
                    cmdline_str = ""
                    try:
                        cmdline_str = " ".join(p.cmdline())
                    except Exception:
                        pass
                    blocked, _reason = self.is_protected_process(pid, p.info.get("name") or "", cmdline_str)
                    if blocked:
                        continue
                    entry = self._process_originals(p)
                    priority = p.nice()
                    if _empty_process_working_set(pid):
                        trimmed += 1
                        try:
                            after = psutil.Process(pid).memory_info().rss
                        except Exception:
                            after = rss
                        reclaimed += max(0, rss - after)
                    p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
                    entry.setdefault("priority", priority)
                    self._touched[pid] = entry
                    lowered += 1
                    pids.append(pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception:
            pass
        return {"ok": True, "trimmed": trimmed, "priority_lowered": lowered,
                "reclaimed_mib": round(reclaimed / 1048576.0, 1), "pids": pids,
                "note": "Workload hygiene (RAM trim + BELOW_NORMAL priority) — separate from base-state tuning; priority originals are restorable."}

    def apply_stance(self, stance: str, respect_manual_gpu: bool | None = None,
                     include_hygiene: bool | None = None, source: str = "command") -> dict[str, Any]:
        with self._mode_lock:
            if self._automation_blocked():
                return {"ok": False, "summary": "Automatic GPU tuning is running. Conflicting stance change skipped."}
            # An evaluation may already be in flight when the user selects Normal.
            if source == "autopilot" and not self.autopilot.is_enabled():
                return {"ok": False, "summary": "Autopilot disabled. Skipped pending stance."}
            return self._apply_stance_locked(stance, respect_manual_gpu, include_hygiene, source)

    def _apply_stance_locked(self, stance, respect_manual_gpu, include_hygiene, source):
        t0 = time.perf_counter()
        stance = str(stance or "").strip().lower()
        if stance not in {"apex", "balanced", "cryo"}:
            return {"ok": False, "summary": f"Unknown stance '{stance}' — choose apex, balanced or cryo."}
        gpu_revision = self._gpu_policy(respect_manual_gpu)
        self._normal_mode = False
        if include_hygiene is not None:
            self._include_hygiene = bool(include_hygiene)
        before = self._read_base_state()
        if self._baseline is None:
            self._baseline = {"power_scheme_guid": before.get("power_scheme_guid"),
                              "power_scheme": before.get("power_scheme"),
                              "timer_ms": before.get("timer_ms"),
                              "captured_at": _utc_iso()}
        steps = [self._base_power_step(stance), self._base_timer_step(stance), self._base_topology_step(stance)]
        # A lock change must not authorize a stance that was already in flight.
        # Serialize the final check and enqueue against a concurrent manual re-lock.
        with self._gpu_policy_lock:
            gpu_locked = self._respect_manual_gpu
            gpu_note = (self._base_gpu_step(stance) if gpu_revision == self._gpu_policy_revision
                        else "GPU lock changed during this stance. No GPU preset requested.")
        hygiene_receipt = self._run_hygiene_pass() if self._include_hygiene else None
        after = self._read_base_state()
        receipt = {"stance": stance, "source": source, "before": before, "after": after,
                   "gpu_note": gpu_note, "non_tuned_boundaries": list(NON_TUNED_BOUNDARIES),
                   "steps": steps, "respect_manual_gpu": gpu_locked,
                   "include_hygiene": self._include_hygiene,
                   "latency_us": int((time.perf_counter() - t0) * 1_000_000)}
        if hygiene_receipt:
            receipt["hygiene_receipt"] = hygiene_receipt
        self._stance = stance
        self._last_receipt = receipt
        self._last_stance_at = _utc_iso()
        self._readback_cache = None
        parts = [f"Stance '{stance}' applied (base-state tuning, not workload hygiene)."]
        parts.extend(step["note"] for step in steps if step.get("note"))
        if hygiene_receipt:
            parts.append(f"Hygiene (separate): trimmed {hygiene_receipt['trimmed']} working set(s), "
                         f"lowered {hygiene_receipt['priority_lowered']} priority class(es), "
                         f"reclaimed ~{hygiene_receipt['reclaimed_mib']} MiB.")
        parts.append(gpu_note)
        return {"ok": True, "summary": " ".join(parts), "base_state_receipt": receipt,
                "hygiene_receipt": hygiene_receipt}

    def _apply_and_record(self, stance: str, source: str = "command", query: str | None = None) -> dict[str, Any]:
        result = self.apply_stance(stance, source=source)
        receipt = result.get("base_state_receipt")
        return self._record_event({
            "ok": bool(result.get("ok")), "source": source, "query": query or f"[stance:{stance}]",
            "decision": "EXECUTE" if result.get("ok") else "ACTION_REFUSED",
            "intent": "set_stance", "confidence": 1.0,
            "latency_us": int((receipt or {}).get("latency_us", 0)),
            "slots": {"stance": stance}, "message": result.get("summary", ""),
            "result": {"ok": bool(result.get("ok")), "base_state_receipt": receipt,
                       "hygiene_receipt": result.get("hygiene_receipt")},
        })

    def set_normal_mode(self) -> dict[str, Any]:
        """Stop policy-driven changes and unwind only Ancilla's CPU settings."""
        with self._mode_lock:
            self._require_manual_tuning_access()
            self.autopilot.disable()
            self._include_hygiene = False
            return self._restore_cpu_locked(normal=True)

    def restore_baseline(self) -> dict[str, Any]:
        with self._mode_lock:
            self._require_manual_tuning_access()
            if self._baseline is None:
                return {"ok": False, "summary": "No pre-tune baseline captured yet — nothing to restore.",
                        "base_state_receipt": None}
            return self._restore_cpu_locked(normal=False)

    def _restore_cpu_locked(self, *, normal: bool) -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        baseline = self._baseline
        if baseline is not None or self._stance is not None:
            guid = (baseline or {}).get("power_scheme_guid")
            if os.name == "nt":
                try:
                    if not guid:
                        raise ValueError("No saved Windows power scheme")
                    if _active_power_guid() != guid:
                        rc = powrprof.PowerSetActiveScheme(None, ctypes.byref(_guid_to_ctype(guid)))
                        if rc != 0:
                            raise OSError(f"PowerSetActiveScheme returned {rc}")
                        if _active_power_guid() != guid:
                            raise OSError("Windows did not confirm the saved scheme")
                    steps.append({"part": "power", "ok": True, "note": "Saved Windows power scheme verified."})
                except Exception as exc:
                    steps.append({"part": "power", "ok": False, "note": f"Power restore failed: {exc}."})
            released = self._timer_worker.set_period(False)
            steps.append({"part": "timer", "ok": released,
                          "note": "Timer request released." if released else "Timer release unconfirmed."})
        if self._touched:
            restored = self._restore_touched_processes()
            steps.append({"part": "processes", "ok": not self._touched,
                          "note": f"Restored {len(restored)} process(es). {len(self._touched)} pending.",
                          "pending_pids": sorted(self._touched)})
        ok = all(step["ok"] for step in steps)
        self._restore_pending = not ok
        self._normal_mode = normal and ok
        if ok:
            self._stance = None
            # The next tuning session must capture any subsequent Windows/user changes.
            self._baseline = None
        self._readback_cache = None
        receipt = {"stance": self._stance, "source": "normal" if normal else "restore",
                   "before": None, "after": self._read_base_state(),
                   "gpu_note": "No GPU command sent.", "respect_manual_gpu": self._respect_manual_gpu,
                   "non_tuned_boundaries": list(NON_TUNED_BOUNDARIES), "steps": steps,
                   "baseline": baseline, "include_hygiene": self._include_hygiene}
        self._last_receipt = receipt
        self._last_stance_at = _utc_iso()
        summary = ("Normal mode active. Windows manages CPU scheduling." if ok else
                   "Normal mode incomplete. Retry to restore the remaining CPU settings.") if normal else (
                   "Baseline restored. Stance cleared." if ok else "Baseline restore incomplete. Retry restore.")
        if normal:
            summary += " Autopilot and workload hygiene off. No GPU command sent."
        return {"ok": ok, "summary": " ".join([summary] + [step["note"] for step in steps]),
                "normal_mode": self._normal_mode, "restore_pending": self._restore_pending,
                "base_state_receipt": receipt}

    def ram_audit(self) -> dict[str, Any]:
        """Read-only RAM & SMBIOS DIMM audit; never writes BIOS/XMP or timings."""
        total_b = avail_b = used_b = pct = None
        vm_ok = False
        try:
            vm = psutil.virtual_memory()
            total_b = int(vm.total)
            avail_b = int(vm.available)
            used_b = max(0, total_b - avail_b)
            pct = round((used_b / total_b) * 100.0, 1) if total_b > 0 else None
            vm_ok = total_b > 0
        except (psutil.Error, OSError):
            pass

        inv = {}
        if self.observer is not None:
            try:
                snap = self.observer.snapshot() or {}
                inv = (snap.get("system") or {}).get("hardware_inventory") or {}
            except Exception:
                inv = {}
        mem_prov = ((inv.get("providers") or {}).get("memory") or {}) if isinstance(inv, dict) else {}
        mem_status = mem_prov.get("status")
        mem_data = (mem_prov.get("data") or {}) if isinstance(mem_prov, dict) else {}
        raw_slots = mem_data.get("slots") if isinstance(mem_data, dict) else None
        dimms: list[dict[str, Any]] = []
        cfg_speeds: list[int | float] = []
        rated_speeds: list[int | float] = []
        unit = "MT/s"
        if isinstance(raw_slots, list):
            for slot in raw_slots:
                if not isinstance(slot, dict):
                    continue
                occupancy = slot.get("occupancy") or "UNKNOWN"
                rated = slot.get("rated_speed_raw")
                configured = slot.get("configured_speed_raw")
                s_unit = slot.get("speed_unit") or "MT/s"
                if occupancy == "POPULATED" and s_unit:
                    unit = s_unit
                valid_rated = not isinstance(rated, bool) and isinstance(rated, (int, float)) and rated > 0
                valid_cfg = not isinstance(configured, bool) and isinstance(configured, (int, float)) and configured > 0
                underclocked = occupancy == "POPULATED" and valid_rated and valid_cfg and configured < rated
                if occupancy == "POPULATED":
                    if valid_cfg:
                        cfg_speeds.append(configured)
                    if valid_rated:
                        rated_speeds.append(rated)
                dimms.append({
                    "device_locator": slot.get("device_locator"),
                    "occupancy": occupancy,
                    "capacity_bytes": slot.get("capacity_bytes"),
                    "memory_type": slot.get("memory_type"),
                    "manufacturer": slot.get("manufacturer"),
                    "part_number": slot.get("part_number"),
                    "rated_speed_raw": rated,
                    "configured_speed_raw": configured,
                    "speed_unit": s_unit,
                    "configured_voltage_mv": slot.get("configured_voltage_mv"),
                    "xmp_underclocked": underclocked,
                })

        inventory_available = bool(dimms) and mem_status in ("READY", "PARTIAL")
        populated_count = sum(1 for d in dimms if d["occupancy"] == "POPULATED")
        reported_slots = mem_data.get("reported_slots") if isinstance(mem_data, dict) else None
        if reported_slots is None and dimms:
            reported_slots = len(dimms)
        any_underclocked = any(d["xmp_underclocked"] for d in dimms)
        min_cfg = min(cfg_speeds) if cfg_speeds else None
        max_rated = max(rated_speeds) if rated_speeds else None
        if not inventory_available:
            xmp_note = "Unavailable"
        elif any_underclocked and min_cfg is not None and max_rated is not None:
            xmp_note = (f"BIOS XMP/EXPO underclocked: configured {min_cfg} < rated {max_rated} {unit}. "
                        "Enable XMP/EXPO in motherboard BIOS/UEFI (not writable from Windows).")
        elif cfg_speeds:
            xmp_note = f"Running at rated speed ({max(cfg_speeds)} {unit}). DDR5 timings/XMP are BIOS-only."
        else:
            xmp_note = "Unavailable"
        return {
            "available": vm_ok,
            "total_bytes": total_b,
            "available_bytes": avail_b,
            "used_bytes": used_b,
            "used_percent": pct,
            "inventory_status": mem_status if inventory_available else "Unavailable",
            "dimms": dimms,
            "populated_slots": populated_count,
            "reported_slots": reported_slots,
            "configured_speed_raw": min_cfg,
            "rated_speed_raw": max_rated,
            "speed_unit": unit,
            "xmp_underclocked": any_underclocked,
            "xmp_note": xmp_note,
            "windows_tunable_note": (
                "Windows controls cover working-set hygiene trim and background process priority; "
                "BIOS/UEFI XMP/EXPO, DDR5 timings, and DIMM voltages cannot be modified from Windows."
            ),
            "non_tuned_boundaries": list(NON_TUNED_BOUNDARIES),
        }

    def unified_tune_state(self) -> dict[str, Any]:
        with self._unified_lock:
            return dict(self._unified_state)

    def _unified_cancelled(self, gen: int) -> bool:
        with self._unified_lock:
            return self._unified_stop.is_set() or self._unified_gen != gen

    def _set_unified_fields(self, gen: int, **fields: Any) -> bool:
        with self._unified_lock:
            if self._unified_gen != gen:
                return False
            self._unified_state.update(fields)
            return True

    def _submit_gpu_spaced(self, cmd: dict[str, Any], *, gen: int | None = None, manual: bool = True) -> dict[str, Any] | None:
        """Wait past GPUControl's command spacing/ack and submit under policy lock."""
        deadline = time.monotonic() + 6.0
        def _wait(delay: float) -> bool:
            if gen is not None:
                self._unified_stop.wait(delay)
                return not self._unified_cancelled(gen)
            time.sleep(delay)
            return True

        while True:
            if gen is not None and self._unified_cancelled(gen):
                return None
            last_req = getattr(self.gpu, "last_request", None)
            if isinstance(last_req, dict) and isinstance(last_req.get("at"), (int, float)):
                rem = 2.05 - (time.time() - last_req["at"])
                if rem > 0 and time.monotonic() < deadline:
                    if not _wait(min(0.25, rem)):
                        return None
                    continue
            with self._gpu_policy_lock:
                if gen is not None and self._unified_cancelled(gen):
                    return None
                try:
                    return self._submit_gpu_job(cmd, manual=manual)
                except ValueError as exc:
                    msg = str(exc)
                    retryable = ("Await prior command acknowledgment" in msg
                                 or "Prior command lacks acknowledgment" in msg
                                 or "Apex requires stock readback" in msg)
                    if retryable and time.monotonic() < deadline:
                        pass
                    else:
                        raise
            if not _wait(0.25):
                return None

    def run_unified_tune(self, options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Coordinated CPU Apex + RAM audit/hygiene + GPU Stock-prep & measured sweep/apply."""
        self._require_manual_tuning_access()
        opts = options if isinstance(options, dict) else {}
        profile = canonical_profile(opts.get("profile", APEX))
        if profile not in OWNER_WORKLOADS:
            raise ValueError("Choose Gaming, Math & Science, AI Work or Apex")
        if opts.get("acknowledge_risk") is not True:
            raise ValueError("Explicit risk acknowledgment (acknowledge_risk=True) required")
        if profile == APEX and opts.get("acknowledge_upper_power") is not True:
            raise ValueError("Apex requires explicit upper-power acknowledgment (acknowledge_upper_power=True)")
        auto_apply = opts.get("auto_apply", True)
        if not isinstance(auto_apply, bool):
            raise ValueError("auto_apply must be a boolean")
        include_hygiene = opts.get("include_hygiene")
        if include_hygiene is not None and not isinstance(include_hygiene, bool):
            raise ValueError("include_hygiene must be a boolean")
        respect_manual_gpu = opts.get("respect_manual_gpu")
        if respect_manual_gpu is not None and not isinstance(respect_manual_gpu, bool):
            raise ValueError("respect_manual_gpu must be a boolean")

        if self.gpu is None:
            raise ValueError("No GPU controller configured")
        with self._unified_lock:
            if self._unified_state["active"] or (self._unified_thread is not None and self._unified_thread.is_alive()):
                raise RuntimeError("Unified Auto-Tune is already running")
        snap = self.gpu.snapshot() or {}
        ctrl_state = self._controller_state(snap)
        if ctrl_state not in GPU_PRESET_READY:
            raise ValueError(f"Enable the GPU controller first (current state: {ctrl_state})")
        conflicts = competing_controller()
        if conflicts:
            raise ValueError("Close competing GPU controllers first: " + ", ".join(sorted(set(conflicts))))
        sample = snap.get("sample") or {}
        if not sample.get("available"):
            raise ValueError("Live GPU telemetry required")
        temp = sample.get("temperature_c")
        if isinstance(temp, bool) or not isinstance(temp, (int, float)) or not math.isfinite(temp) or not 0 < temp < 65:
            raise ValueError("GPU temperature must be below 65 C before tuning")
        if profile in ("AI Work", APEX) or "vram_used_bytes" in sample:
            total, used = sample.get("vram_total_bytes"), sample.get("vram_used_bytes")
            if (isinstance(total, bool) or isinstance(used, bool)
                    or not isinstance(total, (int, float)) or not isinstance(used, (int, float))
                    or not math.isfinite(total) or not math.isfinite(used)
                    or not (0 <= used < total and total - used >= 2 * 1024**3 and used < total * 0.8)):
                raise ValueError("Close GPU workloads and release VRAM before tuning")
        util = sample.get("utilization_percent")
        if isinstance(util, bool) or not isinstance(util, (int, float)) or not math.isfinite(util) or not 0 <= util <= 100:
            raise ValueError("Invalid GPU utilization telemetry")
        if "power_w" in sample and sample["power_w"] is not None:
            pw = sample["power_w"]
            if isinstance(pw, bool) or not isinstance(pw, (int, float)) or not math.isfinite(pw) or pw <= 0:
                raise ValueError("Invalid GPU power telemetry")
        if not is_idle_utilization(sample):
            pstate = sample.get("pstate")
            power_obj = sample.get("power")
            raw_def = power_obj.get("default_w") if isinstance(power_obj, dict) else None
            default_w = float(raw_def) if (not isinstance(raw_def, bool) and isinstance(raw_def, (int, float)) and math.isfinite(raw_def) and raw_def > 0) else 450.0
            pw = sample.get("power_w")
            settle_ok = bool(pstate) and (pw is None or pw <= max(95.0, 0.25 * default_w))
            if not settle_ok:
                raise ValueError("GPU is busy; wait for idle before starting Unified Auto-Tune")
        if profile == APEX and not apex_for_probe(sample):
            raise ValueError("Apex tuning is unavailable on this GPU")

        manual_gpu_lock = True if respect_manual_gpu is None else respect_manual_gpu
        if respect_manual_gpu is not None:
            self._gpu_policy(respect_manual_gpu)

        ram_info = self.ram_audit()
        with self._unified_lock:
            if self._unified_state["active"] or (self._unified_thread is not None and self._unified_thread.is_alive()):
                raise RuntimeError("Unified Auto-Tune is already running")
            self._unified_gen += 1
            gen = self._unified_gen
            self._unified_stop.clear()
            self._unified_state = {
                "active": True,
                "phase": "CPU_APEX",
                "profile": profile,
                "job_id": None,
                "started_at": _utc_iso(),
                "finished_at": None,
                "error": None,
                "cpu_summary": None,
                "ram_audit": ram_info,
                "gpu_summary": None,
                "candidate": None,
                "applied": None,
                "boundaries": list(NON_TUNED_BOUNDARIES),
            }
            thread = threading.Thread(
                target=self._unified_worker,
                args=(gen, profile, auto_apply, include_hygiene, manual_gpu_lock),
                name=f"Ancilla-Unified-Tune-{gen}",
                daemon=True,
            )
            self._unified_thread = thread
            thread.start()
        return {
            "ok": True,
            "started": True,
            "generation": gen,
            "profile": profile,
            "unified_tune": self.unified_tune_state(),
            "summary": f"Unified CPU + RAM + GPU ({profile}) Auto-Tune started.",
        }

    def _unified_worker(self, gen: int, profile: str, auto_apply: bool,
                        include_hygiene: bool | None, manual_gpu_lock: bool = True) -> None:
        try:
            if self._unified_cancelled(gen):
                self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                return
            stance_res = self.apply_stance(
                "apex",
                respect_manual_gpu=True,
                include_hygiene=include_hygiene,
                source="unified_tune",
            )
            if not manual_gpu_lock:
                self._gpu_policy(False)
            ram_info = self.ram_audit()
            self._set_unified_fields(gen, cpu_summary=stance_res.get("summary"), ram_audit=ram_info)
            if not stance_res.get("ok"):
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    error=stance_res.get("summary") or "CPU Apex stance failed",
                    finished_at=_utc_iso(),
                )
                return
            if self._unified_cancelled(gen):
                self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                return

            tune_cmd: dict[str, Any] = {
                "action": "tune",
                "profile": profile,
                "acknowledge_risk": True,
                "prepare_stock": True,
            }
            if profile == APEX:
                tune_cmd["acknowledge_upper_power"] = True
            reply = self._submit_gpu_spaced(tune_cmd, gen=gen, manual=manual_gpu_lock)
            if reply is None or self._unified_cancelled(gen):
                self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                return
            job_id = reply.get("id")
            if reply.get("state") != "QUEUED" or not isinstance(job_id, str) or not job_id:
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    error=f"GPU sweep rejected: {reply}",
                    finished_at=_utc_iso(),
                )
                return
            self._set_unified_fields(gen, phase="GPU_SWEEP", job_id=job_id)

            ctrl: dict[str, Any] = {}
            cstate = "QUEUED"
            terminal = {"CANDIDATE_MEASURED", "NO_CONSISTENT_GAIN", "FAILED",
                        "RECOVERY_REQUIRED", "STOPPED", "CONTROLLER_FAILED"}
            deadline = time.monotonic() + 420.0
            while time.monotonic() < deadline:
                if self._unified_cancelled(gen):
                    try:
                        self.gpu.request({"action": "cancel"})
                    except Exception:
                        pass
                    self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                    return
                snap = self.gpu.snapshot() or {}
                candidate_ctrl = snap.get("controller") or {}
                if candidate_ctrl.get("id") == job_id:
                    ctrl = candidate_ctrl
                    cstate = str(ctrl.get("state") or "")
                    if cstate in terminal:
                        break
                    done = ctrl.get("completed_trials")
                    total_trials = ctrl.get("total_trials")
                    if isinstance(done, int) and isinstance(total_trials, int) and total_trials > 0:
                        self._set_unified_fields(gen, gpu_summary=f"GPU {profile} sweep: {done}/{total_trials} trials")
                self._unified_stop.wait(0.25)
            else:
                try:
                    self.gpu.request({"action": "cancel"})
                except Exception:
                    pass
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    error="GPU sweep timed out",
                    finished_at=_utc_iso(),
                )
                return

            if self._unified_cancelled(gen):
                self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                return
            if cstate == "NO_CONSISTENT_GAIN":
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="COMPLETED",
                    finished_at=_utc_iso(),
                    candidate=ctrl,
                    applied=False,
                    gpu_summary="No consistent GPU gain over Stock; verified Stock retained.",
                )
                return
            if cstate != "CANDIDATE_MEASURED":
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    finished_at=_utc_iso(),
                    candidate=ctrl,
                    applied=False,
                    error=ctrl.get("error") or f"GPU sweep ended in state {cstate}",
                )
                return
            if not auto_apply:
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="COMPLETED",
                    finished_at=_utc_iso(),
                    candidate=ctrl,
                    applied=False,
                    gpu_summary="Measured GPU candidate ready (auto_apply=False); Stock retained.",
                )
                return
            if ctrl.get("stock_restored") is not True or not isinstance(ctrl.get("settings"), dict):
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    finished_at=_utc_iso(),
                    candidate=ctrl,
                    applied=False,
                    error="Measured candidate did not confirm stock_restored=True",
                )
                return

            self._set_unified_fields(gen, phase="GPU_APPLY", candidate=ctrl)
            # Wait briefly for the 1 Hz GPU sampler to observe the broker's
            # just-completed Stock restore before GPUControl validates apex_authority.
            if profile == APEX:
                try:
                    from gpu_policy import matches as _gpu_matches, settings_for_preset as _gpu_preset, with_cooling as _gpu_cooling
                    wait_stock_until = time.monotonic() + 4.0
                    while time.monotonic() < wait_stock_until and not self._unified_cancelled(gen):
                        cur_sample = (self.gpu.snapshot() or {}).get("sample") or {}
                        if not all(k in cur_sample for k in ("power", "fans", "core_offset", "memory_offset")):
                            break
                        expected_stock = _gpu_cooling(_gpu_preset("Stock", cur_sample), ctrl.get("go_cooling") is True)
                        if _gpu_matches(expected_stock, cur_sample):
                            break
                        self._unified_stop.wait(0.25)
                except Exception:
                    pass
            apply_cmd: dict[str, Any] = {
                "action": "apply",
                "settings": dict(ctrl["settings"]),
                "acknowledge_risk": True,
            }
            if profile == APEX:
                apply_cmd["profile"] = APEX
                apply_cmd["acknowledge_upper_power"] = True
            apply_reply = self._submit_gpu_spaced(apply_cmd, gen=gen, manual=manual_gpu_lock)
            if apply_reply is None or self._unified_cancelled(gen):
                self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                return
            apply_job_id = apply_reply.get("id")
            if apply_reply.get("state") != "QUEUED" or not isinstance(apply_job_id, str) or not apply_job_id:
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    finished_at=_utc_iso(),
                    error=f"Applying measured GPU candidate failed to queue: {apply_reply}",
                )
                return
            self._set_unified_fields(gen, job_id=apply_job_id)

            apply_ctrl: dict[str, Any] = {}
            astate = "QUEUED"
            apply_terminal = {"APPLIED_READBACK_VERIFIED", "FAILED", "RECOVERY_REQUIRED", "STOPPED", "CONTROLLER_FAILED"}
            apply_deadline = time.monotonic() + 20.0
            while time.monotonic() < apply_deadline:
                if self._unified_cancelled(gen):
                    self._set_unified_fields(gen, active=False, phase="CANCELLED", finished_at=_utc_iso())
                    return
                snap = self.gpu.snapshot() or {}
                candidate_ctrl = snap.get("controller") or {}
                if candidate_ctrl.get("id") == apply_job_id:
                    apply_ctrl = candidate_ctrl
                    astate = str(apply_ctrl.get("state") or "")
                    if astate in apply_terminal:
                        break
                self._unified_stop.wait(0.2)

            if astate == "APPLIED_READBACK_VERIFIED":
                s = ctrl["settings"]
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="COMPLETED",
                    finished_at=_utc_iso(),
                    applied=True,
                    gpu_summary=(f"Applied verified {profile} settings "
                                 f"({s.get('power_limit_w')} W, +{s.get('core_offset_mhz')} MHz core)."),
                )
            else:
                self._set_unified_fields(
                    gen,
                    active=False,
                    phase="FAILED",
                    finished_at=_utc_iso(),
                    applied=False,
                    error=apply_ctrl.get("error") or f"GPU apply ended in state {astate}",
                )
        except Exception as exc:
            self._set_unified_fields(
                gen,
                active=False,
                phase="FAILED",
                finished_at=_utc_iso(),
                error=str(exc),
            )

    def cancel_unified_tune(self) -> dict[str, Any]:
        with self._unified_lock:
            was_active = bool(self._unified_state["active"])
            self._unified_gen += 1
            self._unified_stop.set()
            ut = self._unified_thread
            if was_active:
                self._unified_state["phase"] = "CANCELLED"
                self._unified_state["active"] = False
                self._unified_state["finished_at"] = _utc_iso()
        if self.gpu is not None:
            try:
                ctrl_state = self._controller_state(self.gpu.snapshot() or {})
                if ctrl_state in {"TUNING", "PREPARED"}:
                    self.gpu.request({"action": "cancel"})
            except Exception:
                pass
        if ut is not None and ut.is_alive():
            try:
                ut.join(timeout=1.0)
            except Exception:
                pass
        return {
            "ok": True,
            "cancelled": True,
            "was_active": was_active,
            "unified_tune": self.unified_tune_state(),
            "summary": "Unified Auto-Tune cancellation requested.",
        }

    def restore_all(self, include_board_fans: bool = False) -> dict[str, Any]:
        """One-click coordinated restore: cancel tuning, unwind CPU/timer/PIDs, reset GPU to Stock."""
        self._require_manual_tuning_access()
        if not isinstance(include_board_fans, bool):
            raise ValueError("include_board_fans must be a boolean")
        with self._unified_lock:
            self._unified_gen += 1
            self._unified_stop.set()
            ut = self._unified_thread
        if ut is not None and ut.is_alive():
            try:
                ut.join(timeout=1.5)
            except Exception:
                pass
        with self._unified_lock:
            self._unified_state = {
                "active": False,
                "phase": "IDLE",
                "profile": None,
                "job_id": None,
                "started_at": None,
                "finished_at": _utc_iso(),
                "error": None,
                "cpu_summary": None,
                "ram_audit": None,
                "gpu_summary": None,
                "candidate": None,
                "applied": False,
                "boundaries": list(NON_TUNED_BOUNDARIES),
            }

        if self.gpu is not None:
            try:
                snap = self.gpu.snapshot() or {}
                if self._controller_state(snap) == "TUNING":
                    self.gpu.request({"action": "cancel"})
                    cancel_deadline = time.monotonic() + 8.0
                    while time.monotonic() < cancel_deadline:
                        snap = self.gpu.snapshot() or {}
                        if self._controller_state(snap) != "TUNING":
                            break
                        time.sleep(0.25)
            except Exception:
                pass

        cpu_res = self.set_normal_mode()

        gpu_receipt: dict[str, Any] = {"ok": True, "skipped": True, "state": "NO_BROKER", "note": "No GPU controller."}
        if self.gpu is not None:
            try:
                snap = self.gpu.snapshot() or {}
                ctrl_state = self._controller_state(snap)
                sample = snap.get("sample") or {}
                resettable = GPU_PRESET_READY | {"RECOVERY_REQUIRED", "FAILED"}
                if ctrl_state in resettable and sample.get("available"):
                    reply = self._submit_gpu_spaced({"action": "reset", "acknowledge_risk": True})
                    reset_id = reply.get("id") if isinstance(reply, dict) else None
                    if not isinstance(reply, dict) or reply.get("state") != "QUEUED" or not isinstance(reset_id, str):
                        gpu_receipt = {"ok": False, "state": ctrl_state, "error": f"GPU reset rejected: {reply}"}
                    else:
                        final_state = "QUEUED"
                        final_ctrl: dict[str, Any] = {}
                        reset_deadline = time.monotonic() + 12.0
                        while time.monotonic() < reset_deadline:
                            s = self.gpu.snapshot() or {}
                            c = s.get("controller") or {}
                            if c.get("id") == reset_id:
                                final_ctrl = c
                                final_state = str(c.get("state") or "")
                                if final_state in {"APPLIED_READBACK_VERIFIED", "FAILED", "RECOVERY_REQUIRED",
                                                   "CONTROLLER_FAILED", "STOPPED"}:
                                    break
                            time.sleep(0.2)
                        gpu_receipt = {
                            "ok": final_state == "APPLIED_READBACK_VERIFIED",
                            "state": final_state,
                            "id": reset_id,
                            "error": final_ctrl.get("error"),
                            "note": ("GPU restored to Stock clocks, power and firmware auto fans."
                                     if final_state == "APPLIED_READBACK_VERIFIED"
                                     else f"GPU reset ended in state {final_state}."),
                        }
                elif ctrl_state in {"NOT_ENABLED", "STOPPED", "UNAVAILABLE", "CONTROLLER_FAILED", "ENABLE_CANCELLED_OR_FAILED"}:
                    gpu_receipt = {"ok": True, "skipped": True, "state": ctrl_state,
                                   "note": f"GPU controller not active ({ctrl_state}); no GPU settings applied."}
                else:
                    gpu_receipt = {"ok": False, "skipped": True, "state": ctrl_state,
                                   "note": f"GPU controller in state '{ctrl_state}'; reset not completed."}
            except Exception as exc:
                gpu_receipt = {"ok": False, "state": "ERROR", "error": str(exc)}

        board_receipt: dict[str, Any] = {"ok": True, "skipped": True, "note": "Motherboard fans unchanged."}
        if include_board_fans:
            if self.fans is not None:
                try:
                    fsnap = self.fans.snapshot() or {}
                    if fsnap.get("available"):
                        fjob = self.fans.request("Regular")
                        board_receipt = {"ok": True, "skipped": False, "preset": "Regular", "job": fjob,
                                         "note": "ASUS motherboard fan preset 'Regular' requested."}
                    else:
                        board_receipt = {"ok": True, "skipped": True, "note": "Motherboard fan controller unavailable."}
                except Exception as exc:
                    board_receipt = {"ok": False, "skipped": False, "error": str(exc)}
            else:
                board_receipt = {"ok": True, "skipped": True, "note": "No motherboard fan service wired."}

        ram_info = self.ram_audit()
        ok = bool(cpu_res.get("ok")) and bool(gpu_receipt.get("ok", True)) and bool(board_receipt.get("ok", True))
        parts = [
            cpu_res.get("summary") or "CPU baseline restored.",
            gpu_receipt.get("note") or gpu_receipt.get("error") or "",
        ]
        if include_board_fans:
            parts.append(board_receipt.get("note") or board_receipt.get("error") or "")
        return {
            "ok": ok,
            "cpu": cpu_res,
            "ram": ram_info,
            "gpu": gpu_receipt,
            "board_fans": board_receipt,
            "non_tuned_boundaries": list(NON_TUNED_BOUNDARIES),
            "summary": " ".join(p for p in parts if p),
        }

    def set_autopilot(self, enable: bool) -> dict[str, Any]:
        with self._mode_lock:
            self._require_manual_tuning_access()
            if enable:
                self._normal_mode = False
                self.autopilot.enable()
                return {"ok": True, "summary": "AI Workload Autopilot ENABLED — 4s evaluation cadence, >=20s hysteresis cooldown; manual GPU lock preserved."}
            self.autopilot.disable()
            return {"ok": True, "summary": "AI Workload Autopilot disabled — current stance left in place (use Restore Baseline to revert)."}

    def set_bench_mode(self, enabled: bool) -> dict[str, Any]:
        self._bench_paused = bool(enabled)
        self.autopilot.set_paused(bool(enabled))
        return {"ok": True, "summary": ("0-FX BENCH active — autopilot paused; voice & neural worker unload as well."
                                        if enabled else "0-FX BENCH released — autopilot resumes if enabled.")}

    # ---- Protected Process & Science Worker Guard ----
    def _protected_pids(self) -> set[int]:
        pids = {0, 4, os.getpid(), os.getppid()}
        if self.engine._proc is not None and self.engine._proc.poll() is None:
            pids.add(self.engine._proc.pid)
        if self._voice_proc is not None and self._voice_proc.poll() is None:
            pids.add(self._voice_proc.pid)

        # Protect active CEC science coordinator & workers + Wi-Fi viewer
        if self.observer is not None:
            enriched = getattr(self.observer, "enriched", None)
            if isinstance(enriched, dict):
                coord = enriched.get("coordinator") or {}
                if isinstance(coord.get("pid"), int):
                    pids.add(coord["pid"])
                for w in enriched.get("workers") or []:
                    wp = (w.get("process") or {}).get("pid") if isinstance(w, dict) else None
                    if isinstance(wp, int):
                        pids.add(wp)
        return pids

    def is_protected_process(self, pid: int, name: str, cmdline_str: str = "") -> tuple[bool, str]:
        if pid in self._protected_pids():
            return True, "Active Deus Task Manager / Science core PID"
        stem = _stem(name)
        if stem in PROTECTED_PROCESS_STEMS:
            return True, f"Protected Windows / Deus system process ({name})"
        if stem == "explorer":
            return True, "Use 'restart explorer' instead of terminating Windows Explorer directly"
        low_cmd = (cmdline_str or "").lower()
        if "deus_task_manager_001" in low_cmd or "wifi_monitor_004" in low_cmd or "deussensorhelper" in low_cmd:
            return True, "Active Deus Task Manager service component"
        return False, ""

    # ---- Win32 Stuck / Frozen Window Detection ----
    def scan_frozen_apps(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._frozen_lock:
            if not force and (now - self._frozen_cached_at) < 2.5:
                return list(self._frozen_cache)

        if os.name != "nt":
            return []

        hung_by_pid: dict[int, dict[str, Any]] = {}
        checked_windows = 0
        protected_pids = self._protected_pids()

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            nonlocal checked_windows
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                tlen = user32.GetWindowTextLengthW(hwnd)
                if tlen <= 0:
                    return True
                checked_windows += 1
                if not user32.IsHungAppWindow(hwnd):
                    return True
                pid_dw = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
                pid = int(pid_dw.value)
                if pid <= 4 or pid in protected_pids or pid in hung_by_pid:
                    return True
                buf = ctypes.create_unicode_buffer(min(tlen + 2, 260))
                user32.GetWindowTextW(hwnd, buf, len(buf))
                title = buf.value.strip()
                try:
                    p = psutil.Process(pid)
                    pname = p.name()
                    blocked, _ = self.is_protected_process(pid, pname)
                    if blocked:
                        return True
                    rss = p.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    return True
                hung_by_pid[pid] = {
                    "pid": pid,
                    "name": pname,
                    "window_title": title,
                    "hwnd": int(hwnd),
                    "rss_bytes": int(rss),
                    "rss_mib": round(rss / 1048576.0, 1),
                }
            except Exception:
                pass
            return True

        cb = WNDENUMPROC(_enum_cb)
        user32.EnumWindows(cb, 0)
        frozen_list = sorted(hung_by_pid.values(), key=lambda r: r["rss_bytes"], reverse=True)

        with self._frozen_lock:
            self._frozen_cache = frozen_list
            self._frozen_cached_at = time.monotonic()
            self._total_windows_checked = checked_windows
        return list(frozen_list)

    # ---- PC Action Implementations (Zero Secondary Clicks) ----
    def _act_kill_frozen(self) -> dict[str, Any]:
        frozen = self.scan_frozen_apps(force=True)
        if not frozen:
            return {
                "ok": True,
                "killed_count": 0,
                "freed_mib": 0.0,
                "summary": f"All {self._total_windows_checked} visible desktop windows are responsive — 0 frozen apps detected.",
            }
        killed = []
        freed_bytes = 0
        for item in frozen:
            pid = item["pid"]
            try:
                p = psutil.Process(pid)
                p.terminate()
                try:
                    p.wait(timeout=0.45)
                except psutil.TimeoutExpired:
                    p.kill()
                killed.append(f"{item['name']} (PID {pid})")
                freed_bytes += item["rss_bytes"]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self.scan_frozen_apps(force=True)
        freed_mib = round(freed_bytes / 1048576.0, 1)
        if not killed:
            return {"ok": False, "killed_count": 0, "freed_mib": 0.0, "summary": "Detected hung window(s), but Windows denied termination privilege."}
        return {
            "ok": True,
            "killed_count": len(killed),
            "freed_mib": freed_mib,
            "killed": killed,
            "summary": f"Terminated {len(killed)} frozen app(s) ({', '.join(killed)}) · reclaimed {freed_mib:.1f} MiB RAM.",
        }

    def _act_scan_frozen(self) -> dict[str, Any]:
        frozen = self.scan_frozen_apps(force=True)
        if not frozen:
            return {
                "ok": True,
                "frozen_count": 0,
                "frozen_apps": [],
                "summary": f"Scan clear: all {self._total_windows_checked} desktop windows are responsive (0 stuck apps).",
            }
        labels = [f"{f['name']} (PID {f['pid']} · '{f['window_title'][:36]}' · {f['rss_mib']} MiB)" for f in frozen]
        return {
            "ok": True,
            "frozen_count": len(frozen),
            "frozen_apps": frozen,
            "summary": f"Detected {len(frozen)} unresponsive app(s): {'; '.join(labels)}.",
        }

    def _match_user_processes(self, target_name: str, target_pid: int | None) -> tuple[list[psutil.Process], str | None]:
        if target_pid is not None:
            try:
                p = psutil.Process(int(target_pid))
                cmd = " ".join(p.cmdline()) if p.pid != 0 else ""
            except psutil.AccessDenied:
                try:
                    p = psutil.Process(int(target_pid))
                    cmd = ""
                except psutil.NoSuchProcess:
                    return [], f"PID {target_pid} is not running."
            except psutil.NoSuchProcess:
                return [], f"PID {target_pid} is not running."
            blocked, reason = self.is_protected_process(p.pid, p.name(), cmd)
            if blocked:
                return [], f"Refused: {reason}."
            return [p], None

        q = _stem(APP_ALIASES.get((target_name or "").strip().lower(), target_name or ""))
        if not q:
            return [], "No target application name or PID specified."
        if q in PROTECTED_PROCESS_STEMS:
            return [], f"Refused: '{q}' is a protected Windows / Deus core process."
        if q == "explorer":
            return [], "Use 'restart explorer' to safely restart the Windows Explorer shell."

        exact: list[psutil.Process] = []
        fuzzy: list[psutil.Process] = []
        for p in psutil.process_iter(["pid", "name"]):
            try:
                pname = p.info.get("name") or ""
                pstem = _stem(pname)
                if not pstem:
                    continue
                if pstem == q:
                    blocked, _ = self.is_protected_process(p.pid, pname)
                    if not blocked:
                        exact.append(p)
                elif len(q) >= 3 and q in pstem:
                    blocked, _ = self.is_protected_process(p.pid, pname)
                    if not blocked:
                        fuzzy.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        matches = exact if exact else fuzzy
        if not matches:
            return [], f"No running non-protected process matched '{target_name}'."
        return matches, None

    def _act_kill_process(self, target_name: str, target_pid: int | None) -> dict[str, Any]:
        procs, err = self._match_user_processes(target_name, target_pid)
        if err:
            return {"ok": False, "killed_count": 0, "summary": err}
        killed_names = []
        freed_bytes = 0
        # Cap batch kill by name to 12 sibling processes (e.g., multi-process app)
        for p in procs[:12]:
            try:
                pname = p.name()
                cmd = ""
                try:
                    cmd = " ".join(p.cmdline())
                except (psutil.AccessDenied, psutil.NoSuchProcess):
                    pass
                blocked, _ = self.is_protected_process(p.pid, pname, cmd)
                if blocked:
                    continue
                rss = p.memory_info().rss
                p.terminate()
                try:
                    p.wait(timeout=0.35)
                except psutil.TimeoutExpired:
                    p.kill()
                killed_names.append(f"{pname} ({p.pid})")
                freed_bytes += rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not killed_names:
            return {"ok": False, "killed_count": 0, "summary": f"Could not terminate '{target_name or target_pid}' (access denied or already exited)."}
        freed_mib = round(freed_bytes / 1048576.0, 1)
        shown = ", ".join(killed_names[:4]) + (f" +{len(killed_names) - 4} more" if len(killed_names) > 4 else "")
        return {
            "ok": True,
            "killed_count": len(killed_names),
            "freed_mib": freed_mib,
            "summary": f"Terminated {len(killed_names)} process(es): {shown} · freed ~{freed_mib:.1f} MiB.",
        }

    def _act_trim_memory(self, single_pid: int | None = None) -> dict[str, Any]:
        if single_pid is not None:
            try:
                p = psutil.Process(int(single_pid))
                blocked, reason = self.is_protected_process(p.pid, p.name())
                if blocked:
                    return {"ok": False, "trimmed_count": 0, "reclaimed_mib": 0.0, "summary": f"Refused: {reason}."}
                before = p.memory_info().rss
                ok = _empty_process_working_set(p.pid)
                after = p.memory_info().rss
                reclaimed = max(0, before - after) / 1048576.0
                return {
                    "ok": ok,
                    "trimmed_count": 1 if ok else 0,
                    "reclaimed_mib": round(reclaimed, 1),
                    "summary": f"Trimmed {p.name()} (PID {p.pid}) working set · reclaimed {reclaimed:.1f} MiB physical RAM.",
                }
            except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
                return {"ok": False, "trimmed_count": 0, "reclaimed_mib": 0.0, "summary": f"Cannot trim PID {single_pid}: {exc}"}

        candidates: list[tuple[psutil.Process, int]] = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                pid = p.info["pid"]
                pname = p.info.get("name") or ""
                minfo = p.info.get("memory_info")
                rss = int(minfo.rss) if minfo else 0
                if rss < 40 * 1048576:  # >= 40 MiB
                    continue
                blocked, _ = self.is_protected_process(pid, pname)
                if blocked:
                    continue
                candidates.append((p, rss))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        trimmed = 0
        before_total = 0
        after_total = 0
        for p, rss_before in candidates:
            if _empty_process_working_set(p.pid):
                trimmed += 1
                before_total += rss_before
                try:
                    after_total += p.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    after_total += rss_before

        reclaimed_mib = round(max(0, before_total - after_total) / 1048576.0, 1)
        return {
            "ok": True,
            "trimmed_count": trimmed,
            "reclaimed_mib": reclaimed_mib,
            "summary": f"Trimmed working sets across {trimmed} active app processes · reclaimed {reclaimed_mib:.1f} MiB physical RAM.",
        }

    def _act_set_priority(self, target_name: str, target_pid: int | None, level: str) -> dict[str, Any]:
        procs, err = self._match_user_processes(target_name, target_pid)
        if err:
            return {"ok": False, "updated_count": 0, "summary": err}
        if os.name == "nt":
            prio_map = {
                "below_normal": (psutil.BELOW_NORMAL_PRIORITY_CLASS, "BELOW_NORMAL"),
                "normal": (psutil.NORMAL_PRIORITY_CLASS, "NORMAL"),
                "above_normal": (psutil.ABOVE_NORMAL_PRIORITY_CLASS, "ABOVE_NORMAL"),
            }
        else:
            prio_map = {"below_normal": (10, "BELOW_NORMAL"), "normal": (0, "NORMAL"), "above_normal": (-5, "ABOVE_NORMAL")}
        pclass, plabel = prio_map.get(level or "below_normal", prio_map["below_normal"])
        updated = 0
        sample_name = procs[0].name()
        for p in procs[:16]:
            try:
                p.nice(pclass)
                updated += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not updated:
            return {"ok": False, "updated_count": 0, "summary": f"Access denied changing CPU priority for '{sample_name}'."}
        return {
            "ok": True,
            "updated_count": updated,
            "priority": plabel,
            "summary": f"Set CPU priority to {plabel} across {updated} '{sample_name}' process(es).",
        }

    def _act_restart_explorer(self) -> dict[str, Any]:
        if os.name != "nt":
            return {"ok": False, "summary": "Windows Explorer restart is only available on Windows."}
        terminated = 0
        for p in psutil.process_iter(["pid", "name"]):
            try:
                if _stem(p.info.get("name") or "") == "explorer":
                    p.terminate()
                    terminated += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        time.sleep(0.35)
        subprocess.Popen(["explorer.exe"], creationflags=CREATE_NO_WINDOW)
        return {
            "ok": True,
            "restarted": True,
            "terminated_instances": terminated,
            "summary": "Windows Explorer shell & taskbar restarted cleanly.",
        }

    def _memory_status(self, text: str) -> dict[str, Any]:
        """Answer from current counters, without changing any process or device."""
        video = re.search(r"\b(?:vram|gpu|video|graphics)\b", text, re.I) is not None
        label = "VRAM" if video else "RAM"
        try:
            if video:
                if self.gpu is not None:
                    sample = self.gpu.snapshot().get("sample") or {}
                else:
                    from portable_gpu import read_gpu
                    sample = read_gpu()
                if not sample.get("available"):
                    raise ValueError("no GPU readback")
                total = sample["vram_total_bytes"]
                available = total - sample["vram_used_bytes"]
            else:
                memory = psutil.virtual_memory()
                total, available = memory.total, memory.available
            if not (total > 0 and 0 <= available <= total):
                raise ValueError("invalid counters")
        except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError, psutil.Error):
            return {"ok": False, "summary": f"{label} counters unavailable. No memory was trimmed."}
        used = total - available
        gib = 1024 ** 3
        return {
            "ok": True, "resource": label, "available_bytes": available,
            "used_bytes": used, "total_bytes": total,
            "summary": (f"{label}: {available / gib:.2f} GiB available of {total / gib:.2f} GiB. "
                        f"{used / gib:.2f} GiB in use ({100 * used / total:.1f}%)."),
        }

    def _act_diagnose_pc(self) -> dict[str, Any]:
        snap = self.observer.snapshot() if self.observer is not None else {}
        hw = snap.get("hardware") or {}
        sys_s = snap.get("system") or {}
        cpu = hw.get("cpu") or {}
        mem = hw.get("memory") or {}
        gpu = hw.get("gpu") or {}
        procs = sys_s.get("processes") or []
        frozen = self.scan_frozen_apps(force=True)

        cpu_sensors = hw.get("cpu_sensors") or {}
        cpu_pct = hw.get("cpu_active_percent") if hw.get("cpu_active_percent") is not None else cpu.get("total_percent")
        if cpu_sensors.get("available"):
            cpu_temp = (cpu_sensors.get("package_temp_c")
                        if cpu_sensors.get("package_temp_c") is not None
                        else cpu_sensors.get("cpu_temperature_c"))
        else:
            cpu_temp = (cpu.get("thermal") or {}).get("package_c")
        ram_used_b = hw.get("ram_used_bytes") if hw.get("ram_used_bytes") is not None else (mem.get("used_bytes") or 0)
        ram_tot_b = hw.get("ram_total_bytes") if hw.get("ram_total_bytes") is not None else (mem.get("total_bytes") or 0)
        ram_used_gib = (ram_used_b or 0) / (1024 ** 3)
        ram_tot_gib = (ram_tot_b or 0) / (1024 ** 3)
        ram_pct = (ram_used_b / ram_tot_b * 100.0) if ram_tot_b else mem.get("used_percent")
        gpu_pct = gpu.get("utilization_percent") if gpu.get("utilization_percent") is not None else gpu.get("utilization_gpu_percent")
        gpu_temp = gpu.get("temperature_c")
        vram_used = (gpu["vram_used_bytes"] / 1048576.0) if isinstance(gpu.get("vram_used_bytes"), (int, float)) else gpu.get("memory_used_mib")
        vram_tot = (gpu["vram_total_bytes"] / 1048576.0) if isinstance(gpu.get("vram_total_bytes"), (int, float)) else gpu.get("memory_total_mib")

        top_cpu = sorted(procs, key=lambda r: r.get("cpu_percent") or 0.0, reverse=True)[:2]
        top_ram = sorted(procs, key=lambda r: r.get("ram_bytes") or 0, reverse=True)[:2]

        alerts = []
        if frozen:
            alerts.append(f"{len(frozen)} FROZEN APP(S): {', '.join(f['name'] for f in frozen)}")
        if isinstance(cpu_temp, (int, float)) and cpu_temp >= 85:
            alerts.append(f"High CPU temp ({cpu_temp:.0f}°C)")
        if isinstance(gpu_temp, (int, float)) and gpu_temp >= 82:
            alerts.append(f"High GPU temp ({gpu_temp:.0f}°C)")
        if isinstance(ram_pct, (int, float)) and ram_pct >= 85:
            alerts.append(f"High RAM pressure ({ram_pct:.1f}%)")
        if isinstance(cpu_pct, (int, float)) and cpu_pct >= 80:
            alerts.append(f"Heavy CPU load ({cpu_pct:.1f}%)")

        status_word = "ATTENTION" if alerts else "NOMINAL"
        cpu_str = f"CPU {cpu_pct:.1f}%" if isinstance(cpu_pct, (int, float)) else "CPU --"
        if isinstance(cpu_temp, (int, float)):
            cpu_str += f" ({cpu_temp:.0f}°C)"
        ram_str = f"RAM {ram_used_gib:.1f}/{ram_tot_gib:.0f} GiB ({ram_pct:.0f}%)" if ram_tot_gib else "RAM --"
        gpu_str = f"GPU {gpu_pct:.0f}%" if isinstance(gpu_pct, (int, float)) else "GPU --"
        if isinstance(gpu_temp, (int, float)):
            gpu_str += f" ({gpu_temp:.0f}°C)"
        if isinstance(vram_used, (int, float)) and isinstance(vram_tot, (int, float)):
            gpu_str += f" · VRAM {vram_used:.0f}/{vram_tot:.0f} MiB"

        hog_str = ""
        if top_ram:
            r0 = top_ram[0]
            hog_str = f" Top RAM: {r0.get('name')} ({(r0.get('ram_bytes') or 0) / 1048576.0:.0f} MiB)."
        if top_cpu and (top_cpu[0].get("cpu_percent") or 0) >= 3.0:
            c0 = top_cpu[0]
            hog_str += f" Top CPU: {c0.get('name')} ({c0.get('cpu_percent'):.1f}%)."

        alert_str = f" Alerts: {'; '.join(alerts)}." if alerts else " 0 frozen windows, thermals & headroom healthy."
        return {
            "ok": True,
            "status": status_word,
            "frozen_count": len(frozen),
            "summary": f"[{status_word}] {cpu_str} · {ram_str} · {gpu_str}.{hog_str}{alert_str}",
        }

    # ---- Unified Command Execution & Event Queue ----
    def _record_event(self, evt: dict[str, Any]) -> dict[str, Any]:
        with self._events_lock:
            self._seq += 1
            evt["seq"] = self._seq
            evt["at"] = _utc_iso()
            self._recent_events.append(evt)
            return dict(evt)

    def execute_direct_action(self, action: str, pid: int | None = None,
                              options: dict[str, Any] | None = None) -> dict[str, Any]:
        """Direct 1-click UI actions (kill_frozen, trim_memory, kill_pid, trim_pid, unload,
        set_stance, set_normal_mode, set_gpu_lock, restore_baseline, toggle_autopilot, bench_mode, why_stutter,
        scan_anomalies, xray_process, get_base_state)."""
        options = options if isinstance(options, dict) else {}
        if action not in {"get_base_state", "why_stutter", "diagnose_pc", "scan_frozen", "scan_anomalies", "xray_process"}:
            self._require_manual_tuning_access()
        if action == "set_gpu_lock":
            locked = options.get("respect_manual_gpu")
            if not isinstance(locked, bool):
                raise ValueError("set_gpu_lock requires a boolean respect_manual_gpu")
            self._gpu_policy(locked)
            return {"ok": True, "respect_manual_gpu": locked}
        t0 = time.perf_counter()
        if action == "unload":
            self.stop_voice()
            self.engine.unload()
            return {"ok": True, "action": "unload", "message": "Ancilla neural worker & voice listener unloaded (0-FX zero-overhead active)."}
        if action == "kill_frozen":
            res = self._act_kill_frozen()
            intent = "kill_frozen"
        elif action == "scan_frozen":
            res = self._act_scan_frozen()
            intent = "scan_frozen"
        elif action == "trim_memory":
            res = self._act_trim_memory(single_pid=pid)
            intent = "trim_memory"
        elif action == "kill_pid" and pid is not None:
            res = self._act_kill_process("", int(pid))
            intent = "kill_process"
        elif action == "diagnose_pc":
            res = self._act_diagnose_pc()
            intent = "diagnose_pc"
        elif action == "restart_explorer":
            res = self._act_restart_explorer()
            intent = "restart_explorer"
        elif action == "set_stance":
            stance = str(options.get("stance") or "").strip().lower()
            if stance not in {"apex", "balanced", "cryo"}:
                raise ValueError("set_stance requires stance: apex | balanced | cryo")
            res = self.apply_stance(stance, respect_manual_gpu=options.get("respect_manual_gpu"),
                                    include_hygiene=options.get("include_hygiene"), source="button")
            intent = "set_stance"
        elif action == "set_normal_mode":
            res = self.set_normal_mode()
            intent = "set_normal_mode"
        elif action == "restore_baseline":
            res = self.restore_baseline()
            intent = "restore_baseline"
        elif action == "toggle_autopilot":
            enable = options.get("enable")
            res = self.set_autopilot(bool(enable) if enable is not None else not self.autopilot.is_enabled())
            intent = "toggle_autopilot"
        elif action == "bench_mode":
            res = self.set_bench_mode(bool(options.get("enabled", False)))
            intent = "bench_mode"
        elif action == "why_stutter":
            res = self.flight.why_stutter()
            intent = "why_stutter"
        elif action == "scan_anomalies":
            res = self.flight.scan_anomalies()
            intent = "scan_anomalies"
        elif action == "xray_process":
            target = options.get("target")
            xpid = pid
            if xpid is None and isinstance(target, (int, float)) and not isinstance(target, bool):
                xpid = int(target)
            res = self.xray.xray(pid=xpid, name=str(options.get("name") or ""))
            intent = "xray_process"
        elif action == "get_base_state":
            res = {"ok": True, "base_state": self._read_base_state(),
                   "summary": "Base-state readback — no changes made."}
            intent = "get_base_state"
        elif action == "unified_tune":
            res = self.run_unified_tune(options)
            intent = "unified_tune"
        elif action == "cancel_unified_tune":
            res = self.cancel_unified_tune()
            intent = "cancel_unified_tune"
        elif action == "restore_all":
            inc_fans = options.get("include_board_fans", False)
            if not isinstance(inc_fans, bool):
                raise ValueError("include_board_fans must be a boolean")
            res = self.restore_all(include_board_fans=inc_fans)
            intent = "restore_all"
        else:
            raise ValueError(f"Unsupported Ancilla action: {action}")

        us = int((time.perf_counter() - t0) * 1_000_000)
        slots: dict[str, Any] = {"target_pid": pid}
        query = f"[{action}]" + (f" pid={pid}" if pid is not None else "")
        if intent == "set_stance":
            slots["stance"] = str(options.get("stance") or "")
            query += f" stance={slots['stance']}"
        return self._record_event({
            "ok": bool(res.get("ok", True)),
            "source": "button",
            "query": query,
            "decision": "EXECUTE" if res.get("ok", True) else "ACTION_REFUSED",
            "intent": intent,
            "confidence": 1.0,
            "latency_us": us,
            "slots": slots,
            "message": res.get("summary", action),
            "result": res,
        })

    @staticmethod
    def _parse_autopilot_enable(slots: dict[str, Any], text: str) -> bool:
        """Defensive enable/disable parsing for the toggle_autopilot intent.

        Honors whatever slot encoding the router uses (bool/str/number), falling
        back to the utterance itself; bare mentions default to ON.
        """
        for key in ("autopilot", "enable", "enabled", "toggle"):
            if key in slots and slots[key] is not None:
                value = slots[key]
                if isinstance(value, bool):
                    return value
                if isinstance(value, str):
                    return not any(word in value.lower() for word in ("disable", "stop", "off", "no", "cancel"))
                if isinstance(value, (int, float)):
                    return bool(value)
        number = slots.get("number")
        if isinstance(number, (int, float)) and not isinstance(number, bool) and number in (0, 1):
            return bool(number)
        lowered = (text or "").lower()
        if any(word in lowered for word in ("disable", "stop", "turn off", "cancel")) or lowered.endswith(" off"):
            return False
        return True

    def execute_command(self, text: str, source: str = "text", asr_confidence: float | None = None) -> dict[str, Any]:
        # Voice dispatch shares HTTP admission ownership, so a preset cannot
        # slip between the fleet's busy check and its first hardware command.
        lock = getattr(self, "automation_command_lock", None)
        if lock is None:
            return self._execute_command_locked(text, source, asr_confidence)
        with lock:
            return self._execute_command_locked(text, source, asr_confidence)

    def _execute_command_locked(self, text: str, source: str, asr_confidence: float | None) -> dict[str, Any]:
        # A hardware question or a negation must not dispatch a preset, even
        # when an older intent model matches words such as "turbo" or "apex".
        normalized = re.sub(r"^(?:hey\s+)?ancilla[, ]+", "", text.strip().lower())
        fan_request = re.fullmatch(
            r"(?:please )?(?:set|switch|change) (?:the )?(?:asus |motherboard |case )?fans? (?:to )?"
            r"(regular|standard|turbo|full blast)(?: mode)?[.!]?", normalized)
        hardware = re.search(r"\b(?:fans?|fan speed|overclock(?:ing)?|gpu|voltage|xmp|clock offsets?|power limit)\b", normalized)
        if fan_request and (source != "voice" or (asr_confidence or 0) >= .85):
            preset = {"regular":"Regular", "standard":"Regular", "turbo":"Turbo",
                      "full blast":"Full Blast"}[fan_request[1]]
            routed = {"decision":"EXECUTE", "intent":"set_fan_preset",
                      "slots":{"fan_preset":preset}, "confidence":1.0}
        elif hardware and re.search(r"\b(?:gpu memory|vram|video memory)\b", normalized):
            routed = {"decision":"EXECUTE", "intent":"memory_status", "confidence":1.0}
        elif hardware and (re.search(r"\b(?:what|which|can|how|is|are|did|do|does|why|show|status|check|never|not|don't|should|current)\b|\?", normalized)
                           or re.search(r"\b(?:fans?|voltage|overclock(?:ing)?|xmp|clock offsets?|power limit)\b", normalized)):
            routed = {"decision":"EXECUTE", "intent":"hardware_status", "confidence":1.0}
        else:
            routed = self.engine.route(text)
            if routed.get("intent") == "set_fan_preset":
                routed = {"decision":"EXECUTE", "intent":"hardware_status", "confidence":1.0}
        decision = routed.get("decision", "NOOP")
        intent = routed.get("intent", "none")
        slots = routed.get("slots") or {}
        conf = float(routed.get("confidence") or 0.0)
        lat_us = int(routed.get("latency_us") or 0)

        changing_controls = intent in {"set_fan_preset", "set_stance", "restore_baseline", "toggle_autopilot",
                                       "kill_frozen", "kill_process", "set_priority", "restart_explorer"}
        changing_controls = changing_controls or (intent == "trim_memory" and _explicit_trim_request(text))
        if decision == "EXECUTE" and changing_controls and self._automation_blocked():
            return self._record_event({"ok": False, "source": source, "query": text,
                                       "decision": "ACTION_REFUSED", "intent": intent, "confidence": conf,
                                       "asr_confidence": asr_confidence, "latency_us": lat_us, "slots": slots,
                                       "message": "Automatic GPU tuning is running. This conflicting command was not applied.",
                                       "result": {}})

        if decision != "EXECUTE":
            # Ambient low-confidence voice utterances shouldn't spam UI toasts
            evt = {
                "ok": False,
                "source": source,
                "query": text,
                "decision": decision,
                "intent": intent,
                "confidence": conf,
                "asr_confidence": asr_confidence,
                "latency_us": lat_us,
                "slots": slots,
                "message": routed.get("message") or f"Refused or low confidence ({decision}).",
                "result": {},
            }
            if source == "voice" and decision == "LOW_CONFIDENCE":
                return evt
            return self._record_event(evt)

        result: dict[str, Any] = {"ok": True}
        msg = ""

        if intent == "kill_frozen":
            result = self._act_kill_frozen()
            msg = result["summary"]
        elif intent == "scan_frozen":
            result = self._act_scan_frozen()
            msg = result["summary"]
        elif intent == "kill_process":
            result = self._act_kill_process(slots.get("target_process", ""), slots.get("target_pid"))
            msg = result["summary"]
        elif intent in {"memory_status", "trim_memory"}:
            if intent == "trim_memory" and _explicit_trim_request(text):
                result = self._act_trim_memory()
            elif intent == "memory_status" or re.search(r"\b(?:ram|memory|vram)\b", text, re.I):
                intent = "memory_status"
                result = self._memory_status(text)
            else:
                result = {"ok": False, "summary": "No explicit memory trim request. No action taken."}
            msg = result["summary"]
        elif intent == "set_priority":
            result = self._act_set_priority(slots.get("target_process", ""), slots.get("target_pid"), slots.get("priority", "below_normal"))
            msg = result["summary"]
        elif intent == "restart_explorer":
            result = self._act_restart_explorer()
            msg = result["summary"]
        elif intent == "diagnose_pc":
            result = self._act_diagnose_pc()
            msg = result["summary"]
        elif intent == "hardware_status":
            snapshot = self.gpu.snapshot() if self.gpu is not None else {}
            gpu = snapshot.get("sample", {})
            fans = (gpu.get("fans") or {}).get("values", [])
            rpm = ", ".join(f"fan {item['index']+1} at {item['duty']}%" for item in fans)
            board = bool(self.fans and self.fans.snapshot().get("available"))
            msg = (f"{gpu.get('name', 'GPU unavailable')} · {gpu.get('temperature_c', '?')} °C · "
                   f"{rpm or 'fan duty unavailable'} · ASUS presets {'available' if board else 'unavailable'}. "
                   "No settings changed. Use Tuner & Fans for GPU changes.")
            result = {"ok": True, "controller": snapshot.get("controller", {}).get("state"),
                      "asus_available": board}
        elif intent == "set_fan_preset":
            preset = slots.get("fan_preset")
            if self.fans is not None:
                try:
                    job = self.fans.request(preset)
                    result = {"ok": True, "fan_job": job}
                    msg = f"Dispatched ASUS motherboard fan preset '{preset}'."
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}
                    msg = f"Fan preset '{preset}' failed: {exc}"
            else:
                result = {"ok": False}
                msg = f"Routed fan preset '{preset}' (open Tuner & Fans)."
        elif intent.startswith("nav_"):
            tab_label = intent.replace("nav_", "").upper()
            extra = ""
            if intent == "nav_processes":
                if slots.get("sort_by"):
                    extra = f" · sorted by {slots['sort_by']}"
                if slots.get("target_process"):
                    extra += f" · filter '{slots['target_process']}'"
            msg = f"Switched view to {tab_label}{extra}."
        elif intent == "set_theme":
            th = slots.get("theme") or "brainslayer"
            msg = f"Activated '{th}' HUD visual theme."
        elif intent == "set_lighting":
            parts = [p for p in (slots.get("light_effect"), slots.get("light_hex"), f"zone={slots.get('light_zone', 'all')}") if p]
            msg = f"Updated Cyber-Rig & HUD neon lighting ({', '.join(parts)})."
        elif intent == "set_cpu_graph":
            gm = slots.get("graph_mode") or "logical"
            msg = f"Switched CPU telemetry graph to {'All Logical Processors' if gm == 'logical' else 'Overall Utilization'}."
        elif intent == "toggle_ui":
            msg = f"Applied HUD layout toggle ({slots.get('ui_toggle') or 'sidebar_toggle'})."
        elif intent == "set_alert":
            if "csv" in text.lower():
                msg = "Triggered sensor telemetry CSV export."
            else:
                dev = slots.get("sensor_device") or "CPU"
                num = slots.get("number") or 85
                msg = f"Armed local thermal/sensor alert: {dev} > {num}."
        elif intent == "set_stance":
            stance = str(slots.get("stance") or "").strip().lower()
            if stance not in {"apex", "balanced", "cryo"}:
                lowered_text = text.lower()
                stance = next((s for s in ("apex", "balanced", "cryo") if s in lowered_text), "")
            if stance in {"apex", "balanced", "cryo"}:
                result = self.apply_stance(stance, source="voice" if source == "voice" else "command")
                msg = result.get("summary", "")
            else:
                result = {"ok": False}
                msg = ("Could not determine the stance — try 'set stance to apex', "
                       "'balanced base state' or 'cryo efficiency stance'.")
        elif intent == "restore_baseline":
            result = self.restore_baseline()
            msg = result.get("summary", "")
        elif intent == "toggle_autopilot":
            result = self.set_autopilot(self._parse_autopilot_enable(slots, text))
            msg = result.get("summary", "")
        elif intent == "why_stutter":
            result = self.flight.why_stutter()
            msg = result.get("summary", "")
        elif intent == "scan_anomalies":
            result = self.flight.scan_anomalies()
            msg = result.get("summary", "")
        elif intent == "xray_process":
            tpid = slots.get("target_pid")
            try:
                tpid = int(tpid) if tpid is not None and not isinstance(tpid, bool) else None
            except (TypeError, ValueError):
                tpid = None
            result = self.xray.xray(pid=tpid, name=str(slots.get("target_process") or ""))
            msg = result.get("summary", "")
        else:
            msg = f"Executed '{intent}'."

        return self._record_event({
            "ok": bool(result.get("ok", True)),
            "source": source,
            "query": text,
            "decision": "EXECUTE" if result.get("ok", True) else "ACTION_REFUSED",
            "intent": intent,
            "confidence": conf,
            "asr_confidence": asr_confidence,
            "latency_us": lat_us,
            "slots": slots,
            "message": msg,
            "result": result,
        })

    # ---- 100% Offline Hands-Free Windows Voice Daemon ----
    def _running_user_app_stems(self) -> str:
        stems: set[str] = set()
        for p in psutil.process_iter(["pid", "name"]):
            try:
                pname = p.info.get("name") or ""
                st = _stem(pname)
                if not st or len(st) < 3 or len(st) > 22 or not st.isalnum():
                    continue
                blocked, _ = self.is_protected_process(p.info["pid"], pname)
                if not blocked:
                    stems.add(st)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return ",".join(sorted(stems)[:35])

    def start_voice(self, mode: str = "direct") -> dict[str, Any]:
        if os.name != "nt":
            return {"ok": False, "listening": False, "error": "Windows offline voice engine requires Windows."}
        mode = "wake_only" if mode == "wake_only" else "direct"
        with self._voice_lock:
            if self._voice_proc is not None and self._voice_proc.poll() is None:
                if self._voice_mode == mode:
                    return self.voice_state()
                self._stop_voice_locked()

            self._voice_mode = mode
            self._voice_error = None
            self._voice_status = "STARTING"
            script_path = HERE / "ancilla_bin" / "voice_daemon.ps1"
            script_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                existing_script = script_path.read_text(encoding="utf-8") if script_path.is_file() else None
            except OSError:
                existing_script = None
            if existing_script != VOICE_PS_SCRIPT:
                script_path.write_text(VOICE_PS_SCRIPT, encoding="utf-8")

            extra_apps = self._running_user_app_stems()
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-WakeMode",
                    mode,
                    "-ExtraApps",
                    extra_apps,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
            self._voice_proc = proc
            t = threading.Thread(target=self._voice_reader_loop, args=(proc,), name="Ancilla-Voice-Daemon", daemon=True)
            self._voice_thread = t
            t.start()

        # Wait briefly (up to 0.9s) for LISTENING or ERROR banner so caller gets immediate truth
        deadline = time.monotonic() + 0.9
        while time.monotonic() < deadline:
            if self._voice_status in {"LISTENING", "ERROR"}:
                break
            time.sleep(0.05)
        return self.voice_state()

    def stop_voice(self) -> dict[str, Any]:
        with self._voice_lock:
            self._stop_voice_locked()
            return self.voice_state()

    def _stop_voice_locked(self) -> None:
        proc = self._voice_proc
        self._voice_proc = None
        self._voice_status = "IDLE"
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=0.3)
            except Exception:
                pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def _voice_reader_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            st = msg.get("status")
            if st == "LISTENING":
                self._voice_status = "LISTENING"
                self._voice_error = None
            elif st == "ERROR":
                self._voice_status = "ERROR"
                self._voice_error = str(msg.get("error") or "Microphone unavailable")
                break
            elif st == "RECOGNIZED":
                transcript = str(msg.get("transcript") or "").strip()
                conf = float(msg.get("confidence") or 0.0)
                if transcript:
                    self._last_voice_transcript = transcript
                    self._last_voice_at = _utc_iso()
                    try:
                        self.execute_command(transcript, source="voice", asr_confidence=conf)
                    except Exception as exc:
                        self._voice_error = f"Voice execution error: {exc}"
        if self._voice_proc is proc:
            if self._voice_status != "ERROR":
                self._voice_status = "IDLE"

    def voice_state(self) -> dict[str, Any]:
        listening = self._voice_proc is not None and self._voice_proc.poll() is None and self._voice_status in {"STARTING", "LISTENING"}
        return {
            "listening": listening,
            "status": self._voice_status if listening or self._voice_status == "ERROR" else "IDLE",
            "mode": self._voice_mode,
            "error": self._voice_error,
            "last_transcript": self._last_voice_transcript,
            "last_at": self._last_voice_at,
        }

    def snapshot(self, include_token: bool = False) -> dict[str, Any]:
        frozen = self.scan_frozen_apps(force=False)
        with self._events_lock:
            events = list(self._recent_events)
            seq = self._seq
        model_bytes = self.engine.model_path.stat().st_size if self.engine.model_path.is_file() else 0
        exe_bytes = self.engine.exe_path.stat().st_size if self.engine.exe_path.is_file() else 0
        readback = self._read_base_state_cached()
        with self._gpu_policy_lock:
            gpu_locked = self._respect_manual_gpu
            gpu_job = ({k: self._gpu_job[k] for k in ("action", "profile", "state")}
                       if self._gpu_job else None)
        data: dict[str, Any] = {
            "available": self.engine.available,
            "engine_name": "Deus Ancilla WH4+Engram Neural Router v1.0",
            "license": "MIT / Apache-2.0 (Clean-Room Native CPU)",
            "vram_mib": 0,
            "engine_loaded": self.engine.loaded,
            "model_bytes": model_bytes,
            "binary_bytes": exe_bytes,
            "frozen_apps": frozen,
            "frozen_count": len(frozen),
            "windows_checked": self._total_windows_checked,
            "voice": self.voice_state(),
            "latest_seq": seq,
            "recent_events": events[-15:],
            "base_state": {
                "stance": self._stance,
                "normal_mode": self._normal_mode,
                "restore_pending": self._restore_pending,
                "respect_manual_gpu": gpu_locked,
                "gpu_job": gpu_job,
                "include_hygiene": self._include_hygiene,
                "baseline_captured": self._baseline is not None,
                "last_stance_at": self._last_stance_at,
                "bench_paused": self._bench_paused,
                "gpu_controller_state": readback["gpu_controller_state"],
                "readback": readback,
                "ram_audit": self.ram_audit(),
                "unified_tune": self.unified_tune_state(),
                "autopilot": self.autopilot.state(),
            },
            "anomalies": self.flight.anomalies(),
        }
        if include_token:
            data["request_token"] = self.token
        return data
