"""Portable Windows bootstrap. Frozen self-spawn never requires installed Python."""
from __future__ import annotations
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

APPLICATION_ID = "DEUS_TASK_MANAGER_PORTABLE"
BUILD_ID = "DEUS_TM_0142_20261231"
VERSION = "0.14.2"
DEFAULT_PORT = 8768
ASSETS = ("index.html", "suite.js", "suite.css", "portable_ui.js")
BUNDLE = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False))
HOME_DIR = Path(sys.executable).resolve().parent if FROZEN else BUNDLE
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def normalized_path(value):
    return os.path.normcase(os.path.abspath(os.fspath(value)))


def asset_pins():
    root = BUNDLE if (BUNDLE / "index.html").is_file() else (BUNDLE.parent if (BUNDLE.parent / "index.html").is_file() else BUNDLE)
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in ASSETS}


def request_health(port):
    try:
        with HTTP.open(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            return None
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except Exception:
        return None


def process_for_health(health, data_dir):
    """Resolve only this bundle's verified server; never target legacy servers."""
    import psutil
    if not isinstance(health, dict):
        return None
    if (health.get("application_id") != APPLICATION_ID or
            health.get("build_id") != BUILD_ID or
            health.get("portable") is not True or
            health.get("asset_hashes") != asset_pins() or
            normalized_path(health.get("data_dir", "")) != normalized_path(data_dir)):
        return None
    try:
        pid = int(health["pid"])
        proc = psutil.Process(pid)
        expected = normalized_path(sys.executable)
        if normalized_path(health.get("executable", "")) != expected:
            return None
        if normalized_path(proc.exe()) != expected:
            return None
        cmd = proc.cmdline()
        if "--serve" not in cmd:
            return None
        if "--data-dir" not in cmd:
            return None
        index = cmd.index("--data-dir")
        if normalized_path(cmd[index + 1]) != normalized_path(data_dir):
            return None
        if not FROZEN:
            if not any(normalized_path(part) == normalized_path(__file__)
                       for part in cmd[1:]):
                return None
        return proc
    except (KeyError, ValueError, IndexError, OSError, psutil.Error):
        return None


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.4)
        return connection.connect_ex(("127.0.0.1", port)) == 0


def executable_command():
    if FROZEN:
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve())]


