import unittest
from unittest.mock import patch

import pandas as pd

from market_history import history


class MarketHistoryTest(unittest.TestCase):
    def test_min_rows_and_adjustment_are_independent(self):
        bars = pd.DataFrame(
            {name: [100] * 30 for name in ("Open", "High", "Low", "Close", "Volume")},
            index=pd.date_range("2026-01-01", periods=30, name="Date"),
        )
        fetch = history.__wrapped__
        with patch("market_history.yf.download", return_value=bars) as download:
            data, failed = fetch(["2313.TW"], 365)
            self.assertTrue(data.empty)
            self.assertEqual(failed, ["2313.TW"])
            self.assertTrue(download.call_args.kwargs["auto_adjust"])

            data, failed = fetch(["2313.TW"], 365, min_rows=30, auto_adjust=False)
            self.assertEqual(len(data), 30)
            self.assertEqual(failed, [])
            self.assertFalse(download.call_args.kwargs["auto_adjust"])
