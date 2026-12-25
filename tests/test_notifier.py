import io
import logging
import os
import unittest
from unittest.mock import Mock, patch

import requests

from notifier import (
    CONTENT_LIMIT,
    DISCLAIMER,
    MASK,
    NotifyError,
    format_alert_content,
    mask_secrets,
    send_alert,
)

FAKE_ID = "1234567890"
FAKE_TOKEN = "fake-secret-token"
FAKE_WEBHOOK = f"https://discord.com/api/webhooks/{FAKE_ID}/{FAKE_TOKEN}"
FAKE_THREAD = "9988776655"


def _response(status, payload=None, headers=None, text=""):
    response = Mock()
    response.status_code = status
    response.headers = headers or {}
    response.text = text
    if payload is None:
        response.json.side_effect = ValueError("no json")
    else:
        response.json.return_value = payload
    return response


class NotifierTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for key in (
            "DISCORD_WEBHOOK_URL",
            "DISCORD_THREAD_ID",
            "ALERT_CHANNEL",
            "ALERT_DRY_RUN",
        ):
            os.environ.pop(key, None)
        self.log_stream = io.StringIO()
        self.handler = logging.StreamHandler(self.log_stream)
        self.logger = logging.getLogger("notifier")
        self.logger.addHandler(self.handler)
        self.logger.setLevel(logging.INFO)

    def tearDown(self):
        self.logger.removeHandler(self.handler)
        self.env.stop()

    def _assert_no_webhook_leak(self, *blobs):
        joined = "\n".join("" if item is None else str(item) for item in blobs)
        joined += "\n" + self.log_stream.getvalue()
        self.assertNotIn(FAKE_WEBHOOK, joined)
        self.assertNotIn(FAKE_ID, joined)
        self.assertNotIn(FAKE_TOKEN, joined)
        self.assertNotIn(f"/api/webhooks/{FAKE_ID}/{FAKE_TOKEN}", joined)
        self.assertNotIn(f"{FAKE_WEBHOOK}?thread_id={FAKE_THREAD}", joined)

    def test_dry_run_default_makes_no_http_call(self):
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤中預覽", quote_timestamp="2026-12-23 10:15 台北時間", data_source="測試來源")
        poster.assert_not_called()
        self.assertTrue(result["dry_run"])
        self.assertTrue(result["skipped"])
        self.assertIn("非投資建議", result["preview"])
        self.assertIn(MASK, mask_secrets(FAKE_WEBHOOK))
        self._assert_no_webhook_leak(result, result.get("preview"), result.get("status"))

    def test_dry_run_explicit_true_makes_no_http_call(self):
        os.environ["ALERT_DRY_RUN"] = "true"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post") as poster:
            send_alert("盤中預覽")
        poster.assert_not_called()

    def test_missing_webhook_skips_without_exception(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ.pop("DISCORD_WEBHOOK_URL", None)
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤中預覽")
        poster.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertIn("DISCORD_WEBHOOK_URL", result["status"])

    def test_empty_webhook_skips_without_exception(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = "   "
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤中預覽")
        poster.assert_not_called()
        self.assertTrue(result["skipped"])

    def test_channel_none_skips_without_exception(self):
        os.environ["ALERT_CHANNEL"] = "none"
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤中預覽")
        poster.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertIn("none", result["status"])
        self._assert_no_webhook_leak(result)

    def test_live_send_posts_once_on_success(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post", return_value=_response(204)) as poster:
            result = send_alert("盤中通知")
        poster.assert_called_once()
        args, kwargs = poster.call_args
        self.assertEqual(kwargs.get("timeout"), 10)
        self.assertEqual(args[0], FAKE_WEBHOOK)
        self.assertTrue(result["ok"])
        self._assert_no_webhook_leak(result)

    def test_thread_id_appended_and_masked_on_error(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        os.environ["DISCORD_THREAD_ID"] = FAKE_THREAD
        error = requests.RequestException(f"Failed to POST {FAKE_WEBHOOK}?thread_id={FAKE_THREAD}")
        with patch("notifier.requests.post", side_effect=error), patch("notifier.time.sleep"):
            with self.assertRaises(NotifyError) as raised:
                send_alert("盤中通知")
        self._assert_no_webhook_leak(str(raised.exception), raised.exception)
        self.assertNotIn(FAKE_THREAD, str(raised.exception))

    def test_http_error_body_does_not_leak_webhook(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        body = f"invalid webhook {FAKE_WEBHOOK} id={FAKE_ID} token={FAKE_TOKEN}"
        with patch("notifier.requests.post", return_value=_response(400, text=body)):
            result = send_alert("盤中通知")
        self.assertFalse(result["ok"])
        self._assert_no_webhook_leak(result, self.log_stream.getvalue())

    def test_429_honors_retry_after_and_stops_at_cap(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        limited = _response(
            429,
            payload={"retry_after": 1.25, "global": False},
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "1.25"},
        )
        with patch("notifier.requests.post", return_value=limited) as poster, patch("notifier.time.sleep") as sleeper:
            result = send_alert("盤中通知")
        self.assertEqual(poster.call_count, 4)
        self.assertEqual(result["http_status"], 429)
        self.assertFalse(result["ok"])
        self.assertGreaterEqual(sleeper.call_count, 1)
        self.assertEqual(sleeper.call_args_list[0].args[0], 1.25)
        self._assert_no_webhook_leak(result)

    def test_5xx_exponential_backoff_and_retry_cap(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post", return_value=_response(503)) as poster, patch("notifier.time.sleep") as sleeper:
            result = send_alert("盤中通知")
        self.assertEqual(poster.call_count, 4)
        self.assertEqual(result["http_status"], 503)
        waits = [call.args[0] for call in sleeper.call_args_list]
        self.assertEqual(waits, [1, 2, 4])
        self._assert_no_webhook_leak(result)

    def test_404_does_not_retry(self):
        os.environ["ALERT_DRY_RUN"] = "false"
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post", return_value=_response(404, text=FAKE_WEBHOOK)) as poster, patch("notifier.time.sleep") as sleeper:
            result = send_alert("盤中通知")
        poster.assert_called_once()
        sleeper.assert_not_called()
        self.assertEqual(result["http_status"], 404)
        self.assertFalse(result["ok"])
        self._assert_no_webhook_leak(result)

    def test_content_limit_preserves_metadata_and_disclaimer(self):
        body = "甲" * 2500
        text = format_alert_content(
            body,
            quote_timestamp="2026-12-23 10:15 台北時間",
            data_source="TWSE MIS 公開揭示",
        )
        self.assertLessEqual(len(text), CONTENT_LIMIT)
        self.assertIn("報價時間：2026-12-23 10:15 台北時間", text)
        self.assertIn("資料來源：TWSE MIS 公開揭示", text)
        self.assertTrue(text.endswith(DISCLAIMER) or "非投資建議" in text[-20:])
        self.assertIn("非投資建議", text)

    def test_multipart_extension_does_not_upload(self):
        os.environ["DISCORD_WEBHOOK_URL"] = FAKE_WEBHOOK
        with patch("notifier.requests.post") as poster:
            result = send_alert("盤後摘要", files=["sector_radar.png"])
        poster.assert_not_called()
        self.assertEqual(result["pending_files"], ["sector_radar.png"])


if __name__ == "__main__":
    unittest.main()
