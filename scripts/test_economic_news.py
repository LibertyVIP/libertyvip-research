from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import economic_news as news


def row(title="CPI m/m", at="2026-12-16T08:30:00-05:00", impact="High", country="USD"):
    return {"title": title, "date": at, "impact": impact, "country": country,
            "forecast": "0.3%", "previous": "0.2%"}


def moment(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


class EconomicNewsTests(unittest.TestCase):
    def setUp(self):
        self.events = news.parse_events([row()])
        self.now = moment("2026-12-16T08:15:00-05:00")

    def test_only_usd_and_source_strings(self):
        events = news.parse_events([row(), row(country="EUR")])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].forecast, "0.3%")

    def test_naive_date_is_rejected(self):
        with self.assertRaises(ValueError):
            news.parse_events([row(at="2026-12-16T08:30:00")])

    def test_unknown_impact_is_rejected(self):
        with self.assertRaises(ValueError):
            news.parse_events([row(impact="Unexpected")])

    def test_missing_values_are_not_zero(self):
        raw = row()
        raw["forecast"] = ""
        self.assertEqual(news.parse_events([raw])[0].forecast, "non fourni")

    def test_high_impact_fifteen_minute_reminder(self):
        planned = news.plan(self.events, self.now, self.now)
        self.assertEqual(len(planned), 1)
        self.assertIn("15 minutes", planned[0][1])
        self.assertIn("08 h 30", planned[0][1])

    def test_simultaneous_events_are_grouped(self):
        events = news.parse_events([row(), row(title="Core CPI m/m")])
        planned = news.plan(events, self.now, self.now)
        self.assertEqual(len(planned), 1)
        self.assertIn("Core CPI", planned[0][1])

    def test_no_late_or_past_reminders(self):
        for minutes in (4, 15, 16):
            self.assertEqual(news.plan(self.events, self.now+timedelta(minutes=minutes), self.now), [])

    def test_medium_and_low_are_in_digest_not_reminders(self):
        events = news.parse_events([row(impact="Medium"), row(title="Low", impact="Low")])
        self.assertEqual(news.plan(events, self.now, self.now), [])
        digest = news.plan(events, moment("2026-12-16T06:00:00-05:00"), self.now)
        self.assertIn("Moyen", digest[0][1])
        self.assertIn("Faible", digest[0][1])

    def test_dst_summer_and_winter(self):
        for day, offset in (("2026-07-15", "-04:00"), ("2026-12-16", "-05:00")):
            events = news.parse_events([row(at=day+"T08:30:00"+offset)])
            now = moment(day+"T08:15:00"+offset)
            self.assertIn("08 h 30", news.plan(events, now, now)[0][1])

    def test_no_midnight_reminders(self):
        events = news.parse_events([row(at="2026-12-17T00:00:00-05:00")])
        self.assertEqual(news.plan(events, moment("2026-12-16T23:45:00-05:00"), self.now), [])

    def test_morning_digest_does_not_catch_up_at_noon(self):
        self.assertEqual(news.plan(self.events, moment("2026-12-16T12:00:00-05:00"), self.now), [])

    def test_empty_export_is_not_no_news(self):
        for payload in ([], "<html>denied</html>", {}):
            with self.assertRaises(ValueError):
                news.parse_events(payload)

    def test_wrong_week_is_rejected(self):
        self.assertFalse(news.covers_today([row(at="2026-12-09T08:30:00-05:00")], self.now))
        self.assertTrue(news.covers_today([row()], self.now))

    def test_hourly_source_cache_and_six_hour_expiry(self):
        with tempfile.TemporaryDirectory() as directory, news.database(Path(directory)/"news.sqlite3") as db:
            fetch = Mock(return_value=[row()])
            news.cached_calendar(db, self.now, fetch)
            news.cached_calendar(db, self.now+timedelta(seconds=30), fetch)
            self.assertEqual(fetch.call_count, 1)
            fetch.side_effect = OSError("offline")
            with self.assertRaisesRegex(RuntimeError, "fresh"):
                news.cached_calendar(db, self.now+timedelta(hours=7), fetch)

    def test_send_once_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"news.sqlite3"
            sender = Mock()
            with news.database(path) as db:
                self.assertTrue(news.deliver(db, "one", "text", self.now, sender))
            with news.database(path) as db:
                self.assertFalse(news.deliver(db, "one", "text", self.now, sender))
            sender.assert_called_once_with("text")

    def test_timeout_is_reserved_and_not_retried(self):
        with tempfile.TemporaryDirectory() as directory, news.database(Path(directory)/"news.sqlite3") as db:
            sender = Mock(side_effect=TimeoutError())
            self.assertFalse(news.deliver(db, "one", "text", self.now, sender))
            self.assertFalse(news.deliver(db, "one", "text", self.now, sender))
            self.assertEqual(sender.call_count, 1)
            self.assertEqual(db.execute("SELECT status FROM deliveries").fetchone()[0], "pending")

    def test_topic_is_mandatory(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN":"123:"+"x"*30,
                                      "TELEGRAM_CHAT_ID":"-100123", "TELEGRAM_NEWS_TOPIC_ID":""}, clear=True):
            with self.assertRaises(ValueError):
                news.news_configuration()

    def test_chunks_stay_under_telegram_limit(self):
        texts = news.chunks("Header", ["Event " + "x"*250 for _ in range(40)], "\nSource")
        self.assertGreater(len(texts), 1)
        self.assertTrue(all(len(text.encode("utf-16-le"))//2 <= 4096 for text in texts))


if __name__ == "__main__":
    unittest.main()
