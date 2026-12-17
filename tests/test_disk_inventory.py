import sys as _sys
from pathlib import Path as _P

_ROOT = _P(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "portable_backend")):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
import types
import unittest
from unittest.mock import patch

from disk_inventory import DiskRates, read_inventory, validate_inventory


def counter(read, write):
    return types.SimpleNamespace(read_bytes=read, write_bytes=write)


class DiskRateTests(unittest.TestCase):
    def test_first_sample_unknown(self):
        rows, totals = DiskRates().sample(1, {'PhysicalDrive0': counter(10, 20)})
        self.assertIsNone(rows[0]['read_bps'])
        self.assertIsNone(totals['disk_write_bps'])

    def test_per_disk_rates_and_combined_total_same_clock(self):
        rates = DiskRates()
        rates.sample(1, {'a': counter(10, 20), 'b': counter(100, 200)})
        rows, totals = rates.sample(3, {'a': counter(30, 60), 'b': counter(200, 300)})
        self.assertEqual(rows, [{'key': 'a', 'read_bps': 10, 'write_bps': 20},
                                {'key': 'b', 'read_bps': 50, 'write_bps': 50}])
        self.assertEqual(totals, {'disk_read_bps': 60, 'disk_write_bps': 70})

    def test_reset_unknown_not_fake_zero(self):
        rates = DiskRates()
        rates.sample(1, {'a': counter(100, 100)})
        rows, totals = rates.sample(2, {'a': counter(1, 200)})
        self.assertIsNone(rows[0]['read_bps'])
        self.assertIsNone(rows[0]['write_bps'])
        self.assertIsNone(totals['disk_read_bps'])

    def test_missing_and_reappearing_disk(self):
        rates = DiskRates()
        rates.sample(1, {'a': counter(100, 100)})
        self.assertEqual(rates.sample(2, {})[0], [])
        self.assertIsNone(rates.sample(3, {'a': counter(200, 200)})[0][0]['read_bps'])

    def test_mixed_ready_new_disk_overall_unknown(self):
        rates = DiskRates()
        rates.sample(1, {'a': counter(10, 10)})
        rows, totals = rates.sample(2, {'a': counter(20, 20), 'b': counter(100, 100)})
        self.assertEqual(rows[0]['read_bps'], 10)
        self.assertIsNone(totals['disk_read_bps'])

    def test_nonadvancing_clock_unknown(self):
        rates = DiskRates()
        rates.sample(1, {'a': counter(10, 20)})
        self.assertIsNone(rates.sample(1, {'a': counter(20, 30)})[1]['disk_read_bps'])


class InventoryTests(unittest.TestCase):
    def test_maps_actual_index_not_drive_letter_order(self):
        rows = [{'key': 'PhysicalDrive1', 'index': 1, 'model': 'SSD', 'size_bytes': 100, 'volumes': ['F:']},
                {'key': 'PhysicalDrive2', 'index': 2, 'model': 'NVMe', 'size_bytes': 200, 'volumes': ['D:']}]
        self.assertEqual(validate_inventory(rows)[0]['volumes'], ['F:'])

    def test_duplicate_index_rejected(self):
        row = {'key': 'PhysicalDrive1', 'index': 1, 'size_bytes': 100, 'volumes': []}
        with self.assertRaises(ValueError):
            validate_inventory([row, row])

    def test_mismatched_identity_rejected(self):
        with self.assertRaises(ValueError):
            validate_inventory([{'key': 'PhysicalDrive0', 'index': 1, 'size_bytes': 100, 'volumes': ['C:']}])

    def test_untrusted_volume_rejected(self):
        with self.assertRaises(ValueError):
            validate_inventory([{'key': 'PhysicalDrive0', 'index': 0, 'size_bytes': 100, 'volumes': ['../../']}])

    def test_empty_is_not_fabricated_inventory(self):
        self.assertEqual(validate_inventory([]), [])

    def test_query_failure_is_visible(self):
        with patch('disk_inventory.os.name', 'nt'), patch('disk_inventory.run_external', side_effect=OSError('CIM unavailable')):
            result = read_inventory()
        self.assertEqual(result['status'], 'UNAVAILABLE')
        self.assertEqual(result['disks'], [])
        self.assertIn('CIM unavailable', result['error'])


if __name__ == '__main__':
    unittest.main()
