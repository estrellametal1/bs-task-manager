"""Wireless counters should never silently mix with network totals."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "portable_backend"))
from system_metrics import _wifi_rates


class WirelessRateTests(unittest.TestCase):
    @patch("system_metrics._wifi_counters")
    def test_rate_units_and_active_adapter_total(self, counters):
        counters.side_effect = [{1: (0, 10), 2: (0, 20)}, {1: (30, 35), 2: (70, 45)}]
        rates, baseline = _wifi_rates(1, None)
        self.assertIsNone(rates["wifi_recv_bps"])
        self.assertIsNone(rates["wifi_sent_bps"])
        rates, _ = _wifi_rates(3, baseline)
        self.assertEqual(rates, {"wifi_count": 2, "wifi_recv_bps": 50, "wifi_sent_bps": 25})

    @patch("system_metrics._wifi_counters", return_value={1: (10, 100)})
    def test_reset_and_adapter_switch(self, counters):
        rates, _ = _wifi_rates(2, (1, {1: (25, 100)}))
        self.assertIsNone(rates["wifi_recv_bps"])
        self.assertEqual(rates["wifi_sent_bps"], 0)
        rates, _ = _wifi_rates(2, (1, {2: (25, 100)}))
        self.assertIsNone(rates["wifi_sent_bps"])

    @patch("system_metrics._wifi_counters", side_effect=OSError)
    def test_sampling_failure_clears_baseline(self, counters):
        rates, baseline = _wifi_rates(2, (1, {1: (25, 100)}))
        self.assertEqual(rates["wifi_count"], 0)
        self.assertIsNone(rates["wifi_sent_bps"])
        self.assertEqual(baseline, (2, {}))
