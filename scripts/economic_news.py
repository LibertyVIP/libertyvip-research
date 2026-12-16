"""USD calendar and pre-event reminders. Default mode only previews messages.

Run --send every 30 seconds on a continuously available host. Calendar exports
are fetched at most once per hour; the timer does not poll Forex Factory every
30 seconds. SQLite reserves each message before contacting Telegram.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from notify_stocks_telegram import send as telegram_send
from institutional_calendar import plan_institutional

UTC = timezone.utc
TORONTO = ZoneInfo("America/Toronto")
FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CALENDAR = "https://www.forexfactory.com/calendar"
IMPACTS = {"High": "🔴 Fort", "Medium": "🟠 Moyen", "Low": "🟡 Faible", "Holiday": "⚪ Non économique"}
LOG = logging.getLogger("economic-news")


@dataclass(frozen=True)
class Event:
    title: str
    at: datetime
    impact: str
    forecast: str
    previous: str

    @property
    def key(self):
        return hashlib.sha256((self.title + "|" + self.at.astimezone(UTC).isoformat()).encode()).hexdigest()[:24]


def parse_events(payload: object) -> list[Event]:
    if not isinstance(payload, list) or not payload:
        raise ValueError("Calendar export empty or invalid")
    events = {}
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("Invalid calendar row")
        if row.get("country") != "USD":
            continue
        title = row.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            raise ValueError("Invalid USD event name")
        impact = row.get("impact")
        if impact not in IMPACTS:
            raise ValueError("Unknown USD impact classification")
        at = datetime.fromisoformat(str(row.get("date", "")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("Calendar event lacks timezone; reminders cancelled")
        values = []
        for name in ("forecast", "previous"):
            value = row.get(name, "")
            if not isinstance(value, str) or len(value) > 100:
                raise ValueError("Invalid calendar value")
            values.append(value.strip() or "non fourni")
        event = Event(" ".join(title.split()), at.astimezone(UTC), impact, *values)
        events[event.key] = event
    return sorted(events.values(), key=lambda event: (event.at, event.title))


def fetch_feed():
    request = Request(FEED, headers={"User-Agent": "LibertyVIP-EconomicCalendar/1.0", "Accept": "application/json"})
    with urlopen(request, timeout=25) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Calendar export too large")
    payload = json.loads(raw)
    parse_events(payload)
    return payload


def week_start(day: date):
    return day - timedelta(days=(day.weekday() + 1) % 7)


def covers_today(payload: list, now: datetime) -> bool:
    """Do not say 'no news' when the provider still serves last week's file."""
    expected = week_start(now.astimezone(TORONTO).date())
    days = []
    for row in payload:
        at = datetime.fromisoformat(str(row.get("date", "")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("Source row lacks timezone")
        days.append(week_start(at.astimezone(TORONTO).date()))
    return bool(days) and all(day == expected for day in days)


@contextmanager
def database(path: Path):
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("CREATE TABLE IF NOT EXISTS deliveries (key TEXT PRIMARY KEY, status TEXT NOT NULL, created TEXT NOT NULL)")
    try:
        yield connection
    finally:
        connection.close()


def get_meta(db, key):
    row = db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
    return None if row is None else json.loads(row[0])


def put_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, json.dumps(value)))
    db.commit()


def cached_calendar(db, now, fetch=fetch_feed):
    epoch = now.timestamp()
    last_attempt = get_meta(db, "attempt")
    if last_attempt is None or epoch - last_attempt >= 3600:
        put_meta(db, "attempt", epoch)
        try:
            payload = fetch()
            parse_events(payload)
            put_meta(db, "calendar", {"checked": epoch, "payload": payload})
        except Exception:
            # Exception text may contain URLs. Log a safe static message only.
            LOG.warning("Calendar refresh failed; retry limited to once per hour")
    cache = get_meta(db, "calendar")
    if cache is None or epoch - cache["checked"] > 6 * 3600 or epoch < cache["checked"]:
        raise RuntimeError("No sufficiently fresh calendar; nothing sent")
    if not covers_today(cache["payload"], now):
        raise RuntimeError("Calendar does not cover current week; nothing sent")
    return parse_events(cache["payload"]), datetime.fromtimestamp(cache["checked"], UTC)


def event_lines(event: Event):
    local = event.at.astimezone(TORONTO)
    # The weekly export cannot reliably distinguish tentative/all-day events.
    # Treat midnight rows conservatively and never send a timed reminder.
    timing = "horaire à confirmer" if local.hour == 0 and local.minute == 0 else local.strftime("%H h %M")
    if event.impact == "Holiday":
        timing = "journée / non économique"
    return [f"{IMPACTS[event.impact]} | {timing} | {event.title}",
            f"Prévision : {event.forecast} | Précédent : {event.previous}"]


def chunks(header, blocks, footer):
    def length(text):
        return len(text.encode("utf-16-le")) // 2
    output, current = [], header
    for block in blocks:
        if length(current + "\n\n" + block + footer) > 3800:
            output.append(current + footer)
            current = header + " (suite)"
        current += "\n\n" + block
    output.append(current + footer)
    if any(length(text) > 4096 for text in output):
        raise ValueError("Telegram calendar message exceeds limit")
    return output


