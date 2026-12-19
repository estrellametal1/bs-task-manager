"""Bounded, passive file IPC client. No driver/device access or service control."""
from __future__ import annotations
import datetime as dt
import json
import math
import re
from pathlib import Path

import psutil

ROLES = ('package_temp_c', 'core_max_temp_c', 'core_average_temp_c', 'package_power_w')


def unavailable(reason, status='UNAVAILABLE', **extra):
    return {'available': False, 'cpu_temperature_c': None, 'sensors': [],
            'reason': reason, 'status': status, 'source': 'Deus CPU sensor helper',
            **dict.fromkeys(ROLES), **extra}


def process_matches(packet, executable):
    try:
        if type(packet.get('pid')) is not int or type(packet.get('process_created')) not in (int, float):
            return False
        process = psutil.Process(packet['pid'])
        return (abs(process.create_time() - packet['process_created']) < .01
                and Path(process.exe()).resolve() == executable.resolve()
                and Path(packet.get('process_executable', '')).resolve() == executable.resolve())
    except (psutil.Error, OSError, ValueError, TypeError, RuntimeError):
        return False


# R8: project only existing CPU packet rows; no new hardware access.
# Semantics qualified against LibreHardwareMonitor v0.9.6 IntelCpu.cs.
SENSOR_TYPES = {
    "Temperature": ("C", -100, 150, "temperature"),
    "Power": ("W", 0, 2000, "power"),
    "Clock": ("MHz", 0, 100000, "frequency"),
    "Load": ("%", 0, 100, "load"),
    "Voltage": ("V", 0, 10, "requested_voltage"),
}
QUALIFICATIONS = {
    "Temperature": "CPU DTS provider reading; TjMax may use the library fallback. Hardware read freshness is not individually exposed.",
    "Power": "RAPL energy-counter interval estimate, not an external power measurement. Memory power is not per-DIMM power.",
    "Clock": "MSR ratio / bus-derived reported clock with library fallback possible; not APERF/MPERF effective clock.",
    "Load": "LibreHardwareMonitor OS counter-derived CPU load.",
    "Voltage": "MSR-reported VID/voltage; not a measured supply-rail voltage.",
}
def metadata_version(value):
    return value if isinstance(value, str) and re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+ -]{0,79}", value) else None

def project_sensor_rows(packet, rows, mapping):
    hardware_id = mapping["hardware_id"]
    lib_version = metadata_version(packet.get("lib_version"))
    driver_version = metadata_version(packet.get("driver_version"))
    qualified = lib_version == "0.9.6.0"
    package_id = mapping.get("roles", {}).get("package_temp_c", "")
    match = re.fullmatch(re.escape(hardware_id) + r"/temperature/(\d+)", package_id) if isinstance(package_id, str) else None
    package_index = int(match.group(1)) if match else None
    if package_index is not None and not 3 <= package_index <= 258:
        package_index = None
    output = []
    for raw in rows:
        kind = raw.get("type")
        if kind not in SENSOR_TYPES or raw.get("hardware_id") != hardware_id:
            continue
        # Existing summary rows remain available even in historical fixtures.
        # Expanded source-specific types require the exact qualified library.
        if kind not in ("Temperature", "Power") and not qualified:
            continue
        identifier = raw.get("identifier")
        if not isinstance(identifier, str) or not identifier.startswith(hardware_id + "/") or len(identifier) > 160:
            continue
        typed = re.fullmatch(re.escape(hardware_id) + "/" + kind.lower() + r"/(\d+)", identifier)
        is_role = identifier in mapping.get("roles", {}).values()
        if not typed and not is_role:
            continue
        unit, minimum, maximum, quantity = SENSOR_TYPES[kind]
        index = int(typed.group(1)) if typed else None
        if kind == "Temperature" and qualified and package_index is not None and index is not None and package_index + 1 <= index <= 2 * package_index - 2:
            quantity, minimum, maximum = "temperature_difference", 0, 150
            qualification = "CPU DTS distance below TjMax in delta degrees C; not absolute temperature."
        else:
            qualification = QUALIFICATIONS[kind]
        value = raw.get("value")
        valid = type(value) in (int, float) and minimum <= value <= maximum and math.isfinite(value)
        state = "READY" if valid else "NOT_REPORTED" if value is None else "INVALID_READING"
        name = raw.get("name")
        name = name[:160] if isinstance(name, str) else identifier
        output.append({
            "name": name, "value": value if valid else None, "identifier": identifier,
            "parent": hardware_id, "device_id": hardware_id, "type": kind, "unit": unit,
            "quantity_kind": quantity, "status": state,
            "reason": None if valid else "Provider returned no numeric value" if value is None else "Numeric value outside qualified type bounds",
            "source": "LibreHardwareMonitorLib " + (lib_version or "version unavailable"),
            "provider_version": lib_version, "driver_version": driver_version,
            "qualification": qualification,
            "freshness_scope": "CPU helper packet time; individual hardware read success/time not exposed",
        })
    return output


