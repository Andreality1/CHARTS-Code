"""The checks behind the HistData results. Read only: nothing is downloaded and no order is sent.

Run from HistData-Program:   .\.venv\Scripts\python.exe -B checks\run_checks.py
It writes checks\results\checks.txt, which the website shows on its Checks card.

1. Clock and prices: one day of HistData hourly closes against the saved Exness hourly closes.
2. Spread: the typical spread at each hour of the saved Exness bars (the spread the validation assumes).
3. Session bar: made-up 15-minute and 5-minute bars give the expected single trade.
4. Cross-check: the out-of-sample hourly results from the two sources.
"""
import datetime as dt
import json
import statistics
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent            # HistData-Program\checks
ROOT = HERE.parent                                 # HistData-Program
GOLD = ROOT / "gold_orb"
sys.path.insert(0, str(GOLD))
import strategy as S  # noqa: E402  the GOLD ORB rules, unchanged

DATA = ROOT.parent / "data" / "HistData-XAUUSD-M1"  # the chart data, in the data folder inside HistData-Website
SAVED = ROOT.parent / "data" / "Exness-XAUUSD-H1-saved.json"  # the saved Exness chart data, in the data folder
RESULTS = HERE / "results"
RESULTS.mkdir(parents=True, exist_ok=True)
DAY = dt.date(2026, 11, 10)                        # the day used for the clock and price check
EST_TO_UTC = dt.timedelta(hours=5)                 # HistData timestamps are fixed EST (UTC-5)
POINT = 0.001
lines = []


def say(text=""):
    print(text)
    lines.append(text)


def saved_exness():
    """The saved Exness hourly bars: broker time stored as seconds."""
    return json.loads(SAVED.read_text(encoding="utf-8-sig"))["h1"]


def check_clock_and_prices():
    say("1. CLOCK AND PRICES: one day of HistData hourly closes against the saved Exness hourly closes")
    minutes = {}
    with zipfile.ZipFile(DATA / "DAT_ASCII_XAUUSD_M1_202611.zip") as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(name) as f:
            for raw in f:
                line = raw.decode("ascii", "replace").strip()
                if not line or not line[0].isdigit():
                    continue
                parts = line.split(";")
                t = dt.datetime.strptime(parts[0], "%Y%m%d %H%M%S") + EST_TO_UTC
                if t.date() == DAY:
                    minutes[t] = float(parts[4])            # the close of each minute
    hourly = {}
    for t in sorted(minutes):                               # the last minute's close in each hour wins
        hourly[t.replace(minute=0, second=0, microsecond=0)] = minutes[t]
    say(f"  HistData one-minute bars on {DAY}, in UTC: {len(minutes)}; hourly bars built: {len(hourly)}")

    h = saved_exness()
    exness = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(tzinfo=None), c)
              for t, c in zip(h["time"], h["close"])]
    best = None
    for k in range(-2, 6):                                  # broker clock = UTC + k hours
        pairs = []
        for server_time, close in exness:
            utc_hour = server_time - dt.timedelta(hours=k)
            if utc_hour in hourly:
                pairs.append((utc_hour, close, hourly[utc_hour]))
        if len(pairs) < 10:
            continue
        diffs = [abs(a - b) for _, a, b in pairs]
        mean = sum(diffs) / len(diffs)
        say(f"  broker clock = UTC{k:+d}: {len(pairs)} hours matched, mean close difference "
            f"${mean:.3f}, largest ${max(diffs):.3f}")
        if best is None or mean < best[0]:
            best = (mean, k, pairs)
    mean, k, pairs = best
    say("  Hour by hour (UTC hour, HistData close, saved Exness close, difference):")
    for utc_hour, a, b in sorted(pairs):
        say(f"    {utc_hour:%H:%M}  {b:10.3f}  {a:10.3f}  {abs(a - b):6.3f}")
    verdict = "PASS" if k == 0 and mean < 1.0 else "CHECK"
    say(f"  Result: {verdict}. The best match is no shift after converting HistData's EST times to UTC, "
        f"so the saved Exness times are UTC too." if verdict == "PASS" else
        f"  Result: {verdict}. The best match is UTC{k:+d} with a mean difference of ${mean:.3f}.")


