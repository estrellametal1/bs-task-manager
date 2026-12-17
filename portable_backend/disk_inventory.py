"""Cached read-only Windows physical-disk identities, never guessed from letters."""
import json
import os
from pathlib import Path
import re
import subprocess
from portable_subprocess import run_external


def validate_inventory(value):
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError('Invalid physical-disk inventory')
    result, seen = [], set()
    for row in value:
        if not isinstance(row, dict):
            raise ValueError('Invalid physical-disk record')
        index, key = row.get('index'), row.get('key')
        if type(index) is not int or not 0 <= index <= 1024 or key != f'PhysicalDrive{index}' or key in seen:
            raise ValueError('Duplicate or mismatched physical-disk identity')
        volumes = row.get('volumes')
        if not isinstance(volumes, list) or any(not isinstance(v, str) or not re.fullmatch(r'[A-Z]:', v) for v in volumes):
            raise ValueError('Invalid disk / volume association')
        size = row.get('size_bytes')
        if type(size) is not int or size < 0:
            raise ValueError('Invalid disk size')
        seen.add(key)
        result.append({'key': key, 'index': index, 'model': str(row.get('model', 'Unknown'))[:160],
                       'size_bytes': size, 'volumes': sorted(set(volumes))})
    return sorted(result, key=lambda row: row['index'])


def read_inventory():
    if os.name != 'nt':
        return {'status': 'UNAVAILABLE', 'disks': [], 'error': 'Windows disk associations are unavailable'}
    try:
        script = Path(__file__).with_suffix('.ps1').read_text(encoding='utf-8')
        completed = run_external(
            [str(Path(os.environ['SystemRoot']) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'),
             '-NoProfile', '-NonInteractive', '-Command', script],
            capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        if completed.returncode:
            raise ValueError('Read-only CIM disk query failed')
        if len(completed.stdout) > 65536:
            raise ValueError('Disk inventory exceeds 64 KiB')
        disks = validate_inventory(json.loads(completed.stdout.decode('utf-8-sig')))
        return {'status': 'READY', 'disks': disks, 'error': None}
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return {'status': 'UNAVAILABLE', 'disks': [], 'error': str(error)[:240]}


class DiskRates:
    """One cached sample/second. First, reset and reappearing counters stay unknown."""
    def __init__(self):
        self.previous = {}

    def sample(self, now, counters):
        rows, prior = [], {}
        for key, counter in sorted((counters or {}).items()):
            previous = self.previous.get(key)
            read = write = None
            if previous and now > previous[0]:
                delta_read, delta_write = counter.read_bytes - previous[1], counter.write_bytes - previous[2]
                if delta_read >= 0 and delta_write >= 0:
                    read, write = delta_read / (now - previous[0]), delta_write / (now - previous[0])
            prior[key] = (now, counter.read_bytes, counter.write_bytes)
            rows.append({'key': key, 'read_bps': read, 'write_bps': write})
        self.previous = prior
        ready = bool(rows) and all(row['read_bps'] is not None for row in rows)
        return rows, {'disk_read_bps': sum(row['read_bps'] for row in rows) if ready else None,
                      'disk_write_bps': sum(row['write_bps'] for row in rows) if ready else None}