def parse_packet(packet, now=None, live_check=None):
    if not isinstance(packet, dict) or packet.get('schema') != 'DEUS_CEC_CPU_SENSOR_V1' or packet.get('application_id') != 'DEUS_CPU_SENSOR_001':
        raise ValueError('CPU sensor packet identity mismatch')
    if packet.get('hardware_scope') != 'CPU only' or packet.get('fan_controls') is not False:
        raise ValueError('Unexpected sensor scope/control capability')
    if type(packet.get('sequence')) is not int or packet['sequence'] < 1:
        raise ValueError('Invalid sensor sequence')
    status = packet.get('status')
    if status != 'READY':
        reasons = {
            'MISSING_DRIVER': 'CPU sensing is prepared; PawnIO driver installation is pending.',
            'ELEVATION_REQUIRED': 'CPU sensing needs Windows administrator approval.',
            'READY_TO_START': 'Dependencies are present; CPU sampling has not started.',
            'STOPPED': 'CPU sensor helper stopped.',
            'MISSING_SENSORS': 'The identified CPU sensors did not return valid readings.',
            'SENSOR_ERROR': 'CPU sensor provider failed; check its diagnostic receipt.'
        }
        if status not in reasons:
            raise ValueError('Unknown sensor provider status')
        return unavailable(reasons[status], status=status,
                           driver_installed=packet.get('driver_installed') is True)
    timestamp = dt.datetime.fromisoformat(packet['sampled_at'].replace('Z', '+00:00'))
    if timestamp.tzinfo is None:
        raise ValueError('CPU sensor sample lacks a time zone')
    now = now or dt.datetime.now(dt.timezone.utc)
    age = (now - timestamp).total_seconds()
    if not -2 <= age <= 5:
        return unavailable('CPU sample is stale; no previous temperature is displayed.', status='STALE')
    if live_check is None or not live_check(packet):
        return unavailable('CPU sensor process identity is not live/verified.', status='PROCESS_UNVERIFIED')
    if packet.get('driver_installed') is not True or packet.get('elevated') is not True:
        raise ValueError('Ready packet lacks driver/elevation evidence')
    values = packet.get('cpu')
    mapping = packet.get('sensor_mapping')
    rows = packet.get('sensors')
    if not isinstance(values, dict) or not isinstance(mapping, dict) or not isinstance(rows, list) or len(rows) > 512:
        raise ValueError('Invalid CPU sensor payload')
    if not str(mapping.get('hardware_id', '')).startswith('/intelcpu/'):
        raise ValueError('This provider requires an identified Intel CPU')
    roles = mapping.get('roles', {})
    if not isinstance(roles, dict):
        raise ValueError('Invalid sensor mapping')
    identifiers = [r.get('identifier') for r in rows if isinstance(r, dict)]
    if len(identifiers) != len(rows) or len(set(identifiers)) != len(rows):
        raise ValueError('Duplicate or malformed sensor identifiers')
    result = {}
    for role in ROLES:
        value = values.get(role)
        result[role] = None
        if value is None:
            continue
        maximum = 1000 if role == 'package_power_w' else 150
        minimum = 0 if role == 'package_power_w' else 0.000001
        if type(value) not in (int, float) or not minimum <= value < maximum or not math.isfinite(value):
            raise ValueError('CPU sensor has an invalid numeric reading')
        identifier = roles.get(role)
        matches = [r for r in rows if r.get('identifier') == identifier
                   and r.get('hardware_id') == mapping['hardware_id']
                   and r.get('type') == ('Power' if role == 'package_power_w' else 'Temperature')]
        if len(matches) != 1 or type(matches[0].get('value')) not in (int, float) or matches[0].get('value') != value:
            raise ValueError('CPU reading does not match the frozen sensor identity')
        result[role] = value
    if result['package_temp_c'] is None or result['core_max_temp_c'] is None:
        return unavailable('Package/Core Max readings are incomplete.', status='MISSING_SENSORS')
    sensor_rows = project_sensor_rows(packet, rows, mapping)
    return {'available': True, 'status': 'READY', 'sampled_at': packet['sampled_at'],
            'age_seconds': max(0, age), 'source': 'Deus CPU sensor helper',
            'cpu_temperature_c': result['package_temp_c'], 'primary_metric': 'CPU Package',
            'reason': None, 'sensors': sensor_rows, 'sensor_mapping': mapping,
            'provider_version': metadata_version(packet.get('lib_version')),
            'driver_version': metadata_version(packet.get('driver_version')),
            'freshness_scope': 'CPU helper packet time; individual hardware read success/time not exposed',
            'driver_installed': True, 'sequence': packet['sequence'], **result}


def read_snapshot(path, now=None, live_check=None):
    # A local build directory is selected by the caller. Never execute a
    # provider or trust the executable path from the packet itself.
    if live_check is None:
        executable = Path(path).parent.parent / 'DeusSensorHelper.exe'
        def live_check(packet):
            return process_matches(packet, executable)
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(128_001)
        if len(raw) > 128_000:
            raise ValueError('CPU packet exceeds size bound')
        return parse_packet(json.loads(raw), now=now, live_check=live_check)
    except FileNotFoundError:
        return unavailable('CPU sensor helper has not been activated.', status='NOT_STARTED')
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        return unavailable('CPU sensor packet is unavailable or invalid; no value substituted.', status='INVALID_PACKET')
