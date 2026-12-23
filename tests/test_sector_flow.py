import unittest
from unittest.mock import patch

import pandas as pd
import requests

from sector_flow import (
    INDUSTRY_TIMEOUT,
    aggregate_flow,
    coverage_warnings,
    fetch_industry_mapping,
    is_ordinary_stock,
    mapping_coverage,
    timeout_for,
)


class SectorFlowCompatTest(unittest.TestCase):
    def test_ordinary_stock_filter(self):
        self.assertTrue(is_ordinary_stock("2330"))
        self.assertFalse(is_ordinary_stock("0050"))
        self.assertFalse(is_ordinary_stock("00981A"))

    def test_empty_aggregate_does_not_crash(self):
        sector, stocks, stats = aggregate_flow(pd.DataFrame(), pd.DataFrame(), pd.DataFrame())
        self.assertTrue(sector.empty)
        self.assertTrue(stocks.empty)
        self.assertEqual(stats["total_stocks"], 0)

    def test_tpex_industry_timeout_is_longer(self):
        self.assertGreaterEqual(timeout_for("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"), 45)
        self.assertGreaterEqual(INDUSTRY_TIMEOUT, 45)

    def test_failed_tpex_mapping_is_retried_and_warned(self):
        calls = []

        def getter(url, retries=0, timeout=None):
            calls.append({"url": url, "retries": retries, "timeout": timeout})
            if "mopsfin_t187ap03_O" in url:
                raise requests.Timeout("slow tpex mapping")
            return [{"公司代號": "2330", "產業別": "24"}]

        mapping, warnings = fetch_industry_mapping(getter=getter)
        self.assertEqual(list(mapping.code), ["2330"])
        self.assertTrue(any("上櫃產業分類取得失敗" in item for item in warnings))
        tpex_calls = [item for item in calls if "mopsfin_t187ap03_O" in item["url"]]
        self.assertEqual(len(tpex_calls), 1)
        self.assertGreaterEqual(tpex_calls[0]["retries"], 3)
        self.assertGreaterEqual(tpex_calls[0]["timeout"], 45)

    def test_otc_drop_is_counted_and_not_silent(self):
        daily = pd.DataFrame([
            {"date": "2026-12-22", "code": "2330", "name": "台積電", "market": "上市", "net_shares": 1000},
            {"date": "2026-12-22", "code": "6488", "name": "環球晶", "market": "上櫃", "net_shares": 800},
        ])
        mapping = pd.DataFrame([
            {"code": "2330", "market": "上市", "industry_code": "24", "sector": "半導體業"},
        ])
        prices = pd.DataFrame([
            {"code": "2330", "market": "上市", "close": 1000.0},
            {"code": "6488", "market": "上櫃", "close": 500.0},
        ])
        coverage = mapping_coverage(daily, mapping)
        self.assertEqual(coverage["otc_unmapped"], 1)
        self.assertEqual(coverage["listed_unmapped"], 0)
        warnings = coverage_warnings(coverage)
        self.assertTrue(any("上櫃有 1 檔" in item for item in warnings))
        sector, stocks, stats = aggregate_flow(daily, mapping, prices, "industry")
        self.assertEqual(stats["otc_unmapped"], 1)
        self.assertEqual(stats["mapped_markets"], ["上市"])
        self.assertNotIn("上櫃", stats["mapped_markets"])
        self.assertTrue((stocks.market == "上市").all())

    def test_retry_backoff_on_timeout(self):
        attempts = {"n": 0}

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"ok": True}

        def fake_get(*args, **kwargs):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise requests.Timeout("temporary")
            return FakeResponse()

        with patch("sector_flow.requests.get", side_effect=fake_get), patch("sector_flow.time.sleep") as sleeper:
            from sector_flow import _get_json
            payload = _get_json("https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", retries=3, timeout=45)
        self.assertEqual(payload, {"ok": True})
        self.assertEqual(attempts["n"], 3)
        self.assertGreaterEqual(sleeper.call_count, 2)


if __name__ == "__main__":
    unittest.main()