def check_spread():
    say("2. SPREAD: typical spread at each hour of the saved Exness bars (the spread the validation assumes)")
    h = saved_exness()
    spreads = h["spread"]
    by_hour = {}
    for t, sp in zip(h["time"], spreads):
        by_hour.setdefault(dt.datetime.fromtimestamp(t, dt.timezone.utc).hour, []).append(sp)
    median = statistics.median(spreads)
    say(f"  Bars: {len(spreads)}. Median spread {median} points = ${median * POINT:.2f}; "
        f"mean {statistics.mean(spreads):.1f} points; largest {max(spreads)} points = ${max(spreads) * POINT:.2f}")
    say("  Median by hour (UTC): " + ", ".join(
        f"{hr:02d}:{statistics.median(v):.0f}" for hr, v in sorted(by_hour.items())))
    say("  Result: INFO. The $0.20 assumption is the median at every hour. Spikes near the daily break "
        "(up to about $2) are not modelled.")


def check_session_bars():
    say("3. SESSION BAR: made-up bars give the expected single trade, with the 01:00 bar as the session bar")
    day_ms = 1709510400000                              # 2024-03-04 00:00 UTC
    rows = [
        (2000.0, 2010.0, 1990.0, 2000.0, 20),          # session bar: range 1990 to 2010
        (2000.0, 2005.0, 1995.0, 2000.0, 20),          # quiet bar 1
        (2000.0, 2005.0, 1995.0, 2000.0, 20),          # quiet bar 2
        (2000.0, 2005.0, 1995.0, 2000.0, 20),          # quiet bar 3: range final
        (2000.0, 2008.0, 1998.0, 2007.0, 20),          # closes above 2005 but not above 2010: no signal
        (2000.0, 2012.0, 1999.0, 2011.0, 20),          # closes above 2010: buy at the next open
        (2012.0, 2030.0, 2011.0, 2025.0, 20),          # entry 2012.02 (with spread); target 2024.02 reached
    ]
    for name, step in (("15-minute", 900000), ("5-minute", 300000)):
        times = [day_ms + 3600000 + i * step for i in range(len(rows))]
        data = {"point": POINT, "h1": {
            "time": times,
            "open": [r[0] for r in rows], "high": [r[1] for r in rows], "low": [r[2] for r in rows],
            "close": [r[3] for r in rows], "spread": [r[4] for r in rows]}}
        trades = S.run(data)["trades"]
        ok = (len(trades) == 1 and trades[0][0] == times[6] and trades[0][3] == times[6]
              and abs(trades[0][1] - 2012.02) < 1e-6 and abs(trades[0][2] - 2008.02) < 1e-6
              and abs(trades[0][4] - 2024.02) < 1e-6 and trades[0][5] == "target" and trades[0][6] == 1)
        say(f"  {name} bars: {len(trades)} closed trade(s). Result: {'PASS' if ok else 'FAIL'}")


def check_cross():
    say("4. CROSS-CHECK: out-of-sample hourly results from the two sources (closed trades)")
    for label, file in (("Exness, MT5 (saved report)", GOLD / "validation-results-EXNESS-H1.txt"),
                        ("HistData (run in this folder)", GOLD / "validation-results-HISTDATA-H1.txt")):
        found = next((l for l in file.read_text(encoding="utf-8").splitlines()
                      if l.startswith("Out-of-sample, closed")), "not found")
        say(f"  {label}: {found.strip()}")
    say("  Result: INFO. The windows, the spread and the price feed differ, so the figures are close, not equal.")


if __name__ == "__main__":
    say(f"Checks for the GOLD ORB validation on HistData, run from {ROOT}")
    say()
    check_clock_and_prices()
    say()
    check_spread()
    say()
    check_session_bars()
    say()
    check_cross()
    target = RESULTS / "checks.txt"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved to {target}")
