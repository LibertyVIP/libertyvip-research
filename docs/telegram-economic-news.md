# USD economic calendar in Telegram News

Independent of stocks, crypto and trading robots. This module only sends
messages to `TELEGRAM_NEWS_TOPIC_ID`; there is no fallback to General/Stocks.

Default behavior (America/Toronto, including summer/winter time):

- At 06:00, all USD events in the available Forex Factory export, regardless
  of impact, with forecasts and previous figures exactly as supplied.
- Approximately 15 minutes before High-impact events, one reminder per
  scheduled release time (simultaneous releases are grouped).
- A reminder delayed by more than three minutes is skipped, never sent after
  the release. The morning digest has a 15-minute catch-up window.
- No claimed actual results: the official weekly JSON has no actual field.
- Midnight/holiday rows are labelled conservatively; no timed midnight alerts.
- Institutional calendar notices: the previous day at 18:00 and event day at
  06:00, in the same News topic. OPEX/quarterly expiries, VIX monthly expiries
  and expected JHEQX quarterly resets. These are calendar notices, not observed
  dealer flows or directional trading signals.

Institutional dates use NYSE holidays, OCC options calendars, Cboe listed
expiries/rules and JPMorgan reset documentation. Coverage is explicitly 2026
and 2027. Dates computed from rules are labelled indicative, not confirmed.
June 2027 has a product-specific OCC/CME divergence and is flagged. December
2027 VIX has conflicting calendars: no definitive expiry alert is emitted;
a calendar-review notice appears on December 1. Unknown future years are
suspended with a one-time notice, while USD economic news continues.

The systemd timer checks every 30 seconds, but the export is requested at
most once per hour, including after errors. A cache up to six hours old may
be used with its check time shown. An expired cache, invalid export, ambiguous
timezone, or export for the wrong week stops publication. Outages and source
schedule revisions can still cause missed reminders. There is no timing SLA.

The free weekly export does not reliably identify every all-day/tentative
release. Exact event titles are retained to avoid mistranslation. Source times
remain indicative; verify critical releases with Forex Factory/the issuer.

SQLite stores delivery reservations before network requests. Timeouts retain
`pending` to avoid blind duplicate retries; inspect the topic and database
before manually resetting an uncertain reservation. Future events continue.

## Server installation

Use an isolated `/opt/libertyvip-news` directory, service account
`libertyvip-news`, `/var/lib/libertyvip-news` state, and root-owned mode 0600
`/etc/libertyvip-news.env`. The environment file contains only the existing
bot token, intended supergroup and News topic, plus `TELEGRAM_NEWS_ENABLED=true`.
Never commit, print, or upload that file without encryption.

Copy `scripts/economic_news.py`, `scripts/institutional_calendar.py` and
`scripts/notify_stocks_telegram.py` into
the isolated directory. Python 3.10+ and system timezone data are sufficient;
the service has no third-party Python dependency.

Install the supplied systemd service/timer and run:

```sh
systemctl daemon-reload
systemctl enable --now libertyvip-news.timer
systemctl status libertyvip-news.timer
journalctl -u libertyvip-news.service --since today
```

Optional one-time `economic_news.py --send --announce` activation message
requires the same environment and persistent state directory as the service.
`--preview-today` never sends; do not combine it with `--send`.

The service never trades, changes existing bot services, or sends to Stocks.