def plan(events, now, checked):
    local = now.astimezone(TORONTO)
    today = local.date()
    output = []
    footer = ("\n\nHeures du Québec (America/Toronto). Horaires indicatifs et révisables."
              "\nSource : Forex Factory\n" + CALENDAR +
              "\nExport vérifié à " + checked.astimezone(TORONTO).strftime("%d/%m %H h %M") +
              ". Résultats réels non fournis par ce flux.")
    # Short catch-up window: a reboot at noon must not send an obsolete 6 am digest.
    if local.hour == 6 and local.minute < 15:
        selected = [event for event in events if event.at.astimezone(TORONTO).date() == today]
        blocks = ["\n".join(event_lines(event)) for event in selected] or ["Aucune annonce USD répertoriée aujourd’hui dans l’export disponible."]
        texts = chunks("📰 CALENDRIER ÉCONOMIQUE USD — " + today.strftime("%d/%m/%Y"), blocks, footer)
        output += [(f"daily:{today}:{part}", text) for part, text in enumerate(texts)]
    grouped = {}
    for event in events:
        at_local = event.at.astimezone(TORONTO)
        if event.impact != "High" or (at_local.hour == 0 and at_local.minute == 0):
            continue
        remaining = (event.at - now).total_seconds()
        if 12 * 60 < remaining <= 15 * 60:
            grouped.setdefault(event.at, []).append(event)
    for at, batch in grouped.items():
        minutes = math.ceil((at - now).total_seconds() / 60)
        header = f"🔔 RAPPEL USD — dans environ {minutes} minutes"
        texts = chunks(header, ["\n".join(event_lines(event)) for event in batch], footer)
        # Group by release time to avoid a burst of separate simultaneous alerts.
        output += [(f"reminder:{at.isoformat()}:{part}", text) for part, text in enumerate(texts)]
    return output


def news_configuration():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    topic = os.environ.get("TELEGRAM_NEWS_TOPIC_ID", "")
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Missing news bot token")
    if not re.fullmatch(r"-100\d+", chat) or not re.fullmatch(r"[1-9]\d*", topic):
        raise ValueError("A supergroup and explicit News topic are required")
    return token, int(chat), int(topic)


def deliver(db, key, text, now, sender):
    # Reserve durably before sending. Unknown outcomes stay pending: never repeat
    # automatically after timeouts, restarts or simultaneous timer invocations.
    db.execute("INSERT OR IGNORE INTO deliveries VALUES (?, 'pending', ?)", (key, now.isoformat()))
    reserved = db.execute("SELECT changes()").fetchone()[0]
    db.commit()
    if not reserved:
        return False
    try:
        sender(text)
    except Exception:
        LOG.error("Telegram delivery uncertain; reservation retained; manual check required")
        return False
    db.execute("UPDATE deliveries SET status='sent' WHERE key=?", (key,))
    db.commit()
    LOG.info("Telegram news delivery confirmed: %s", key)
    return True


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--announce", action="store_true", help="One-time activation message in News")
    parser.add_argument("--preview-today", action="store_true", help="Show today's digest without sending")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    now = datetime.now(UTC)
    state_dir = Path(os.environ.get("NEWS_STATE_DIR", str(Path.home()/".local/state/libertyvip-news")))
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with database(state_dir / "news.sqlite3") as db:
        # Exchange-calendar reminders remain available if the economic feed
        # is temporarily down. Neither module disables the other.
        planned = plan_institutional(now, TORONTO)
        calendar_available = True
        try:
            events, checked = cached_calendar(db, now)
            planned += plan(events, now, checked)
        except (RuntimeError, ValueError):
            LOG.error("USD calendar unavailable; institutional calendar remains independent")
            calendar_available = False
        if args.preview_today:
            if not calendar_available:
                raise RuntimeError("Cannot preview an unavailable economic calendar")
            forced = now.astimezone(TORONTO).replace(hour=6, minute=0, second=0, microsecond=0).astimezone(UTC)
            planned = plan(events, forced, checked)
        if args.announce:
            planned = [("activation:v1", "✅ ANNONCES ÉCONOMIQUES USD ACTIVÉES\n\n"
                        "Le calendrier USD de Forex Factory sera publié ici chaque matin à 6 h (heure du Québec). "
                        "Rappels environ 15 minutes avant les annonces à fort impact, regroupés lorsqu’elles sont simultanées.\n\n"
                        "OPEX, période de Triple Witching, VIXpiration et renouvellement attendu JHEQX : rappels la veille à 18 h et le jour même à 6 h. "
                        "Les dates indicatives et les opérations non confirmées seront identifiées comme telles.\n\n"
                        "Prévisions et chiffres précédents inclus lorsqu’ils sont disponibles. "
                        "Les résultats réels ne sont pas fournis par l’export. Horaires indicatifs et révisables.\n\nSource : " + CALENDAR)]
        if not args.send:
            for _, text in planned:
                print(text + "\n")
            print(f"Preview only: {len(planned)} message(s); no Telegram request")
            return
        if os.environ.get("TELEGRAM_NEWS_ENABLED") != "true":
            raise ValueError("News sending disabled")
        if args.preview_today:
            raise ValueError("Preview mode cannot send")
        token, chat, topic = news_configuration()
        for key, text in planned:
            deliver(db, key, text, now, lambda message: telegram_send(token, chat, topic, message))
        put_meta(db, "last_tick", now.isoformat())
        if calendar_available:
            put_meta(db, "last_calendar_tick", now.isoformat())


if __name__ == "__main__":
    try:
        main()
    except Exception:
        LOG.error("News tick failed; inspect service configuration/source; credential values suppressed")
        sys.exit(1)
