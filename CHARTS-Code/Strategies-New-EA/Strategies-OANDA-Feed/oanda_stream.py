"""OANDA v3 pricing stream client for XAU_USD (standard library only).

Credentials come from environment variables, never from the code:
  OANDA_TOKEN       API token for the practice account
  OANDA_ACCOUNT_ID  practice account id
  OANDA_ENV         "practice" (default) or "live"
The stream is one long-lived HTTP connection; prices are pushed to us.
Endpoint paths were written from OANDA's v3 docs layout and must be checked
against the live stream during stage 2 of validation.
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

HOSTS = {
    "practice": "https://stream-fxpractice.oanda.com",
    "live": "https://stream-fxtrade.oanda.com",
}
INSTRUMENT = "XAU_USD"
HEARTBEAT_TIMEOUT = 15  # seconds of silence before we reconnect


def parse_time(text):
    """RFC3339 with up to nanosecond fraction -> unix seconds (float)."""
    if "." in text:
        head, frac = text.rstrip("Z").split(".", 1)
        frac = (frac + "000000")[:6]  # datetime keeps microseconds only
        text = f"{head}.{frac}+00:00"
    else:
        text = text.rstrip("Z") + "+00:00"
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def price_from_line(line):
    """One stream line -> (unix_seconds, mid, bid, ask) or None for non-price lines."""
    msg = json.loads(line)
    if msg.get("type") != "PRICE":
        return None  # HEARTBEAT and anything else is ignored
    bid = float(msg["bids"][0]["price"])
    ask = float(msg["asks"][0]["price"])
    return parse_time(msg["time"]), (bid + ask) / 2.0, bid, ask


def stream_url(account_id, env):
    return f"{HOSTS[env]}/v3/accounts/{account_id}/pricing/stream?instruments={INSTRUMENT}"


def run(on_price, log=print):
    """Connect, read prices, call on_price(ts, mid, bid, ask). Reconnects forever."""
    token = os.environ["OANDA_TOKEN"]
    account_id = os.environ["OANDA_ACCOUNT_ID"]
    env = os.environ.get("OANDA_ENV", "practice")
    url = stream_url(account_id, env)
    delay = 1
    while True:
        try:
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=HEARTBEAT_TIMEOUT) as resp:
                log(f"stream connected ({env})")
                delay = 1
                for raw in resp:
                    line = raw.decode("utf-8").strip()
                    if not line:
                        continue
                    parsed = price_from_line(line)
                    if parsed:
                        on_price(*parsed)
        except Exception as exc:  # network drop, timeout, bad token, etc.
            log(f"stream error: {exc!r}; retrying in {delay}s")
            time.sleep(delay)
            delay = min(delay * 2, 60)
