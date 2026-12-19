"""In-memory usage accounting and local Windows interactive sessions."""
from collections import OrderedDict
import ctypes as ct
import os
import threading
import time


def sessions():
    """Names belong to interactive sessions. No process owner inference."""
    if os.name != "nt":
        return None
    class Session(ct.Structure):
        _fields_ = [("number", ct.c_uint32), ("station", ct.c_wchar_p), ("state", ct.c_int)]
    wts = ct.WinDLL("wtsapi32")
    uint = ct.c_uint32
    ptr = ct.c_void_p
    rows = ct.POINTER(Session)()
    count = uint()
    enum = wts.WTSEnumerateSessionsW
    enum.argtypes = [ptr, uint, uint, ct.POINTER(ct.POINTER(Session)), ct.POINTER(uint)]
    query = wts.WTSQuerySessionInformationW
    query.argtypes = [ptr, uint, ct.c_int, ct.POINTER(ptr), ct.POINTER(uint)]
    free = wts.WTSFreeMemory
    free.argtypes = [ptr]
    free.restype = None
    if not enum(None, 0, 1, ct.byref(rows), ct.byref(count)):
        return None
    result = []
    states = ("Active", "Connected", "Connecting", "Shadowing", "Disconnected",
              "Idle", "Listening", "Resetting", "Down", "Initializing")
    try:
        for i in range(count.value):
            s = rows[i]
            if s.number in (0, 0xffffffff) or s.state == 6:
                continue
            name = None
            buf, size = ptr(), uint()
            if query(None, s.number, 5, ct.byref(buf), ct.byref(size)):
                try:
                    if buf.value and 2 <= size.value <= 4096:
                        name = ct.wstring_at(buf, size.value // 2).rstrip("\0")
                finally:
                    if buf.value:
                        free(buf)
            if name != "":
                result.append({"id": s.number, "name": name,
                               "state": states[s.state] if 0 <= s.state < len(states) else "Unknown"})
    finally:
        if rows:
            free(rows)
    return result


class AppHistory:
    """Sampled CPU deltas and simultaneous working sets, never written to disk."""
    def __init__(self, limit=1024):
        self.limit = limit
        self.lock = threading.Lock()
        self.clear()

    def clear(self):
        with self.lock:
            self.since = time.time()
            self.old = {}
            self.items = OrderedDict()
            self.evicted = False

    def observe(self, rows):
        current, memory, live = {}, {}, {}
        timestamp = time.time()
        with self.lock:
            for row in rows:
                if not row["pid"]:
                    continue
                name = row["name"] or "Unknown"
                k = name.casefold()
                if k not in self.items:
                    self.items[k] = dict(name=name, cpu=None, peak=None, seen=0)
                self.items.move_to_end(k)
                app = self.items[k]
                live[k] = live.get(k, 0) + 1
                app["last"] = timestamp
                ram = row.get("ram_bytes")
                if ram is not None:
                    memory[k] = memory.get(k, 0) + ram
                if row.get("created") is None or row.get("user_seconds") is None or row.get("kernel_seconds") is None:
                    continue
                key = (row["pid"], row["created"], k)
                now = row["user_seconds"] + row["kernel_seconds"]
                current[key] = now
                if key in self.old and now >= self.old[key]:
                    app["cpu"] = (app["cpu"] or 0) + now - self.old[key]
                else:
                    app["seen"] += 1
            self.old = current
            while len(self.items) > self.limit:
                self.items.popitem(last=False)
                self.evicted = True
            for k, app in self.items.items():
                app["running"] = live.get(k, 0)
                if k in memory:
                    app["peak"] = max(app["peak"] or 0, memory[k])

    def snapshot(self):
        with self.lock:
            return dict(since=self.since, truncated=self.evicted,
                        items=[dict(v) for v in self.items.values()])
