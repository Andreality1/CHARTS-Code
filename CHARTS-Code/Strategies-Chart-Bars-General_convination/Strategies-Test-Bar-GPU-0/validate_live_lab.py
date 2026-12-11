"""Validate Live Lab against the MT5 terminal it must read: C:\\AppsMyInstall\\terminal64.exe.

Start Live Lab first (the .bat file), then run this with the port Live Lab printed:

    python validate_live_lab.py 8786

Each check prints PASS or FAIL. The script exits with 0 only when every check passes.

  1. app.py reads the expected terminal, and the running app is signed in to that terminal's account.
  2. The running app offers the gold symbols that this terminal's login has.
  3. The week the app loaded starts on this week's Monday 00:00 UTC, and from that Monday until its newest tick it
     matches MT5's ticks exactly: same times, same bids, same order.
  4. The live ticks the app streams for 60 seconds are all in MT5 with the same bid, none are missing, and they arrive
     within 2 seconds.

The drawn chart is not checked here. Look at it by eye: the price line should sit on the November week,
and the price label on the right should match MT5's bid for the same moment.
"""

import json
import re
import statistics
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import MetaTrader5 as mt5
import numpy as np

EXPECTED_TERMINAL = r"C:\AppsMyInstall\terminal64.exe"
def week_monday():
    """Monday 00:00 UTC of the current week, worked out here separately from app.py."""
    now = datetime.now(timezone.utc)
    monday = now.date() - timedelta(days=now.weekday())
    return datetime(monday.year, monday.month, monday.day, tzinfo=timezone.utc)
STREAM_SECONDS = 60
GOLD = re.compile(r"^XAUUSD(247)?[a-zA-Z]*$")  # the same pattern app.py uses

HERE = Path(__file__).resolve().parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8785
BASE = f"http://127.0.0.1:{PORT}"
HOST = f"live-lab.localhost:{PORT}"  # the app only answers this Host header
failures = 0


def report(name, ok, detail):
    global failures
    if not ok:
        failures += 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"      {detail}")


def fetch(path, timeout=180):
    return urllib.request.urlopen(urllib.request.Request(BASE + path, headers={"Host": HOST}), timeout=timeout)


def get_json(path):
    with fetch(path, timeout=30) as response:
        return json.loads(response.read())


def check_terminal():
    text = (HERE / "app.py").read_text(encoding="utf-8")
    found = re.search(r'^MT5_TERMINAL = r?"([^"]+)"', text, re.M)
    configured = found.group(1) if found else None
    report("app.py reads the expected terminal", configured == EXPECTED_TERMINAL, f"MT5_TERMINAL = {configured}")

    if not mt5.initialize(EXPECTED_TERMINAL):
        report("MT5 attaches to the expected terminal", False, str(mt5.last_error()))
        return None
    account = mt5.account_info()
    app_account = get_json("/api/account")
    same = app_account.get("login") == account.login and app_account.get("server") == account.server
    report("the running app is signed in to that terminal's account", same,
           f"app server: {app_account.get('server')}, terminal server: {account.server}")
    return account


def check_symbols():
    reply = get_json("/api/symbols")
    mt_gold = sorted(s.name for s in (mt5.symbols_get() or []) if GOLD.match(s.name))
    report("the running app offers this login's gold symbols", sorted(reply["symbols"]) == mt_gold,
           f"app: {reply['symbols']}, MT5: {mt_gold}")
    return reply


