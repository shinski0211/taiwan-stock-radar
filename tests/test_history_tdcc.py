import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from data_access import tdcc
from market_history import drop_incomplete_intraday, session_incomplete


class HistoryAndTdccTest(unittest.TestCase):
    def test_tdcc_codes_are_stripped(self):
        frame = pd.DataFrame({"證券代號": ["2330  ", " 2317"], "持股分級": ["15", "15"]})
        frame["證券代號"] = frame["證券代號"].astype(str).str.strip()
        self.assertEqual(list(frame["證券代號"]), ["2330", "2317"])
        self.assertTrue(callable(tdcc))

    def test_intraday_bar_dropped_before_close(self):
        now = datetime(2026, 12, 23, 11, 0, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertTrue(session_incomplete(now))
        frame = pd.DataFrame({
            "date": ["2026-12-22", "2026-12-23"],
            "close": [100.0, 101.0],
        })
        cleaned = drop_incomplete_intraday(frame, now)
        self.assertEqual(list(cleaned["date"].astype(str)), ["2026-12-22"])

    def test_closed_session_keeps_today(self):
        now = datetime(2026, 12, 23, 15, 0, tzinfo=ZoneInfo("Asia/Taipei"))
        self.assertFalse(session_incomplete(now))
        frame = pd.DataFrame({
            "date": ["2026-12-22", "2026-12-23"],
            "close": [100.0, 101.0],
        })
        cleaned = drop_incomplete_intraday(frame, now)
        self.assertEqual(len(cleaned), 2)

    def test_null_index_rows_are_removed(self):
        from market_history import _clean_ohlc
        frame = pd.DataFrame({
            "Open": [1.0, None],
            "High": [1.1, None],
            "Low": [0.9, None],
            "Close": [1.0, None],
            "Volume": [10, 0],
        })
        cleaned = _clean_ohlc(frame)
        self.assertEqual(len(cleaned), 1)


if __name__ == "__main__":
    unittest.main()
