from datetime import date, datetime
import unittest
from zoneinfo import ZoneInfo
import institutional_calendar as calendar


class InstitutionalTests(unittest.TestCase):
    def test_december_2026_events(self):
        entries = {event["id"]: event for event in calendar.entries(2026)}
        self.assertIn("opex:2026-12-18", entries)
        self.assertIn("vix:2026-12-16", entries)
        self.assertIn("jheqx:2026-12-31", entries)
        self.assertIn("attendu", entries["jheqx:2026-12-31"]["title"])
        self.assertIn("non confirmée", entries["jheqx:2026-12-31"]["status"])

    def test_juneteenth_adjusts_2027(self):
        entries = {event["id"]: event for event in calendar.entries(2027)}
        self.assertIn("opex:2027-06-17", entries)
        self.assertIn("vix:2027-05-18", entries)
        self.assertIn("CME", entries["opex:2027-06-17"]["status"])

    def test_december_2027_ambiguous_vix_is_not_published(self):
        self.assertFalse(any(event["id"].startswith("vix:2027-12") for event in calendar.entries(2027)))

    def test_no_guessed_dates_outside_verified_years(self):
        self.assertEqual(calendar.entries(2028), [])

    def test_eve_and_day_reminders(self):
        tz = ZoneInfo("America/Toronto")
        for stamp in ("2026-12-17T18:00:00-05:00", "2026-12-18T06:00:00-05:00"):
            planned = calendar.plan_institutional(datetime.fromisoformat(stamp), tz)
            self.assertEqual(len(planned), 1)
            self.assertIn("Triple Witching", planned[0][1])
        self.assertEqual(calendar.plan_institutional(datetime.fromisoformat("2026-12-18T08:00:00-05:00"), tz), [])


if __name__ == "__main__":
    unittest.main()