def check_week(reply):
    symbol = reply["symbol"]
    with fetch(f"/api/week?symbol={symbol}") as response:
        body = response.read()
    count = int(np.frombuffer(body, dtype="<u8", count=1)[0])
    if count == 0:
        report("the app holds this week's ticks", False, "the week is empty")
        return
    times = np.frombuffer(body, dtype="<f8", count=count, offset=8)
    bids = np.frombuffer(body, dtype="<f8", count=count, offset=8 + 8 * count)

    monday = week_monday()
    week_ms = reply["week_start_ms"]
    report("the week starts on this week's Monday 00:00 UTC",
           week_ms == monday.timestamp() * 1000 and times[0] >= week_ms,
           f"app starts at {datetime.fromtimestamp(week_ms / 1000, timezone.utc):%a %Y-%m-%d %H:%M} UTC, "
           f"expected {monday:%a %Y-%m-%d %H:%M} UTC")

    newest = times[-1]
    rows = mt5.copy_ticks_range(
        symbol,
        datetime.fromtimestamp(week_ms / 1000, timezone.utc),
        datetime.fromtimestamp(newest / 1000, timezone.utc) + timedelta(seconds=1),
        mt5.COPY_TICKS_ALL,
    )
    if rows is None:
        report("the app's ticks match MT5 exactly", False, f"MT5 gave no ticks: {mt5.last_error()}")
        return
    rows = rows[(rows["bid"] > 0) & (rows["ask"] > 0) & (rows["time_msc"] >= week_ms) & (rows["time_msc"] <= newest)]
    mt_times = rows["time_msc"].astype(float)
    mt_bids = np.array([round(float(b), 5) for b in rows["bid"]])
    exact = len(mt_times) == count and np.array_equal(times, mt_times) and np.array_equal(bids, mt_bids)
    report("the app's ticks match MT5 exactly, from Monday until its newest tick (times, bids and order)", exact,
           f"app: {count} ticks, MT5: {len(mt_times)} for the same time range")


def check_live(symbol):
    received = []  # (time the page-side stream delivered it, MT5 time in ms, bid)
    with fetch("/stream", timeout=STREAM_SECONDS + 30) as stream:
        deadline = time.time() + STREAM_SECONDS
        while time.time() < deadline:
            line = stream.readline()
            if not line:
                break
            if not line.startswith(b"data: "):
                continue
            message = json.loads(line[6:])
            if message.get("type") == "ticks":
                arrived = time.time() * 1000
                received += [(arrived, int(msc), float(bid)) for msc, bid in message["ticks"]]

    if not received:
        report("live ticks arrive", False,
               f"no ticks in {STREAM_SECONDS} s. The market may be closed, or the feed has stalled.")
        return

    low = min(msc for _, msc, _ in received)
    high = max(msc for _, msc, _ in received)
    rows = mt5.copy_ticks_range(
        symbol,
        datetime.fromtimestamp(low / 1000, timezone.utc) - timedelta(seconds=1),
        datetime.fromtimestamp(high / 1000, timezone.utc) + timedelta(seconds=1),
        mt5.COPY_TICKS_ALL,
    )
    expected = Counter()
    for row in rows if rows is not None else ():
        if row["bid"] > 0 and row["ask"] > 0 and low <= row["time_msc"] <= high:
            expected[(int(row["time_msc"]), round(float(row["bid"]), 5))] += 1
    got = Counter((msc, round(bid, 5)) for _, msc, bid in received)
    not_in_mt5 = sum((got - expected).values())
    missing = sum((expected - got).values())
    delays = [arrived - msc for arrived, msc, _ in received]
    median = statistics.median(delays) / 1000

    report("every live tick the app streams is in MT5 with the same bid", not_in_mt5 == 0,
           f"{len(received)} ticks streamed, {not_in_mt5} not in MT5")
    report("no live tick is missing", missing == 0,
           f"{missing} MT5 ticks in the same time range were not streamed")
    report("live ticks arrive within 2 seconds", median < 2,
           f"median {median:.1f} s, max {max(delays) / 1000:.1f} s")


def main():
    try:
        account = check_terminal()
        if account is None:
            return 1
        reply = check_symbols()
        check_week(reply)
        check_live(reply["symbol"])
    except Exception as error:  # the app did not answer as expected
        report("the running app answers", False, f"{type(error).__name__}: {error}")
    finally:
        mt5.shutdown()
    print()
    print("PASS: every check passed" if failures == 0 else f"FAIL: {failures} check(s) failed")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
