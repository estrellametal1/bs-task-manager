import copy
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"portable_backend"))
import sensor_bridge as bridge


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime.now(dt.timezone.utc)
        self.live = Mock(return_value=True)
        roles = {r: '/intelcpu/0/' + r for r in bridge.ROLES}
        values = dict(zip(bridge.ROLES, [88., 92., 84.3, 181.2]))
        self.packet = {'schema': 'DEUS_CEC_CPU_SENSOR_V1', 'application_id': 'DEUS_CPU_SENSOR_001',
            'hardware_scope': 'CPU only', 'fan_controls': False, 'sequence': 1,
            'status': 'READY', 'sampled_at': self.now.isoformat(), 'driver_installed': True,
            'elevated': True, 'cpu': values, 'source': 'fixture',
            'sensor_mapping': {'hardware_id': '/intelcpu/0', 'roles': roles},
            'sensors': [{'hardware_id': '/intelcpu/0', 'identifier': roles[r],
                        'type': 'Power' if r == 'package_power_w' else 'Temperature',
                        'value': values[r], 'name': r} for r in bridge.ROLES]}

    def read(self):
        return bridge.parse_packet(self.packet, self.now, self.live)

    def test_valid_separate_values(self):
        value = self.read()
        self.assertTrue(value['available'])
        self.assertEqual(value['cpu_temperature_c'], 88.)
        self.assertEqual(value['core_max_temp_c'], 92.)
        self.assertEqual(value['core_average_temp_c'], 84.3)
        self.assertEqual(value['package_power_w'], 181.2)

    def test_missing_driver_no_temperature(self):
        self.packet['status'] = 'MISSING_DRIVER'
        value = self.read()
        self.assertFalse(value['available'])
        self.assertIsNone(value['cpu_temperature_c'])
        self.live.assert_not_called()

    def test_missing_elevation(self):
        self.packet['status'] = 'ELEVATION_REQUIRED'
        self.assertIn('approval', self.read()['reason'])

    def test_stale_sample(self):
        self.packet['sampled_at'] = (self.now - dt.timedelta(seconds=6)).isoformat()
        self.assertEqual(self.read()['status'], 'STALE')

    def test_future_sample(self):
        self.packet['sampled_at'] = (self.now + dt.timedelta(seconds=10)).isoformat()
        self.assertEqual(self.read()['status'], 'STALE')

    def test_timezone_required(self):
        self.packet['sampled_at'] = self.now.replace(tzinfo=None).isoformat()
        with self.assertRaises(ValueError): self.read()

    def test_process_identity_mismatch(self):
        self.live.return_value = False
        self.assertEqual(self.read()['status'], 'PROCESS_UNVERIFIED')

    def test_invalid_numbers(self):
        for value in (True, float('nan'), float('inf'), -1, 0, 160, '88'):
            with self.subTest(value=value):
                self.packet['cpu']['package_temp_c'] = value
                with self.assertRaises(ValueError): self.read()

    def test_null_package_not_replaced_by_max(self):
        self.packet['cpu']['package_temp_c'] = None
        self.assertFalse(self.read()['available'])

    def test_missing_average_stays_null(self):
        self.packet['cpu']['core_average_temp_c'] = None
        self.assertIsNone(self.read()['core_average_temp_c'])

    def test_gpu_or_motherboard_not_cpu(self):
        self.packet['sensor_mapping']['hardware_id'] = '/mainboard/0'
        with self.assertRaises(ValueError): self.read()

    def test_raw_sensor_match_required(self):
        self.packet['sensors'][0]['value'] = 50
        with self.assertRaises(ValueError): self.read()

    def test_sensor_identity_required(self):
        self.packet['sensors'][0]['identifier'] = '/other/temperature/0'
        with self.assertRaises(ValueError): self.read()

    def test_duplicate_ids_rejected(self):
        self.packet['sensors'].append(copy.deepcopy(self.packet['sensors'][0]))
        with self.assertRaises(ValueError): self.read()

    def test_ready_requires_driver(self):
        self.packet['driver_installed'] = False
        with self.assertRaises(ValueError): self.read()

    def test_ready_requires_elevation(self):
        self.packet['elevated'] = False
        with self.assertRaises(ValueError): self.read()

    def test_wrong_application(self):
        self.packet['application_id'] = 'fake'
        with self.assertRaises(ValueError): self.read()

    def test_no_fan_capability(self):
        self.packet['fan_controls'] = True
        with self.assertRaises(ValueError): self.read()

    def test_unknown_state(self):
        self.packet['status'] = 'MAYBE_OK'
        with self.assertRaises(ValueError): self.read()

    def test_invalid_sequence(self):
        self.packet['sequence'] = True
        with self.assertRaises(ValueError): self.read()

    def test_file_failures_bounded(self):
        with tempfile.TemporaryDirectory(prefix='CEC-sensor-bridge-') as directory:
            file = Path(directory) / 'status.json'
            self.assertEqual(bridge.read_snapshot(file)['status'], 'NOT_STARTED')
            file.write_text('{broken')
            self.assertEqual(bridge.read_snapshot(file)['status'], 'INVALID_PACKET')
            file.write_bytes(b' ' * 128001)
            self.assertEqual(bridge.read_snapshot(file)['status'], 'INVALID_PACKET')
            file.write_text(json.dumps(self.packet))
            self.assertTrue(bridge.read_snapshot(file, self.now, self.live)['available'])

    def test_exact_sensor_type(self):
        self.packet['sensors'][0]['type'] = 'Power'
        with self.assertRaises(ValueError): self.read()


if __name__ == '__main__': unittest.main(verbosity=2)
