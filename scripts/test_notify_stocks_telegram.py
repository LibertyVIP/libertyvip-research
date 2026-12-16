import json
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import URLError

import notify_stocks_telegram as notify


class NotificationTests(unittest.TestCase):
    def test_first_message(self):
        text = notify.message([{"ticker": "A"}, {"ticker": "MSFT"}], "2026-12-15 11:27:58 UTC", None)
        self.assertIn("2 actions", text)
        self.assertIn("Premier envoi", text)
        self.assertIn(notify.PAGE_URL, text)

    def test_differences(self):
        text = notify.message([{"ticker": "A"}, {"ticker": "MSFT"}], "date", ["A", "OLD"])
        self.assertIn("Ajouts : MSFT", text)
        self.assertIn("Retraits : OLD", text)

    def test_configuration_requires_topic(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "123:" + "x"*30,
                                    "TELEGRAM_CHAT_ID": "-100123", "TELEGRAM_STOCKS_TOPIC_ID": ""}, clear=True):
            with self.assertRaises(ValueError):
                notify.configuration()

    def test_identity_ignores_html_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "stocks").mkdir()
            (root / "stocks/latest.json").write_text('[{"ticker":"A","price":"10"}]', encoding="utf-8")
            page = root / "stocks/index.html"
            page.write_text("Généré le 2026-12-15 10:00:00 UTC", encoding="utf-8")
            first = notify.snapshot(root)[2]
            page.write_text("Généré le 2026-12-15 11:00:00 UTC", encoding="utf-8")
            self.assertEqual(first, notify.snapshot(root)[2])
            (root / "stocks/latest.json").write_text('[{"ticker":"A","price":"11"}]', encoding="utf-8")
            self.assertNotEqual(first, notify.snapshot(root)[2])

    @patch.object(notify, "urlopen")
    def test_send_targets_exact_topic(self, opening):
        response = MagicMock()
        response.read.return_value = b'{"ok":true,"result":{"chat":{"id":-100123},"message_thread_id":9}}'
        opening.return_value.__enter__.return_value = response
        notify.send("123:" + "x"*30, -100123, 9, "test")
        payload = json.loads(opening.call_args.args[0].data)
        self.assertEqual(payload["message_thread_id"], 9)
        self.assertEqual(payload["chat_id"], -100123)

    @patch.object(notify, "urlopen", side_effect=URLError("secret URL"))
    def test_uncertain_delivery_is_not_retried(self, opening):
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            notify.send("123:" + "x"*30, -100123, 9, "test")
        self.assertEqual(opening.call_count, 1)

    @patch.object(notify, "snapshot", return_value=([{"ticker": "A"}], "date", "new"))
    @patch.object(notify, "send")
    def test_dry_run_does_not_send_or_write(self, sending, _snapshot):
        with tempfile.TemporaryDirectory() as directory, patch.object(notify, "STATE", Path(directory)/"state.json"), patch("sys.argv", ["notify"]):
            notify.main()
            self.assertFalse(notify.STATE.exists())
            sending.assert_not_called()

    def test_pending_blocks_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)/"state.json"
            state.write_text('{"status":"pending"}')
            with patch.object(notify, "STATE", state), patch.object(notify, "snapshot", return_value=([], "date", "fingerprint")), patch("sys.argv", ["notify", "--send"]):
                with self.assertRaisesRegex(RuntimeError, "pending"):
                    notify.main()

    def test_identical_snapshot_does_not_send(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)/"state.json"
            state.write_text('{"status":"sent","fingerprint":"same"}')
            with patch.object(notify, "STATE", state), patch.object(notify, "snapshot", return_value=([], "date", "same")), patch.object(notify, "send") as sending, patch("sys.argv", ["notify", "--send"]):
                notify.main()
                sending.assert_not_called()

    def test_reservation_precedes_send_and_stays_pending_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)/"state.json"
            persisted = []
            def persist(_label):
                persisted.append(json.loads(state.read_text())["status"])
            with patch.object(notify, "STATE", state), patch.object(notify, "snapshot", return_value=([{"ticker":"A"}], "date", "new")), patch.object(notify, "configuration", return_value=("not-a-real-token", -100123, 9)), patch.object(notify, "commit_state", side_effect=persist), patch.object(notify, "send", side_effect=RuntimeError("uncertain")), patch.dict(os.environ, {"TELEGRAM_STOCKS_ENABLED":"true", "GITHUB_REF_NAME":"main"}), patch("sys.argv", ["notify", "--send"]):
                with self.assertRaisesRegex(RuntimeError, "uncertain"):
                    notify.main()
            self.assertEqual(persisted, ["pending"])
            self.assertEqual(json.loads(state.read_text())["status"], "pending")


if __name__ == "__main__":
    unittest.main()
