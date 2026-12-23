import unittest

import pandas as pd

from chart_export import export_quadrant_png
from turnover_quadrant import (
    FLAT,
    Q1,
    Q2,
    Q3,
    Q4,
    SCOPE_NOTE,
    build_quadrant_frame,
    classify_quadrant,
    collect_quadrant_snapshot,
    daily_return_pct,
    parse_signed_change,
    share_delta,
    turnover_share,
    weighted_return,
)


def _quotes(rows):
    return pd.DataFrame(rows)


def _mapping():
    return pd.DataFrame([
        {"code": "2330", "market": "上市", "industry_code": "24", "sector": "半導體業"},
        {"code": "2317", "market": "上市", "industry_code": "31", "sector": "其他電子業"},
        {"code": "1101", "market": "上市", "industry_code": "01", "sector": "水泥工業"},
    ])


class TurnoverQuadrantMathTest(unittest.TestCase):
    def test_share_delta_is_percentage_points(self):
        self.assertAlmostEqual(turnover_share(25, 200), 12.5)
        self.assertAlmostEqual(share_delta(12.5, 10.0), 2.5)
        self.assertNotEqual(share_delta(12.5, 10.0), 25.0)

    def test_zero_or_missing_previous_market_turnover(self):
        self.assertNotEqual(turnover_share(10, 0), turnover_share(10, 0))
        today = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 80.0, "return_pct": 1.2, "close": 100, "change": 1.2},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 20.0, "return_pct": -0.4, "close": 50, "change": -0.2},
        ])
        prev = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 0.0, "return_pct": 0.0, "close": 99, "change": 0},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 0.0, "return_pct": 0.0, "close": 50, "change": 0},
        ])
        frame, warnings = build_quadrant_frame(today, prev, _mapping(), "industry")
        self.assertTrue(frame.empty)
        self.assertTrue(any("前一交易日市場總成交金額" in item for item in warnings))

    def test_missing_previous_sector_turnover_is_skipped(self):
        today = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 70.0, "return_pct": 1.0, "close": 100, "change": 1},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 30.0, "return_pct": -1.0, "close": 50, "change": -0.5},
        ])
        prev = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 50.0, "return_pct": 0.5, "close": 99, "change": 0.5},
        ])
        frame, warnings = build_quadrant_frame(today, prev, _mapping(), "industry")
        self.assertEqual(set(frame["sector"]), {"半導體業"})
        self.assertTrue(any("其他電子業" in item and "缺少前一交易日" in item for item in warnings))

    def test_quadrant_classification(self):
        self.assertEqual(classify_quadrant(1.2, 0.8), Q1)
        self.assertEqual(classify_quadrant(-0.5, 0.4), Q2)
        self.assertEqual(classify_quadrant(-1.1, -2.0), Q3)
        self.assertEqual(classify_quadrant(0.7, -0.3), Q4)
        self.assertEqual(classify_quadrant(0.0, 1.2), FLAT)
        self.assertEqual(classify_quadrant(0.4, 0.0), FLAT)
        self.assertEqual(classify_quadrant(None, 1.0), "資料不足")

    def test_weighted_return_and_official_index_basis(self):
        members = pd.DataFrame([
            {"return_pct": 2.0, "turnover": 75.0},
            {"return_pct": -2.0, "turnover": 25.0},
        ])
        self.assertAlmostEqual(weighted_return(members), 1.0)
        today = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 80.0, "return_pct": 1.5, "close": 100, "change": 1.5},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 20.0, "return_pct": -1.0, "close": 50, "change": -0.5},
        ])
        prev = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 60.0, "return_pct": 0.2, "close": 98, "change": 0.2},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 40.0, "return_pct": -0.2, "close": 51, "change": -0.1},
        ])
        frame, _ = build_quadrant_frame(
            today, prev, _mapping(), "industry", {"半導體類指數": -2.23, "其他電子類指數": -1.73}
        )
        semi = frame[frame.sector == "半導體業"].iloc[0]
        self.assertAlmostEqual(semi.share_today, 80.0)
        self.assertAlmostEqual(semi.share_prev, 60.0)
        self.assertAlmostEqual(semi.share_delta, 20.0)
        self.assertAlmostEqual(semi.daily_return, -2.23)
        self.assertIn("半導體類指數", semi.return_basis)
        self.assertEqual(semi.quadrant, Q4)

    def test_theme_uses_weighted_constituent_return(self):
        today = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 80.0, "return_pct": 1.5, "close": 100, "change": 1.5},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 20.0, "return_pct": -1.0, "close": 50, "change": -0.5},
        ])
        prev = _quotes([
            {"code": "2330", "name": "台積電", "market": "上市", "turnover": 60.0, "return_pct": 0.2, "close": 98, "change": 0.2},
            {"code": "2317", "name": "鴻海", "market": "上市", "turnover": 40.0, "return_pct": -0.2, "close": 51, "change": -0.1},
        ])
        frame, _ = build_quadrant_frame(today, prev, _mapping(), "theme", {"半導體類指數": -9.9})
        # 2330 屬晶圓代工主題；沒有官方主題指數，應使用成份股加權漲跌幅。
        wafer = frame[frame.sector == "晶圓代工"].iloc[0]
        self.assertAlmostEqual(wafer.daily_return, 1.5)
        self.assertIn("加權", wafer.return_basis)

    def test_parse_change_and_return(self):
        self.assertEqual(parse_signed_change("<p style= color:green>-</p>", "50.00"), -50.0)
        self.assertEqual(parse_signed_change("<p style= color:red>+</p>", "70.00"), 70.0)
        self.assertAlmostEqual(daily_return_pct(2145, -50), 100 * -50 / 2195)

    def test_empty_and_partial_api_degrade(self):
        def empty_twse(day):
            return pd.DataFrame(), {}, [f"上市 {day.isoformat()} 行情取得失敗：timeout"]

        snapshot = collect_quadrant_snapshot(
            "industry",
            today=__import__("datetime").date(2026, 12, 23),
            fetch_twse=empty_twse,
            fetch_tpex=lambda day: (pd.DataFrame(), ["上櫃失敗"]),
            fetch_mapping=lambda: (_mapping(), []),
            use_cache=False,
        )
        self.assertTrue(snapshot["degraded"])
        self.assertTrue(snapshot["frame"].empty)
        self.assertTrue(snapshot["warnings"])
        self.assertIn("市場熱度代理", SCOPE_NOTE)
        self.assertIn("非三大法人買賣超金額", SCOPE_NOTE)

        days = {
            "2026-12-23": _quotes([
                {"date": "2026-12-23", "code": "2330", "name": "台積電", "market": "上市", "turnover": 80.0, "return_pct": 1.0, "close": 100, "change": 1},
                {"date": "2026-12-23", "code": "2317", "name": "鴻海", "market": "上市", "turnover": 20.0, "return_pct": -1.0, "close": 50, "change": -0.5},
            ]),
            "2026-12-22": _quotes([
                {"date": "2026-12-22", "code": "2330", "name": "台積電", "market": "上市", "turnover": 60.0, "return_pct": 0.2, "close": 99, "change": 0.2},
                {"date": "2026-12-22", "code": "2317", "name": "鴻海", "market": "上市", "turnover": 40.0, "return_pct": -0.2, "close": 50.5, "change": -0.1},
            ]),
        }

        def partial_twse(day):
            frame = days.get(day.isoformat(), pd.DataFrame())
            return frame, {"半導體類指數": 1.1, "其他電子類指數": -0.8}, []

        snapshot = collect_quadrant_snapshot(
            "industry",
            today=__import__("datetime").date(2026, 12, 23),
            fetch_twse=partial_twse,
            fetch_tpex=lambda day: (pd.DataFrame(), [f"上櫃 {day.isoformat()} 行情取得失敗：SSL"]),
            fetch_mapping=lambda: (_mapping(), []),
            use_cache=False,
        )
        self.assertEqual(snapshot["as_of"], "2026-12-23")
        self.assertEqual(snapshot["prev_date"], "2026-12-22")
        self.assertEqual(snapshot["markets"], ["上市"])
        self.assertTrue(snapshot["degraded"])
        self.assertFalse(snapshot["frame"].empty)
        self.assertTrue(any("上櫃" in item for item in snapshot["warnings"]))

    def test_png_export_optional_without_matplotlib(self):
        frame = pd.DataFrame([
            {"sector": "半導體業", "share_delta": 1.2, "daily_return": -0.8, "quadrant": Q4},
        ])
        result = export_quadrant_png(frame, "2026-12-23", "2026-12-22", "/tmp/turnover_quadrant_test.png")
        self.assertTrue(result is None or str(result).endswith(".png"))


if __name__ == "__main__":
    unittest.main()
