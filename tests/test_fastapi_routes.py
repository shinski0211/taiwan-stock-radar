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
        for path in ("/", "/radar", "/alerts", "/brokers"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            text = response.text
            self.assertIn("台股潮汐雷達", text)
            self.assertIn("Noto+Sans+TC", text)
            self.assertNotIn("_stcore", text)
            self.assertNotIn("new WebSocket", text)
            self.assertNotIn("/_stcore/stream", text)
        brokers = self.client.get("/brokers")
        self.assertIn("券商分點", brokers.text)
        self.assertIn("bsr.twse.com.tw", brokers.text)
        self.assertIn("IndexedDB", brokers.text)

    def test_bundled_snapshot_endpoints_are_real_and_instant(self):
        with patch("app.collect_tide_bundle") as tide, patch("app.collect_quadrant_snapshot") as quad:
            home = self.client.get("/api/home")
            radar_theme = self.client.get("/api/radar?classification=theme")
            radar_industry = self.client.get("/api/radar?classification=industry")
            quad_industry = self.client.get("/api/quadrant?classification=industry")
            quad_theme = self.client.get("/api/quadrant?classification=theme")
            alerts = self.client.get("/api/alerts")
        tide.assert_not_called()
        quad.assert_not_called()

        home_payload = home.json()
        self.assertEqual(home.status_code, 200)
        self.assertTrue(home_payload["ok"])
        self.assertTrue(home_payload["as_of"])
        self.assertEqual(home_payload["source"], "bundled_snapshot")
        self.assertIn(home_payload["as_of"], home_payload["snapshot_label"])
        self.assertGreater(len(home_payload["sectors"]), 0)
        self.assertTrue(home_payload["official"])

        self.assertEqual(radar_theme.status_code, 200)
        self.assertGreater(len(radar_theme.json()["sectors"]), 0)
        self.assertGreater(len(radar_theme.json()["stocks"]), 0)
        self.assertEqual(radar_theme.json()["source"], "bundled_snapshot")
        self.assertEqual(radar_industry.json()["classification"], "industry")
        self.assertGreater(len(radar_industry.json()["sectors"]), 0)

        self.assertEqual(quad_industry.status_code, 200)
        self.assertGreater(len(quad_industry.json()["rows"]), 0)
        self.assertTrue(quad_industry.json()["as_of"])
        self.assertGreater(len(quad_theme.json()["rows"]), 0)

        alerts_payload = alerts.json()
        self.assertEqual(alerts.status_code, 200)
        self.assertTrue(alerts_payload["dry_run"])
        self.assertFalse(alerts_payload["send_enabled"])
        self.assertTrue(alerts_payload["as_of"])
        self.assertTrue(alerts_payload["digest_markdown"])

    def test_home_json_uses_backend_bundle_on_refresh(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            response = self.client.get("/api/home?refresh=1")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["as_of"], "2026-12-02")
        self.assertEqual(payload["source"], "live")
        self.assertEqual(payload["top_in"]["sector"], "晶圓代工")
        self.assertGreater(payload["official"]["foreign_net"], 0)
        self.assertTrue(payload["sectors"])

    def test_radar_and_quadrant_json(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            radar = self.client.get("/api/radar?classification=theme&refresh=1")
        self.assertEqual(radar.status_code, 200)
        self.assertEqual(radar.json()["classification"], "theme")
        self.assertEqual(len(radar.json()["sectors"]), 2)

        with patch("app.collect_quadrant_snapshot", return_value=_quadrant()):
            quad = self.client.get("/api/quadrant?classification=industry&refresh=1")
        self.assertEqual(quad.status_code, 200)
        self.assertEqual(quad.json()["rows"][0]["quadrant"], "價量齊揚")

    def test_invalid_classification_rejected(self):
        response = self.client.get("/api/radar?classification=hack")
        self.assertEqual(response.status_code, 400)

    def test_alerts_page_never_enables_send(self):
        with patch("app.collect_tide_bundle", return_value=_bundle()):
            response = self.client.get("/api/alerts?refresh=1")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["send_enabled"])
        self.assertIn("絕不外發", payload["status"])
        self.assertNotIn("DISCORD_WEBHOOK", str(payload))

    def test_default_timeout_path_still_serves_snapshot(self):
        with patch("app._run_budgeted", new=AsyncMock(return_value=None)):
            home = self.client.get("/api/home")
            radar = self.client.get("/api/radar")
            alerts = self.client.get("/api/alerts")
        self.assertEqual(home.status_code, 200)
        self.assertTrue(home.json()["ok"])
        self.assertGreater(len(home.json()["sectors"]), 0)
        self.assertGreater(len(radar.json()["sectors"]), 0)
        self.assertFalse(alerts.json()["send_enabled"])
        self.assertTrue(alerts.json()["dry_run"])

    def test_refresh_falls_back_to_bundled_snapshot(self):
        with patch("app._run_budgeted", new=AsyncMock(return_value=None)):
            home = self.client.get("/api/home?refresh=1")
            radar = self.client.get("/api/radar?refresh=1")
            quad = self.client.get("/api/quadrant?refresh=1")
            alerts = self.client.get("/api/alerts?refresh=1")
        for response in (home, radar, quad, alerts):
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["source"], "bundled_snapshot")
            self.assertTrue(payload["refresh_failed"])
            self.assertTrue(payload["as_of"])
        self.assertGreater(len(home.json()["sectors"]), 0)
        self.assertGreater(len(radar.json()["sectors"]), 0)
        self.assertGreater(len(quad.json()["rows"]), 0)
        self.assertFalse(alerts.json()["send_enabled"])
        self.assertTrue(alerts.json()["dry_run"])


class BrokerPageApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_meta_says_no_automatic_source(self):
        response = self.client.get("/api/brokers/meta")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["automatic_source"])
        self.assertIn("驗證碼", payload["source_note"])

    def test_import_official_like_csv_and_analyze(self):
        raw = (
            "資料日期,2026-12-29\n"
            "證券代號,證券商代號,證券商名稱,成交價格,買進股數,賣出股數\n"
            "2330,9202,測試凱基,100,2000,0\n"
            "2330,9202,測試凱基,101,1000,500\n"
            "2330,9801,測試元大,99.5,0,1500\n"
        ).encode("utf-8")
        imported = self.client.post(
            "/api/brokers/import",
            files=[("files", ("2330.csv", raw, "text/csv"))],
            data={"fallback_date": "2026-12-29"},
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        payload = imported.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["inventory"]["stocks"], ["2330"])
        self.assertEqual(payload["inventory"]["branch_count"], 2)
        self.assertTrue(payload["ranking"]["buy"])
        self.assertGreater(payload["ranking"]["buy"][0]["net_qty"], 0)
        analyzed = self.client.post(
            "/api/brokers/analyze",
            json={"rows": payload["rows"], "stock": "2330", "date": "2026-12-29"},
        )
        self.assertEqual(analyzed.status_code, 200)
        self.assertTrue(analyzed.json()["estimate"])
        exported = self.client.post("/api/brokers/export", json={"rows": payload["rows"]})
        self.assertEqual(exported.status_code, 200)
        self.assertIn("buy_qty", exported.text)

    def test_import_rejects_html(self):
        response = self.client.post(
            "/api/brokers/import",
            files=[("files", ("2330.csv", b"<html>captcha</html>", "text/csv"))],
            data={"fallback_date": "2026-12-29"},
        )
        self.assertEqual(response.status_code, 400)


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
