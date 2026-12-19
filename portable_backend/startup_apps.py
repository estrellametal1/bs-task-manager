"""Windows sign-in entries. Only change the approval of an existing item.

The wire format contains opaque item/revision IDs. No command line, executable,
registry path or filesystem path is accepted from a client or run by this module.
"""
import ctypes
import hashlib
import hmac
from pathlib import Path
import secrets
import struct
import threading
import time
import winreg as reg

BASE = r"Software\Microsoft\Windows\CurrentVersion"
APPROVED = BASE + r"\Explorer\StartupApproved"
RUN = BASE + r"\Run"
VIEW = reg.KEY_WOW64_64KEY
SOURCES = (
    ("user", reg.HKEY_CURRENT_USER, "Run", VIEW, None),
    ("machine", reg.HKEY_LOCAL_MACHINE, "Run", VIEW, None),
    ("machine", reg.HKEY_LOCAL_MACHINE, "Run32", reg.KEY_WOW64_32KEY, None),
    ("user", reg.HKEY_CURRENT_USER, "StartupFolder", VIEW, 7),
    ("machine", reg.HKEY_LOCAL_MACHINE, "StartupFolder", VIEW, 24),
)


def folder_path(which):
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, which, None, 0, buf) or not buf.value:
        raise OSError("Startup folder unavailable")
    return Path(buf.value)


def items(source):
    _, hive, _, view, folder = source
    if folder is not None:
        for file in folder_path(folder).iterdir():
            if file.name.lower() in ("desktop.ini", "thumbs.db") or file.name.startswith("~"):
                continue
            if file.is_file() and file.suffix.lower() in (
                    ".lnk", ".url", ".exe", ".com", ".cmd", ".bat", ".vbs", ".js", ".appref-ms"):
                stat = file.stat()
                yield file.name, (stat.st_size, stat.st_mtime_ns)
    else:
        with reg.OpenKey(hive, RUN, 0, reg.KEY_READ | view) as k:
            for index in range(reg.QueryInfoKey(k)[1]):
                name, data, kind = reg.EnumValue(k, index)
                if name and kind in (reg.REG_SZ, reg.REG_EXPAND_SZ) and data.strip():
                    yield name, (data, kind)


def approval(source, name):
    _, hive, group, _, _ = source
    try:
        with reg.OpenKey(hive, APPROVED + "\\" + group, 0, reg.KEY_QUERY_VALUE | VIEW) as k:
            value, kind = reg.QueryValueEx(k, name)
            if kind != reg.REG_BINARY:
                return b""
            return value
    except FileNotFoundError:
        return None


def enabled(raw):
    if raw is None:
        return True
    if len(raw) != 12 or raw[1:4] != bytes(3) or raw[0] not in (2, 3, 6, 7):
        return None
    return raw[0] in (2, 6)


def updated(raw, desired):
    if type(desired) is not bool or enabled(raw) is None:
        raise ValueError("Unknown approval format. Manage this item in Windows Settings.")
    family = 6 if raw and raw[0] in (6, 7) else 2
    timestamp = 0 if desired else time.time_ns() // 100 + 116444736000000000
    return struct.pack("<IQ", family if desired else family+1, timestamp)


def write_approval(source, name, expected, value):
    _, hive, group, _, _ = source
    path = APPROVED + "\\" + group
    with reg.CreateKeyEx(hive, path, 0, reg.KEY_QUERY_VALUE | reg.KEY_SET_VALUE | VIEW) as key:
        if approval(source, name) != expected:
            raise ValueError("Another app changed the startup choice. Refresh before retrying.")
        if value is None:
            reg.DeleteValue(key, name)
        else:
            reg.SetValueEx(key, name, 0, reg.REG_BINARY, value)
        if approval(source, name) != value:
            raise OSError("Windows did not confirm the approval. Check Startup in Settings.")


def packaged_tasks():
    """Read per-user task records. Activation remains with Windows Settings."""
    path = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
    with reg.OpenKey(reg.HKEY_CURRENT_USER, path, 0, reg.KEY_READ | VIEW) as root:
        for idx in range(reg.QueryInfoKey(root)[0]):
            family = reg.EnumKey(root, idx)
            try:
                with reg.OpenKey(root, family) as app:
                    for index in range(reg.QueryInfoKey(app)[0]):
                        task = reg.EnumKey(app, index)
                        try:
                            with reg.OpenKey(app, task) as key:
                                state, kind = reg.QueryValueEx(key, "State")
                            if kind == reg.REG_DWORD:
                                yield family, task, state
                        except OSError:
                            continue
            except OSError:
                continue


class StartupApps:
    def __init__(self):
        self.secret = secrets.token_bytes(32)
        self.lock = threading.RLock()

    def digest(self, *values):
        return hmac.new(self.secret, repr(values).encode("utf-8", "surrogatepass"),
                        hashlib.sha256).hexdigest()[:32]

    def inventory(self):
        entries, warnings = {}, []
        for source in SOURCES:
            scope, _, group, _, folder = source
            try:
                for name, fingerprint in items(source):
                    raw = approval(source, name)
                    identifier = self.digest(scope, group, name)
                    version = self.digest(identifier, fingerprint, raw)
                    row = {"id": identifier, "revision": version, "name": name,
                           "source": group, "scope": scope, "enabled": enabled(raw)}
                    entries[identifier] = (row, source, raw)
            except FileNotFoundError:
                continue
            except OSError:
                warnings.append(f"Some {scope} {group} entries could not be read.")
        try:
            for family, task, state in packaged_tasks():
                name = family.rsplit("_", 1)[0]
                if len(task) < 32 and task.casefold() != "app":
                    name += " · " + task
                identifier = self.digest("package", family, task)
                row = {"id": identifier, "revision": self.digest(identifier, state),
                       "name":name, "source":"Package", "scope":"user", "managed":True,
                       "enabled":{0:False, 1:False, 2:True, 3:False, 4:True}.get(state)}
                entries[identifier] = (row, None, None)
        except FileNotFoundError:
            pass
        except OSError:
            warnings.append("Packaged startup records unavailable. See Windows Startup settings.")
        return entries, warnings

    def snapshot(self):
        with self.lock:
            entries, warnings = self.inventory()
            return {"items": sorted((e[0] for e in entries.values()), key=lambda x:x["name"].casefold()),
                    "warnings": warnings}

    def change(self, value):
        if not isinstance(value, dict) or set(value) != {"id", "revision", "enabled"}:
            raise ValueError("Expected one startup choice")
        if type(value["enabled"]) is not bool or not all(
                type(value[k]) is str and len(value[k]) == 32 for k in ("id", "revision")):
            raise ValueError("Invalid startup choice")
        with self.lock:
            entries, _ = self.inventory()
            found = entries.get(value["id"])
            if not found or found[0]["revision"] != value["revision"]:
                raise ValueError("Startup item changed. Refresh before retrying.")
            row, source, old = found
            if source is None:
                raise ValueError("Use Windows Startup settings to change packaged apps.")
            if row["enabled"] == value["enabled"]:
                return {"state":"UNCHANGED", "item":row}
            new = updated(old, value["enabled"])
            try:
                write_approval(source, row["name"], old, new)
            except PermissionError:
                raise PermissionError("Windows requires more access. Use Windows Startup settings.") from None
            after, _ = self.inventory()
            current = after.get(value["id"])
            if not current or current[2] != new or current[0]["enabled"] != value["enabled"]:
                raise OSError("Startup state changed externally. Review it in Windows Settings.")
            return {"state":"VERIFIED", "item":current[0]}
