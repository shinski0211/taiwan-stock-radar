import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from intraday_watch import (
    QuoteFetchBlocked,
    cooldown_allows,
    fetch_public_quotes,
    load_intraday_config,
    load_state,
    mark_alert,
    prune_state,
    quote_gate,
    run_watch,
    save_state,
    state_key,
)
from notifier import send_alert

TAIPEI = ZoneInfo("Asia/Taipei")
ROOT = Path(__file__).resolve().parents[1]


ENABLED_TOML = """
[intraday]
enabled = true
cooldown_minutes = 60
max_quote_age_seconds = 900
market_open = "09:00"
market_close = "13:30"
watchlist = [{ code = "TEST" }]
rules = [{ name = "infra_probe", code = "TEST" }]
"""


class IntradayWatchTest(unittest.TestCase):
    def test_committed_schema_defaults(self):
        config = load_intraday_config(ROOT / "config" / "alert_rules.toml")
        self.assertFalse(config["enabled"])
        self.assertEqual(config["cooldown_minutes"], 60)
        self.assertEqual(config["max_quote_age_seconds"], 900)
        self.assertEqual(config["market_open"], "09:00")
        self.assertEqual(config["market_close"], "13:30")
        self.assertEqual(config["watchlist"], [])
        self.assertEqual(config["rules"], [])

    def test_disabled_exits_early(self):
        report = run_watch(moment=datetime(2026, 12, 23, 10, 0, tzinfo=TAIPEI))
        self.assertTrue(report["skipped"])
        self.assertIn("enabled = false", report["status"])

    def test_after_1330_exits_early(self):
        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.toml"
            rules.write_text(ENABLED_TOML, encoding="utf-8")
            report = run_watch(
                moment=datetime(2026, 12, 23, 13, 31, tzinfo=TAIPEI),
                rules_path=rules,
            )
        self.assertTrue(report["skipped"])
        self.assertIn("13:30", report["status"])

    def test_weekend_exits_early(self):
        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.toml"
            rules.write_text(ENABLED_TOML, encoding="utf-8")
            report = run_watch(
                moment=datetime(2026, 12, 26, 10, 0, tzinfo=TAIPEI),
                rules_path=rules,
            )
        self.assertTrue(report["skipped"])
        self.assertIn("週末", report["status"])

    def test_missing_unparseable_expired_or_outside_session_quotes_are_skipped(self):
        config = {
            "max_quote_age_seconds": 900,
            "market_open": "09:00",
            "market_close": "13:30",
        }
        now = datetime(2026, 12, 23, 10, 30, tzinfo=TAIPEI)
        missing_ok, missing_status = quote_gate({"code": "TEST"}, now, config)
        bad_ok, bad_status = quote_gate({"code": "TEST", "quote_timestamp": "not-a-time"}, now, config)
        stale_ok, stale_status = quote_gate(
            {"code": "TEST", "quote_timestamp": "2026-12-23 10:00:00"},
            now,
            config,
        )
        outside_ok, outside_status = quote_gate(
            {"code": "TEST", "quote_timestamp": "2026-12-23 08:50:00"},
            now,
            config,
        )
        fresh_ok, fresh_status = quote_gate(
            {"code": "TEST", "quote_timestamp": "2026-12-23 10:20:00"},
            now,
            config,
        )
        self.assertFalse(missing_ok)
        self.assertIn("缺失", missing_status)
        self.assertFalse(bad_ok)
        self.assertIn("無法解析", bad_status)
        self.assertFalse(stale_ok)
        self.assertIn("延遲", stale_status)
        self.assertFalse(outside_ok)
        self.assertIn("盤中時段", outside_status)
        self.assertTrue(fresh_ok)
        self.assertIn("有效", fresh_status)

    def test_stale_quote_skips_push_in_watch_run(self):
        sent = []

        def fake_send(*args, **kwargs):
            sent.append((args, kwargs))
            return {"ok": True, "dry_run": True, "skipped": True}

        def fake_fetch(_watchlist):
            return [{
                "code": "TEST",
                "name": "測試",
                "quote_timestamp": "2026-12-23 10:00:00",
                "source": "fixture",
            }]

        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.toml"
            rules.write_text(ENABLED_TOML, encoding="utf-8")
            state = Path(folder) / "state.json"
            report = run_watch(
                moment=datetime(2026, 12, 23, 10, 30, tzinfo=TAIPEI),
                rules_path=rules,
                state_file=state,
                fetch_quotes=fake_fetch,
                send=fake_send,
            )
        self.assertEqual(sent, [])
        self.assertTrue(report["delayed"])
        self.assertIn("延遲", report["delayed"][0]["status"])
        self.assertIn("延遲", report["status"])

    def test_quote_fetch_block_stops_cleanly(self):
        blocked = Mock()
        blocked.status_code = 429
        blocked.text = "Too Many Requests"
        with self.assertRaises(QuoteFetchBlocked):
            fetch_public_quotes([{"code": "TEST"}], getter=lambda *args, **kwargs: blocked)

        captcha = Mock()
        captcha.status_code = 200
        captcha.text = "請輸入驗證碼 captcha robot check"
        captcha.json.side_effect = ValueError("not json")
        with self.assertRaises(QuoteFetchBlocked):
            fetch_public_quotes([{"code": "TEST"}], getter=lambda *args, **kwargs: captcha)

        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.toml"
            rules.write_text(ENABLED_TOML, encoding="utf-8")

            def boom(_watchlist):
                raise QuoteFetchBlocked("公開報價來源拒絕或要求驗證（HTTP 429），停止抓取")

            report = run_watch(
                moment=datetime(2026, 12, 23, 10, 0, tzinfo=TAIPEI),
                rules_path=rules,
                fetch_quotes=boom,
            )
        self.assertTrue(report["blocked"])
        self.assertTrue(report["skipped"])
        self.assertIn("429", report["status"])

    def test_dedupe_cooldown_and_cross_day_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "intraday_state.json"
            day1 = datetime(2026, 12, 23, 10, 0, tzinfo=TAIPEI)
            key = state_key("2026-12-23", "TEST", "infra_probe")
            state = {"alerts": {}}
            self.assertTrue(cooldown_allows(state, key, day1, 60))
            mark_alert(state, key, day1)
            save_state(path, state)

            loaded = load_state(path)
            self.assertIn(key, loaded["alerts"])
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("pickle", raw)
            json.loads(raw)

            inside = datetime(2026, 12, 23, 10, 30, tzinfo=TAIPEI)
            self.assertFalse(cooldown_allows(loaded, key, inside, 60))
            after = datetime(2026, 12, 23, 11, 1, tzinfo=TAIPEI)
            self.assertTrue(cooldown_allows(loaded, key, after, 60))

            next_day = prune_state(loaded, "2026-12-24")
            self.assertEqual(next_day["alerts"], {})
            next_key = state_key("2026-12-24", "TEST", "infra_probe")
            self.assertTrue(cooldown_allows(next_day, next_key, datetime(2026, 12, 24, 10, 0, tzinfo=TAIPEI), 60))

    def test_watch_run_respects_cooldown(self):
        calls = []

        def fake_send(*args, **kwargs):
            calls.append(1)
            return {"ok": True, "dry_run": True, "skipped": True}

        def fake_fetch(_watchlist):
            return [{
                "code": "TEST",
                "name": "測試",
                "quote_timestamp": "2026-12-23 10:20:00",
                "source": "fixture",
            }]

        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.toml"
            rules.write_text(ENABLED_TOML, encoding="utf-8")
            state = Path(folder) / "state.json"
            first = run_watch(
                moment=datetime(2026, 12, 23, 10, 25, tzinfo=TAIPEI),
                rules_path=rules,
                state_file=state,
                fetch_quotes=fake_fetch,
                send=fake_send,
            )
            second = run_watch(
                moment=datetime(2026, 12, 23, 10, 40, tzinfo=TAIPEI),
                rules_path=rules,
                state_file=state,
                fetch_quotes=lambda _w: [{
                    "code": "TEST",
                    "name": "測試",
                    "quote_timestamp": "2026-12-23 10:35:00",
                    "source": "fixture",
                }],
                send=fake_send,
            )
            third = run_watch(
                moment=datetime(2026, 12, 23, 11, 30, tzinfo=TAIPEI),
                rules_path=rules,
                state_file=state,
                fetch_quotes=lambda _w: [{
                    "code": "TEST",
                    "name": "測試",
                    "quote_timestamp": "2026-12-23 11:25:00",
                    "source": "fixture",
                }],
                send=fake_send,
            )
        self.assertEqual(len(first["sent"]), 1)
        self.assertEqual(second["suppressed"], [state_key("2026-12-23", "TEST", "infra_probe")])
        self.assertEqual(len(third["sent"]), 1)
        self.assertEqual(len(calls), 2)

    def test_no_telegram_artifacts(self):
        banned = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM", "4096")
        roots = [
            ROOT / "notifier.py",
            ROOT / "intraday_watch.py",
            ROOT / "notify_digest.py",
            ROOT / "alerts.py",
            ROOT / "requirements.txt",
            ROOT / "README.md",
            ROOT / "config" / "alert_rules.toml",
        ]
        for path in roots:
            text = path.read_text(encoding="utf-8").lower()
            for token in banned:
                self.assertNotIn(token.lower(), text, msg=f"{path} contains {token}")

    def test_send_alert_still_dry_run_during_watch(self):
        os.environ.pop("ALERT_DRY_RUN", None)
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤中骨架")
        poster.assert_not_called()
        self.assertTrue(result["dry_run"])


if __name__ == "__main__":
    unittest.main()
