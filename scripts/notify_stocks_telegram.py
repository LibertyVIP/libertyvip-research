"""Publish refreshed stock watchlists to one explicitly configured Telegram topic.

Dry-run is the default. A pending delivery is committed before the request so
an uncertain network outcome is never retried blindly on the next workflow run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".github" / "telegram-stocks-state.json"
PAGE_URL = "https://libertyvip.github.io/libertyvip-research/stocks/"


def snapshot(root: Path = ROOT) -> tuple[list[dict], str, str]:
    rows = json.loads((root / "stocks/latest.json").read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Watchlist empty or malformed; Telegram publication cancelled")
    tickers = [row["ticker"] for row in rows]
    if any(not isinstance(t, str) or not re.fullmatch(r"[A-Z0-9.^-]{1,20}", t) for t in tickers):
        raise ValueError("Invalid ticker; Telegram publication cancelled")
    if len(set(tickers)) != len(tickers):
        raise ValueError("Duplicate tickers; Telegram publication cancelled")
    page = (root / "stocks/index.html").read_text(encoding="utf-8")
    match = re.search(r"Généré le (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC)", page)
    if not match:
        raise ValueError("Missing publication timestamp")
    # Deliberately ignore the HTML timestamp: a rerun with identical market
    # data must not produce a duplicate notification.
    canonical = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return rows, match.group(1), digest


def message(rows: list[dict], generated: str, previous: list[str] | None) -> str:
    tickers = [row["ticker"] for row in rows]
    lines = ["📊 WATCHLIST STOCKS — SOLDATS DU NASDAKISTAN", "",
             f"Actualisée le {generated}", f"{len(tickers)} actions sélectionnées", ""]
    if previous is None:
        lines.append("Premier envoi automatique : liste de référence.")
    else:
        added = sorted(set(tickers) - set(previous))
        removed = sorted(set(previous) - set(tickers))
        lines += ["Ajouts : " + (", ".join(added) or "aucun"),
                  "Retraits : " + (", ".join(removed) or "aucun")]
    lines += ["", "Titres : " + ", ".join(tickers), "", "Liste complète et graphiques :", PAGE_URL,
              "", "Grille fondamentale Finviz LibertyVIP. À analyser selon votre plan; ce n’est pas un signal d’achat."]
    text = "\n".join(lines)
    if len(text.encode("utf-16-le")) // 2 > 4096:
        # Keep differences and the complete list available through the link.
        lines = [line for line in lines if not line.startswith("Titres : ")]
        text = "\n".join(lines)
    if len(text.encode("utf-16-le")) // 2 > 4096:
        raise ValueError("Telegram message too long; publication cancelled")
    return text


def configuration() -> tuple[str, int, int]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    topic = os.environ.get("TELEGRAM_STOCKS_TOPIC_ID", "")
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Missing or invalid TELEGRAM_BOT_TOKEN")
    if not re.fullmatch(r"-100\d+", chat) or not re.fullmatch(r"[1-9]\d*", topic):
        raise ValueError("A supergroup and a specific stocks topic are required")
    return token, int(chat), int(topic)


def send(token: str, chat: int, topic: int, text: str) -> None:
    payload = {"chat_id": chat, "message_thread_id": topic, "text": text,
               "link_preview_options": {"is_disabled": True}}
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as exc:
        # Never print exception URLs: they contain the bot token.
        raise RuntimeError(f"Telegram HTTP {exc.code}; inspect pending delivery before retrying") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise RuntimeError("Telegram delivery outcome uncertain; automatic resend blocked") from None
    if result.get("ok") is not True:
        raise RuntimeError("Telegram did not confirm delivery; automatic resend blocked")
    received = result.get("result", {})
    if received.get("chat", {}).get("id") != chat or received.get("message_thread_id") != topic:
        raise RuntimeError("Telegram response destination mismatch; manual verification required")


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def commit_state(label: str) -> None:
    relative = str(STATE.relative_to(ROOT)).replace("\\", "/")
    subprocess.run(["git", "add", "--", relative], cwd=ROOT, check=True)
    subprocess.run(["git", "commit", "-m", label], cwd=ROOT, check=True)
    # Crypto updates can advance the same branch while this job runs.
    for attempt in range(3):
        pushed = subprocess.run(["git", "push", "origin", "HEAD"], cwd=ROOT, capture_output=True)
        if pushed.returncode == 0:
            return
        if attempt < 2:
            subprocess.run(["git", "pull", "--rebase", "origin", os.environ["GITHUB_REF_NAME"]],
                           cwd=ROOT, check=True)
            time.sleep(1)
    raise RuntimeError("Unable to persist Telegram delivery state; no blind retry")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="Requires explicit enable flag and secrets")
    args = parser.parse_args()
    rows, generated, digest = snapshot()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get("status") == "pending":
        raise RuntimeError("Previous delivery is pending; verify Telegram before retrying")
    if state.get("fingerprint") == digest and state.get("status") == "sent":
        print("Same published data: no Telegram duplicate")
        return
    text = message(rows, generated, state.get("tickers"))
    if not args.send:
        print(text)
        return
    if os.environ.get("TELEGRAM_STOCKS_ENABLED") != "true":
        raise ValueError("Telegram sending disabled")
    if os.environ.get("GITHUB_REF_NAME") != "main":
        raise ValueError("Sending allowed only from main")
    token, chat, topic = configuration()
    state = {"status": "pending", "fingerprint": digest, "generated": generated,
             "tickers": [row["ticker"] for row in rows]}
    save_state(state)
    commit_state("Reserve Telegram stock watchlist delivery")
    send(token, chat, topic, text)
    state["status"] = "sent"
    save_state(state)
    commit_state("Confirm Telegram stock watchlist delivery")
    print("Telegram watchlist delivery confirmed in configured stocks topic")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
