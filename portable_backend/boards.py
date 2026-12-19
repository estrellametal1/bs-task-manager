"""Discover compatible local vendor components. Never redistribute drivers."""
import hashlib
import os
from pathlib import Path
import subprocess
from fan_control import FanController, read_store


def verified_vendor(helper):
    # No path from the browser or an imported profile.
    if not helper.is_file():
        return False
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = r"""
    $f = Join-Path $env:ProgramFiles 'ASUS\Armoury Crate Service\MB_Home\FanProfile.exe'
    $s = Get-AuthenticodeSignature -LiteralPath $f
    if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like 'CN=ASUSTeK Computer Inc.,*') { exit 0 }
    exit 1
    """
    return subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW,
                          env={**os.environ, "PSModulePath": str(ps.parent/"Modules")}).returncode == 0


def board_fans(data_dir):
    helper = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ASUS/Armoury Crate Service/MB_Home/FanProfile.exe"
    base = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "ASUS/AsusFanControlService"
    cfg = {"store": str(base/"FanStore.xml"), "pins": {}}
    try:
        stores = [f for f in [base/"FanStore.xml", *base.glob("*/FanStore.xml")] if f.is_file()]
        if stores:
            cfg["store"] = str(max(stores, key=lambda f: f.stat().st_mtime_ns))
        if not verified_vendor(helper):
            cfg["disabled"] = "Requires a signed ASUS Armoury Crate FanProfile helper and compatible motherboard."
        elif not read_store(cfg["store"])["available"]:
            cfg["disabled"] = "ASUS fan curves unavailable. Configure Fan Xpert in ASUS software, then restart."
        else:
            cfg["pins"][str(helper)] = hashlib.sha256(helper.read_bytes()).hexdigest()
    except (OSError, subprocess.SubprocessError) as exc:
        cfg["disabled"] = "ASUS discovery failed: " + str(exc)
    return FanController(cfg, data_dir)
