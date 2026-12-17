"""Read-only software provenance on the existing slow inventory loop."""
from __future__ import annotations
import datetime as dt
import importlib.metadata
import platform
import re
import sys

import psutil

SOURCE = "Runtime provider versions / read-only version queries"
def version_text(value):
    if isinstance(value, bytes):
        try: value = value.decode("ascii")
        except UnicodeError: return None
    if not isinstance(value, str) or not 0 < len(value) <= 80:
        return None
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+() -]*", value) else None

def component(version, source):
    value = version_text(version)
    return {"version": value, "status": "READY" if value else "UNAVAILABLE", "source": source}

def read_versions():
    components = {
        "python": component(platform.python_version(), "Running Python runtime"),
        "psutil": component(getattr(psutil, "__version__", None), "Imported psutil module"),
    }
    try:
        windows = platform.win32_ver()[1] if sys.platform == "win32" else None
    except Exception:
        windows = None
    components["windows"] = component(windows, "Python platform.win32_ver / Windows version")
    try: binding = importlib.metadata.version("nvidia-ml-py")
    except importlib.metadata.PackageNotFoundError: binding = None
    components["nvml_binding"] = component(binding, "Installed nvidia-ml-py distribution metadata")
    library = driver = None
    try:
        import pynvml as nvml
        nvml.nvmlInit()
        try:
            try: library = nvml.nvmlSystemGetNVMLVersion()
            except Exception: pass
            try: driver = nvml.nvmlSystemGetDriverVersion()
            except Exception: pass
        finally:
            nvml.nvmlShutdown()
    except Exception:
        pass
    components["nvml"] = component(library, "NVML nvmlSystemGetNVMLVersion")
    components["nvidia_driver"] = component(driver, "NVML nvmlSystemGetDriverVersion")
    return {
        "source": SOURCE, "status": "READY" if all(x["status"] == "READY" for x in components.values()) else "PARTIAL",
        "sampled_at": dt.datetime.now(dt.timezone.utc).isoformat(), "max_age_seconds": 360,
        "data": {"components": components,
                 "qualification": "Runtime/library version observations, not sensor accuracy or per-sensor hardware timestamps. NVIDIA Python binding is installed package metadata."},
        "reason": None,
    }

if __name__ == "__main__":
    import json
    print(json.dumps(read_versions(), allow_nan=False))
