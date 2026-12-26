import os
import unittest
from unittest.mock import AsyncMock, patch

import pandas as pd
from fastapi.testclient import TestClient

from app import app
from cache_paths import cache_dir, cache_file, write_pickle, read_pickle


def _bundle():
    sector = pd.DataFrame([
        {"sector": "晶圓代工", "tide": "漲潮", "quadrant": "加速流入", "direction": "流入",
         "buy_count": 3, "stock_count": 5, "net_5d": 12.5, "momentum": 3.2, "net_20d": 20.0,
         "size_20d": 40.0, "top_name": "台積電"},
        {"sector": "航運", "tide": "退潮", "quadrant": "加速流出", "direction": "流出",
         "buy_count": 1, "stock_count": 4, "net_5d": -6.4, "momentum": -2.1, "net_20d": -8.0,
         "size_20d": 18.0, "top_name": "長榮"},
    ])
    flips = pd.DataFrame([
        {"sector": "晶圓代工", "flip": "漲潮", "prev_net_5d": -1.2, "net_5d": 12.5, "momentum": 3.2},
    ])
    stocks = pd.DataFrame([
        {"code": "2330", "name": "台積電", "sector": "晶圓代工", "market": "上市",
         "foreign_5d": 8.0, "trust_5d": 3.1, "dealer_5d": 1.4, "net_5d": 12.5, "net_1d": 2.2,
         "net_20d": 20.0, "close": 1000.0},
    ])
    return {
        "dates": ["2026-12-01", "2026-12-02"],
        "as_of": "2026-12-02",
        "sector": sector,
        "stocks": stocks,
        "flips": flips,
        "daily": pd.DataFrame([
            {"date": "2026-12-01", "code": "2330", "market": "上市", "name": "台積電", "net_shares": 100},
            {"date": "2026-12-02", "code": "2330", "market": "上市", "name": "台積電", "net_shares": 120},
        ]),
        "returns": pd.DataFrame([{"code": "2330", "market": "上市", "return_5d": 0.4}]),
        "official": {"combined": {"foreign_net": 1.2e9, "trust_net": -3.4e8, "dealer_net": 1.1e8, "total_net": 9.7e8}},
        "freshness": {"label": "資料日期 2026-12-02", "level": "ok"},
        "warnings": [],
        "fetched_markets": ["上市", "上櫃"],
        "mapped_markets": ["上市", "上櫃"],
        "theme_mapped": 1,
        "stock_count": 1,
        "degraded": False,
    }


def _quadrant():
    frame = pd.DataFrame([
        {"sector": "半導體業", "quadrant_code": "Q1", "quadrant": "價量齊揚",
         "share_delta": 1.2, "share_today": 18.0, "share_prev": 16.8,
         "daily_return": 1.5, "return_basis": "上市類指數", "stock_count": 10, "turnover": 1.0e11},
        {"sector": "航運業", "quadrant_code": "Q3", "quadrant": "資金撤出／修正",
         "share_delta": -0.8, "share_today": 3.1, "share_prev": 3.9,
         "daily_return": -1.1, "return_basis": "上市類指數", "stock_count": 6, "turnover": 2.0e10},
    ])
    return {
        "as_of": "2026-12-02",
        "prev_date": "2026-12-01",
        "classification": "industry",
        "frame": frame,
        "warnings": [],
        "markets": ["上市", "上櫃"],
        "degraded": False,
        "scope_note": "成交比重變化（市場熱度代理，非三大法人買賣超金額）",
        "compare_label": "比較 2026-12-02 與前一交易日 2026-12-01 的盤後收盤行情",
        "return_note": "官方產業當日漲跌幅優先採用證交所上市類指數漲跌百分比",
    }


class FastApiRouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ALERT_DRY_RUN"] = "true"
        os.environ.pop("DISCORD_WEBHOOK_URL", None)
        cls.client = TestClient(app)

    def test_health_is_http_only(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["websockets"])
        self.assertEqual(payload["transport"], "http")
        self.assertTrue(payload["dry_run"])

    def test_favicon_does_not_404(self):
        response = self.client.get("/favicon.ico")
        self.assertIn(response.status_code, (200, 204))

    def test_html_pages_render_without_streamlit_socket(self):
        for path in ("/", "/radar", "/alerts"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            text = response.text
            self.assertIn("台股潮汐雷達", text)
            self.assertIn("Noto+Sans+TC", text)
            self.assertNotIn("_stcore", text)
            self.assertNotIn("new WebSocket", text)
            self.assertNotIn("/_stcore/stream", text)

    def test_home_json_uses_backend_bundle(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            response = self.client.get("/api/home")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["as_of"], "2026-12-02")
        self.assertEqual(payload["top_in"]["sector"], "晶圓代工")
        self.assertGreater(payload["official"]["foreign_net"], 0)
        self.assertTrue(payload["sectors"])

    def test_radar_and_quadrant_json(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            radar = self.client.get("/api/radar?classification=theme")
        self.assertEqual(radar.status_code, 200)
        self.assertEqual(radar.json()["classification"], "theme")
        self.assertEqual(len(radar.json()["sectors"]), 2)

        with patch("app.collect_quadrant_snapshot", return_value=_quadrant()):
            quad = self.client.get("/api/quadrant?classification=industry")
        self.assertEqual(quad.status_code, 200)
        self.assertEqual(quad.json()["rows"][0]["quadrant"], "價量齊揚")

    def test_invalid_classification_rejected(self):
        response = self.client.get("/api/radar?classification=hack")
        self.assertEqual(response.status_code, 400)

    def test_alerts_page_never_enables_send(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            response = self.client.get("/api/alerts")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["send_enabled"])
        self.assertIn("絕不外發", payload["status"])
        self.assertNotIn("DISCORD_WEBHOOK", str(payload))

    def test_timeout_returns_graceful_fallback(self):
        with patch("app._run_budgeted", new=AsyncMock(return_value=None)):
            home = self.client.get("/api/home")
            radar = self.client.get("/api/radar")
            alerts = self.client.get("/api/alerts")
        self.assertEqual(home.status_code, 200)
        self.assertFalse(home.json()["ok"])
        self.assertTrue(home.json()["degraded"])
        self.assertEqual(radar.json()["sectors"], [])
        self.assertFalse(alerts.json()["send_enabled"])
        self.assertTrue(alerts.json()["dry_run"])


class CachePathFallbackTest(unittest.TestCase):
    def test_cache_dir_is_writable(self):
        path = cache_dir()
        probe = path / "fastapi_cache_probe.txt"
        probe.write_text("ok", encoding="utf-8")
        self.assertEqual(probe.read_text(encoding="utf-8"), "ok")
        probe.unlink()

    def test_pickle_roundtrip(self):
        name = "fastapi_route_test.pkl"
        written = write_pickle(name, {"ok": True})
        self.assertIsNotNone(written)
        self.assertEqual(read_pickle(name), {"ok": True})
        cache_file(name).unlink(missing_ok=True)
