from datetime import date, timedelta
import unittest
import pandas as pd

from rotation_snapshot import build

THEMES = {"低軌衛星": ["0011", "0012", "0013"], "光通訊": ["0021", "0022", "0013"]}
DAYS = pd.bdate_range("2026-09-01", periods=55)
CODES = ["TSE", "0011", "0012", "0013", "0021", "0022"]

def history():
    return pd.DataFrame([
        {"date": day, "stock": code, "close": 100, "volume": 600 if i >= 36 and code in ["0011", "0012"] else 100}
        for i, day in enumerate(DAYS) for code in CODES
    ])

class SnapshotTest(unittest.TestCase):
    def test_replay_and_turnover_shares(self):
        cutoff = DAYS[-2].date()
        data = history()
        result = build(data, cutoff, THEMES)
        self.assertEqual(result["as_of"], cutoff.isoformat())
        self.assertEqual(len(result["frames"]), 25)
        self.assertLess(result["frames"][0]["themes"][0]["share"], result["frames"][-1]["themes"][0]["share"])
        self.assertGreater(result["frames"][-1]["themes"][0]["delta"], 0)
        self.assertLess(result["frames"][-1]["themes"][1]["delta"], 0)
        for frame in result["frames"]:
            self.assertAlmostEqual(sum(t["share"] for t in frame["themes"]), 100, places=3)
        changed = data.copy()
        changed.loc[changed.date > pd.Timestamp(cutoff), "close"] = 9999
        self.assertEqual(result, build(changed, cutoff, THEMES))

    def test_missing_day_preserves_previous_version(self):
        with self.assertRaisesRegex(ValueError, "尚無完整"):
            build(history(), DAYS[-1].date()+timedelta(days=1), THEMES)

    def test_missing_symbol(self):
        with self.assertRaisesRegex(ValueError, "覆蓋率不足"):
            build(history().query("stock != '0011'"), DAYS[-1].date(), THEMES)

    def test_duplicate_records(self):
        data = history()
        with self.assertRaisesRegex(ValueError, "重複"):
            build(pd.concat([data, data.iloc[[-1]]]), DAYS[-1].date(), THEMES)

if __name__ == "__main__":
    unittest.main()
