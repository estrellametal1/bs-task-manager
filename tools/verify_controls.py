"""Verify trusted local build outputs. Run on Windows after build_release.py."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

REQUIRED = {"ancilla_service", "boards", "gpu_broker", "gpu_control", "gpu_trial", "platform_review", "startup_apps", "ai_history", "manager_views"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(release_or_manifest):
    target = Path(release_or_manifest).resolve()
    if target.is_file() and target.name == "RELEASE_MANIFEST.json":
        release = target.parent
        manifest_path = target
    else:
        release = target
        manifest_path = release / "RELEASE_MANIFEST.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Release manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_bytes())
    entries = ["zip"] + (["installer"] if "installer" in manifest else [])
    for entry in entries:
        item = manifest[entry]
        if Path(item["name"]).name != item["name"] or digest(release / item["name"]) != item["sha256"]:
            raise ValueError("Unexpected " + entry + " output")
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PATH"] = os.environ["SystemRoot"] + "\\System32;" + os.environ["SystemRoot"]
    with tempfile.TemporaryDirectory(prefix="BS verify ") as tmp:
        portable = Path(tmp) / "portable"
        with zipfile.ZipFile(release / manifest["zip"]["name"]) as z:
            if z.testzip() is not None:
                raise ValueError("Damaged portable archive")
            z.extractall(portable)
        folders = [portable / "BSTaskManager"]
        if "installer" in manifest:
            setup = Path(tmp) / "setup"
            installer = release / manifest["installer"]["name"]
            subprocess.run(f'"{installer}" /S /EXTRACTONLY /D={setup}', check=True, timeout=120)
            folders.append(setup)
        expected_files = {name: item["sha256"] for name, item in manifest["bundled_files"].items()}
        for folder in folders:
            actual = {f.relative_to(folder).as_posix(): digest(f) for f in folder.rglob("*") if f.is_file()}
            if actual != expected_files:
                raise ValueError("Payload mismatch in " + folder.name)
            cmd = [str(folder / "BS Task Manager.exe"), "--check-controllers"]
            state = json.loads(subprocess.check_output(cmd, cwd=folder, env=env, timeout=45))
            if state["build_id"] != manifest["build_id"] or set(state["controllers"]) != REQUIRED:
                raise ValueError("Incomplete packaged controllers in " + folder.name)
            print(folder.name, "verified", len(actual), "files and", len(REQUIRED), "controller imports")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify trusted BS Task Manager portable ZIP and optional NSIS installer outputs."
    )
    parser.add_argument(
        "release",
        type=Path,
        help="Path to the release directory or to RELEASE_MANIFEST.json",
    )
    args = parser.parse_args(argv)
    verify(args.release)


if __name__ == "__main__":
    main()