def ensure_server(port, data_dir):
    health = request_health(port)
    if process_for_health(health, data_dir) is not None:
        return {"started": False, "health": health}
    if port_in_use(port):
        raise RuntimeError(
            f"Port {port} belongs to another application or build. "
            "Choose another local port with --port. No existing process was changed."
        )
    data_dir.mkdir(parents=True, exist_ok=True)
    log = data_dir / "server.log"
    # The local server is a separate process so its lifetime is independent
    # of the launcher. Its exact PID/build/executable are verified below.
    with log.open("ab", buffering=0) as output:
        child = subprocess.Popen(
            executable_command() + ["--serve", "--port", str(port),
                                    "--data-dir", str(data_dir)],
            cwd=str(HOME_DIR), stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
            close_fds=True
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise RuntimeError(
                f"The portable server exited with code {child.returncode}. See {log}."
            )
        health = request_health(port)
        proc = process_for_health(health, data_dir)
        if proc is not None and proc.pid == child.pid:
            return {"started": True, "health": health}
        time.sleep(0.2)
    # This is only the child created by this launch, not an unrelated server.
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    raise RuntimeError(f"The portable server did not report the expected identity. See {log}.")


def stop_server(port, data_dir):
    health = request_health(port)
    proc = process_for_health(health, data_dir)
    if proc is None:
        if port_in_use(port):
            raise RuntimeError("This port does not belong to this portable bundle. Nothing was stopped.")
        return {"stopped": False, "reason": "This portable server is not running."}
    pid = proc.pid
    token = health.get("app_token")
    if not isinstance(token, str) or not token:
        raise RuntimeError("This portable server did not provide its local exit token.")
    origin = f"http://127.0.0.1:{port}"
    request = urllib.request.Request(
        origin + "/api/app/exit", data=b"{}", method="POST",
        headers={"Content-Type": "application/json", "Origin": origin,
                 "X-Deus-App-Token": token}
    )
    with HTTP.open(request, timeout=20) as response:
        receipt = json.loads(response.read(4096))
    proc.wait(timeout=40)
    return {"stopped": True, "controller_released": receipt.get("controller_released"), "pid": pid, "application_id": APPLICATION_ID, "build_id": BUILD_ID}


def open_window(url):
    # External system browsers should not inherit PyInstaller's private DLL path.
    if os.name == "nt" and FROZEN:
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    candidates = []
    for env_name, suffix in (
            ("PROGRAMFILES(X86)", r"Microsoft\Edge\Application\msedge.exe"),
            ("PROGRAMFILES", r"Microsoft\Edge\Application\msedge.exe"),
            ("LOCALAPPDATA", r"Microsoft\Edge\Application\msedge.exe")):
        base = os.environ.get(env_name)
        if base:
            candidates.append(Path(base) / suffix)
    for browser in candidates:
        if browser.is_file():
            subprocess.Popen(
                [str(browser), "--app=" + url, "--new-window"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True
            )
            return
    if not webbrowser.open(url, new=1):
        raise RuntimeError(f"Open this local address in a browser: {url}")


def show_error(message, quiet=False):
    if sys.stderr is not None:
        print(message, file=sys.stderr, flush=True)
    if os.name == "nt" and not quiet:
        ctypes.windll.user32.MessageBoxW(
            None, str(message), "BS Task Manager Portable", 0x10
        )


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--check-controllers"]:
        # Import packaged providers without opening any GPU or launching helpers.
        import ancilla_service, ancilla_workstation, boards, gpu_broker, gpu_control, gpu_trial, platform_review, startup_apps, ai_history, manager_views
        providers = [ancilla_service.AncillaService, ancilla_workstation.WorkstationManager, boards.board_fans, gpu_broker.serve_controller,
                     gpu_control.GPUControl, gpu_trial.measure, platform_review.Review, startup_apps.StartupApps, ai_history.History, manager_views.AppHistory]
        print(json.dumps({"build_id": BUILD_ID, "controllers": [fn.__module__ for fn in providers]}))
        return 0
    if argv[:1] == ["--gpu-broker"]:
        import gpu_broker
        return gpu_broker.main(argv[1:])
    if argv[:1] == ["--gpu-trial"]:
        import gpu_trial
        return gpu_trial.main(argv[1:])
    if argv == ["--internal-nvml-probe"]:
        import portable_monitor
        return int(portable_monitor.nvml_probe_main() or 0)
    parser = argparse.ArgumentParser(description="BS Task Manager Portable for Windows x64")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", type=Path, default=HOME_DIR / "data")
    parser.add_argument("--no-browser", action="store_true",
                        help="Start the local server without opening a browser window.")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--snapshot", action="store_true",
                        help="Write one read-only hardware snapshot as JSON, then exit.")
    parser.add_argument("--wait-seconds", type=float, default=None)
    parser.add_argument("--stop", action="store_true",
                        help="Stop only this bundle's verified local server.")
    parser.add_argument("--identity", action="store_true",
                        help="Write bundle identity and frontend hashes, then exit.")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    data_dir = args.data_dir.expanduser().resolve()
    try:
        if args.identity:
            print(json.dumps({
                "application_id": APPLICATION_ID, "build_id": BUILD_ID,
                "version": VERSION, "frozen": FROZEN,
                "executable": sys.executable, "asset_hashes": asset_pins()
            }, indent=2), flush=True)
            return 0
        if args.serve or args.snapshot:
            import portable_monitor
            forwarded = ["--port", str(args.port), "--data-dir", str(data_dir)]
            if args.snapshot:
                forwarded.append("--snapshot")
            if args.wait_seconds is not None:
                forwarded += ["--wait-seconds", str(args.wait_seconds)]
            return int(portable_monitor.main(forwarded) or 0)
        if args.stop:
            print(json.dumps(stop_server(args.port, data_dir)), flush=True)
            return 0
        result = ensure_server(args.port, data_dir)
        url = f"http://127.0.0.1:{args.port}/?tab=performance"
        result["url"] = url
        result["health"] = {key: value for key, value in result["health"].items()
                            if "token" not in key.lower()}
        if args.no_browser:
            print(json.dumps(result, indent=2), flush=True)
        else:
            open_window(url)
        return 0
    except Exception as exc:
        show_error(str(exc), quiet=args.no_browser or args.serve or args.snapshot or args.stop or args.identity)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
