import unittest

import pandas as pd

from money_flow import (
    consecutive_streaks,
    detect_tide_flips,
    estimate_amounts,
    freshness_report,
    joint_rankings,
    muted_gain_candidates,
    sector_snapshot,
)
from themes import CODE_TO_THEME, THEMES, validate_themes


def _daily():
    rows = []
    dates = [f"2026-12-{day:02d}" for day in range(1, 13)]
    # 2330 turns from outflow to inflow; 2317 stays selling.
    for index, day in enumerate(dates):
        tsmc = -2000 if index < 6 else 4000
        foxconn = -1500
        rows.append({"date": day, "code": "2330", "name": "台積電", "market": "上市",
                     "net_shares": tsmc, "foreign_shares": tsmc, "trust_shares": 800, "dealer_shares": 100})
        rows.append({"date": day, "code": "2317", "name": "鴻海", "market": "上市",
                     "net_shares": foxconn, "foreign_shares": foxconn, "trust_shares": -200, "dealer_shares": 50})
    return pd.DataFrame(rows)


def _mapping():
    return pd.DataFrame([
        {"code": "2330", "market": "上市", "industry_code": "24", "sector": "半導體業"},
        {"code": "2317", "market": "上市", "industry_code": "31", "sector": "其他電子業"},
    ])


def _prices():
    return pd.DataFrame([
        {"code": "2330", "market": "上市", "close": 1000.0},
        {"code": "2317", "market": "上市", "close": 200.0},
    ])


class ThemeMappingTest(unittest.TestCase):
    def test_theme_codes_are_unique(self):
        self.assertEqual(validate_themes(), [])
        seen = []
        for codes in THEMES.values():
            seen.extend(codes)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(CODE_TO_THEME["2330"], "晶圓代工")


class MoneyFlowTest(unittest.TestCase):
    def test_institutional_split_aggregation(self):
        valued = estimate_amounts(_daily(), _prices())
        latest = valued[valued.date == "2026-12-12"]
        tsmc = latest[latest.code == "2330"].iloc[0]
        self.assertAlmostEqual(tsmc.foreign_amount, 4000 * 1000 / 1e8)
        self.assertAlmostEqual(tsmc.trust_amount, 800 * 1000 / 1e8)
        sector, stocks, meta = sector_snapshot(_daily(), _mapping(), _prices(), "industry", "2026-12-12")
        self.assertFalse(sector.empty)
        self.assertIn("foreign_5d", sector.columns)
        self.assertIn("trust_5d", stocks.columns)
        self.assertEqual(meta["as_of"], "2026-12-12")

    def test_tide_flip_detection(self):
        current = pd.DataFrame([
            {"sector": "晶圓代工", "net_5d": 1.2, "momentum": 0.4},
            {"sector": "航運", "net_5d": -0.8, "momentum": -0.3},
        ])
        previous = pd.DataFrame([
            {"sector": "晶圓代工", "net_5d": -0.5, "momentum": -0.1},
            {"sector": "航運", "net_5d": 0.6, "momentum": 0.2},
        ])
        flips = detect_tide_flips(current, previous)
        mapping = dict(zip(flips.sector, flips.flip))
        self.assertEqual(mapping["晶圓代工"], "漲潮")
        self.assertEqual(mapping["航運"], "退潮")

    def test_streak_calculation(self):
        streaks = consecutive_streaks(_daily(), min_days=3)
        foxconn = streaks[streaks.code == "2317"].iloc[0]
        self.assertEqual(foxconn.direction, "連賣")
        self.assertGreaterEqual(int(foxconn.streak), 3)
        tsmc = streaks[streaks.code == "2330"].iloc[0]
        self.assertEqual(tsmc.direction, "連買")
        self.assertEqual(int(tsmc.streak), 6)

    def test_joint_rankings_threshold(self):
        stocks = pd.DataFrame([
            {"code": "2330", "name": "台積電", "foreign_5d": 1.2, "trust_5d": 0.8, "net_5d": 2.0},
            {"code": "2317", "name": "鴻海", "foreign_5d": -1.1, "trust_5d": -0.7, "net_5d": -1.8},
            {"code": "2454", "name": "聯發科", "foreign_5d": 2.0, "trust_5d": 0.1, "net_5d": 2.1},
        ])
        ranked = joint_rankings(stocks, threshold_yi=0.5)
        self.assertEqual(list(ranked["同買"].code), ["2330"])
        self.assertEqual(list(ranked["同賣"].code), ["2317"])

    def test_muted_gain_requires_real_returns(self):
        stocks = pd.DataFrame([
            {"code": "2330", "market": "上市", "name": "台積電", "net_5d": 3.2},
            {"code": "2317", "market": "上市", "name": "鴻海", "net_5d": 2.4},
        ])
        empty = muted_gain_candidates(stocks, pd.DataFrame())
        self.assertTrue(empty.empty)
        returns = pd.DataFrame([
            {"code": "2330", "market": "上市", "return_5d": 0.8},
            {"code": "2317", "market": "上市", "return_5d": 6.5},
        ])
        picked = muted_gain_candidates(stocks, returns, min_buy_yi=1.0, max_return_pct=2.0)
        self.assertEqual(list(picked.code), ["2330"])

    def test_empty_data_is_graceful(self):
        sector, stocks, meta = sector_snapshot(pd.DataFrame(), pd.DataFrame(), pd.DataFrame())
        self.assertTrue(sector.empty)
        self.assertTrue(stocks.empty)
        self.assertEqual(detect_tide_flips(sector, stocks).empty, True)
        self.assertTrue(consecutive_streaks(pd.DataFrame()).empty)
        self.assertTrue(joint_rankings(pd.DataFrame())["同買"].empty)

    def test_freshness_does_not_call_old_data_today(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 23, 10, 0, tzinfo=ZoneInfo("Asia/Taipei"))
        report = freshness_report("2026-12-22", now)
        self.assertTrue(report["stale_vs_today"])
        self.assertIn("2026-12-22", report["label"])
        self.assertNotIn("與今日交易日一致", report["label"])


if __name__ == "__main__":
    unittest.main()
