"""Launch fixed external probes with normal Windows DLL search, preserving parent state."""
import ctypes
import os
import subprocess
import sys
import threading

_spawn_lock = threading.Lock()

def run_external(args, *, capture_output=False, timeout=None, check=False, **kwargs):
    if not isinstance(args, (tuple, list)) or not args or kwargs.get("shell"):
        raise ValueError("A fixed argument vector is required")
    env = dict(kwargs.pop("env", None) or os.environ)
    for key in list(env):
        if key.startswith("_PYI_") or key in {"_MEIPASS2", "PYINSTALLER_RESET_ENVIRONMENT"}:
            env.pop(key, None)
    kwargs["env"] = env
    if capture_output:
        if "stdout" in kwargs or "stderr" in kwargs:
            raise ValueError("capture_output cannot be combined with stdout/stderr")
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.PIPE
    frozen = os.name == "nt" and getattr(sys, "frozen", False)
    with _spawn_lock:
        old = None
        kernel = None
        if frozen:
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            get = kernel.GetDllDirectoryW
            get.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p]
            get.restype = ctypes.c_uint32
            put = kernel.SetDllDirectoryW
            put.argtypes = [ctypes.c_wchar_p]
            put.restype = ctypes.c_int
            size = get(0, None)
            buf = ctypes.create_unicode_buffer(size + 1)
            if size:
                get(len(buf), buf)
            old = buf.value
            if not put(None):
                raise OSError("Cannot restore normal DLL search for external probe")
        try:
            process = subprocess.Popen(args, **kwargs)
        finally:
            if frozen and kernel is not None:
                if not kernel.SetDllDirectoryW(old or None):
                    raise OSError("Cannot restore bundled DLL search")
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        process.kill()
        stdout, stderr = process.communicate()
        error.stdout, error.stderr = stdout, stderr
        raise
    result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    if check:
        result.check_returncode()
    return result
