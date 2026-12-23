import unittest

import pandas as pd

from alerts import build_digest, digest_markdown, evaluate_alerts, load_rules


class AlertRuleTest(unittest.TestCase):
    def test_default_rules_load(self):
        rules = load_rules()
        self.assertTrue(rules["tide"]["enabled"])
        self.assertEqual(rules["joint"]["threshold_yi"], 0.5)
        self.assertEqual(rules["streak"]["min_days"], 3)

    def test_alert_rules_respect_thresholds(self):
        bundle = {
            "stocks": pd.DataFrame([
                {"code": "2330", "market": "上市", "name": "台積電", "foreign_5d": 1.2, "trust_5d": 0.9, "net_5d": 2.1},
                {"code": "2317", "market": "上市", "name": "鴻海", "foreign_5d": 0.2, "trust_5d": 0.2, "net_5d": 0.4},
            ]),
            "daily": pd.DataFrame([
                {"date": "2026-12-10", "code": "2330", "market": "上市", "name": "台積電", "net_shares": 100},
                {"date": "2026-12-11", "code": "2330", "market": "上市", "name": "台積電", "net_shares": 120},
                {"date": "2026-12-12", "code": "2330", "market": "上市", "name": "台積電", "net_shares": 80},
            ]),
            "flips": pd.DataFrame([
                {"sector": "晶圓代工", "flip": "漲潮", "prev_net_5d": -0.4, "net_5d": 1.1, "momentum": 0.3},
            ]),
            "returns": pd.DataFrame([
                {"code": "2330", "market": "上市", "return_5d": 0.5},
            ]),
        }
        rules = {
            "tide": {"enabled": True},
            "joint": {"enabled": True, "threshold_yi": 0.5, "window": "5d"},
            "streak": {"enabled": True, "min_days": 3, "column": "net_shares"},
            "muted": {"enabled": True, "min_buy_yi": 1.0, "max_return_pct": 2.0},
        }
        result = evaluate_alerts(bundle, rules)
        types = {item["type"] for item in result["alerts"]}
        self.assertIn("tide_flip", types)
        self.assertIn("joint_buy", types)
        self.assertIn("streak", types)
        self.assertIn("muted_gain", types)
        titles = " ".join(item["title"] for item in result["alerts"])
        self.assertIn("台積電", titles)
        self.assertNotIn("鴻海", titles)

    def test_digest_handles_empty_bundle(self):
        digest = build_digest(
            {
                "as_of": None,
                "freshness": {"label": "尚無可用交易日資料", "level": "error"},
                "official": {"combined": None},
                "warnings": ["測試警告"],
                "sector": pd.DataFrame(),
                "stocks": pd.DataFrame(),
                "flips": pd.DataFrame(),
                "daily": pd.DataFrame(),
                "returns": pd.DataFrame(),
                "dates": [],
            },
            load_rules(),
        )
        self.assertEqual(digest["alerts"], [])
        markdown = digest_markdown(digest)
        self.assertIn("尚無可用交易日資料", markdown)
        self.assertIn("這是資金流向整理，不是買賣建議。", markdown)
        self.assertIn("三大法人買賣超股數 × 最新收盤價的估算", digest["header"])

    def test_digest_official_amounts_use_yi_units(self):
        digest = build_digest(
            {
                "as_of": "2026-12-23",
                "freshness": {"label": "資料日期 2026-12-23", "level": "ok"},
                "official": {"combined": {
                    "foreign_net": -18482000000,
                    "trust_net": 1083000000,
                    "dealer_net": 54000000,
                    "total_net": -17344000000,
                }},
                "warnings": [],
                "sector": pd.DataFrame(),
                "stocks": pd.DataFrame(),
                "flips": pd.DataFrame(),
                "daily": pd.DataFrame(),
                "returns": pd.DataFrame(),
                "dates": ["2026-12-23"],
            },
            load_rules(),
        )
        markdown = digest_markdown(digest)
        self.assertIn("官方三大法人（上市＋上櫃，億元）", markdown)
        self.assertIn("-184.82 億元", markdown)
        self.assertNotIn("上市＋上櫃，元", markdown)


if __name__ == "__main__":
    unittest.main()
