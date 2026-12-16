# Stock watchlist notifications

Sending is disabled until the repository Actions variable
`TELEGRAM_STOCKS_ENABLED` is exactly `true`. Only `main` can send.

Required Actions secrets:

- `TELEGRAM_BOT_TOKEN`: existing bot token, never committed.
- `TELEGRAM_CHAT_ID`: intended supergroup ID.
- `TELEGRAM_STOCKS_TOPIC_ID`: stocks topic ID, mandatory; no fallback to General.

The independent News topic can later use `TELEGRAM_NEWS_TOPIC_ID`.
This change does not enable economic news or change crypto jobs.

Review a message without credentials or network access:

```sh
python scripts/notify_stocks_telegram.py
python -m unittest discover -s scripts -p 'test_*.py'
```

The message contains the source publication date in UTC, count, tickers,
additions/removals since the last successful notification and the public link.
The first notification establishes a baseline; identical data is not resent.
The linked Pages site may still be deploying briefly after the data commit.

The workflow commits a `pending` delivery reservation before contacting
Telegram and `sent` after a confirmed response. It stores no bot token, group
ID or topic ID in that state. The stock workflow concurrency group serializes
deliveries. Pushes are rebased/retried against concurrent crypto commits.

If a delivery remains `pending`, investigate the workflow and destination:
Telegram may have accepted the message even if its response was lost. Do not
rerun blindly. After checking the topic, an operator can mark the reservation
`sent` if delivered, or reset it to the last confirmed state if not delivered.
There is no automatic resend after an uncertain outcome; this favors avoiding
duplicate group messages over unattended retries.

GitHub schedules are best effort and can be delayed. The integration sends
after a successful refresh, not at an independently guaranteed wall-clock time.
Use a continuously running scheduler for time-sensitive economic reminders.
