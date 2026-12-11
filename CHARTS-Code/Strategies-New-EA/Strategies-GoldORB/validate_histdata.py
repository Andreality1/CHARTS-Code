"""Runs the GOLD ORB validation on HistData's one-minute XAU/USD bars (bid prices, read from the zips in the
HistData-XAUUSD-M1 folder inside Strategies-New-EA). It builds 1-hour, 15-minute and 5-minute bars in UTC, then runs the same checks as validate.py.
HistData has no ask prices, so every bar gets a spread of 200 points ($0.20), the typical spread in the saved
Exness data. Writes validation-results-HISTDATA-H1.txt, -M15.txt and -M5.txt next to this file.
No orders are sent, and nothing is downloaded.
Run: python -B validate_histdata.py
"""
import datetime as dt
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import validate  # noqa: E402  the checks of validate.py, reused unchanged

DATA_FOLDER = HERE.parent / "HistData-XAUUSD-M1"  # the folder inside Strategies-New-EA that holds the zips
POINT = 0.001
SPREAD_POINTS = 200                  # 200 points = $0.20, the median spread in the saved Exness bars
EST_TO_UTC_SECONDS = 5 * 3600        # HistData timestamps are fixed EST, which is UTC-5
FROM_UTC = int(dt.datetime(2021, 11, 15, tzinfo=dt.timezone.utc).timestamp())  # the same window as validate.py


def read_minutes():
    """All one-minute bars as (UTC seconds, open, high, low, close), sorted by time, from 15 Nov 2021."""
    rows = []
    for path in sorted(DATA_FOLDER.glob("DAT_ASCII_XAUUSD_M1_*.zip")):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(name) as f:
                for raw in f:
                    line = raw.decode("ascii", "replace").strip()
                    if not line or not line[0].isdigit():
                        continue
                    parts = line.split(";")
                    naive = dt.datetime.strptime(parts[0], "%Y%m%d %H%M%S")
                    t = int(naive.replace(tzinfo=dt.timezone.utc).timestamp()) + EST_TO_UTC_SECONDS
                    rows.append((t, float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])))
    rows.sort(key=lambda r: r[0])     # the files have a few rows out of order, so sort first
    unique = []
    for r in rows:
        if unique and unique[-1][0] == r[0]:
            continue
        unique.append(r)
    return [r for r in unique if r[0] >= FROM_UTC]


def bars_from(minutes, seconds):
    """Groups the minutes into bars of the given length: first open, highest high, lowest low, last close."""
    bars = []
    current = None
    for t, o, h, l, c in minutes:
        start = t - t % seconds
        if current is None or current[0] != start:
            if current is not None:
                bars.append(current)
            current = [start, o, h, l, c]
        else:
            current[2] = max(current[2], h)
            current[3] = min(current[3], l)
            current[4] = c
    if current is not None:
        bars.append(current)
    return bars[:-1]                  # the newest bar may be incomplete, as in validate.py


def payload(bars):
    """The same shape as the MT5 data in validate.py: times in milliseconds, prices, spread in points."""
    return {"point": POINT, "h1": {
        "time": [b[0] * 1000 for b in bars],
        "open": [b[1] for b in bars],
        "high": [b[2] for b in bars],
        "low": [b[3] for b in bars],
        "close": [b[4] for b in bars],
        "spread": [SPREAD_POINTS] * len(bars)}}


def run_entry(bars_word, inside_word, suffix):
    return {"key": suffix, "bars": bars_word, "inside": inside_word, "finer": "tick",
            "file": f"validation-results-HISTDATA-{suffix}.txt", "symbol": "XAUUSD (HistData)", "clock": "UTC",
            "spread_text": "Spread: 200 points ($0.20) on every bar, a typical Exness spread. HistData has "
                           "bid prices only, so the spread is an assumption."}


RUNS = {
    "H1-HISTDATA": run_entry("hourly", "hour", "H1"),
    "M15-HISTDATA": run_entry("15-minute", "15-minute bar", "M15"),
    "M5-HISTDATA": run_entry("5-minute", "5-minute bar", "M5"),
}
validate.RUNS.update(RUNS)

if __name__ == "__main__":
    minutes = read_minutes()
    print(f"One-minute bars: {len(minutes)}, from {dt.datetime.fromtimestamp(minutes[0][0], dt.timezone.utc)} "
          f"to {dt.datetime.fromtimestamp(minutes[-1][0], dt.timezone.utc)} UTC")
    PAYLOADS = {"H1": payload(bars_from(minutes, 3600)),
                "M15": payload(bars_from(minutes, 900)),
                "M5": payload(bars_from(minutes, 300))}
    for key, data in PAYLOADS.items():
        print(f"{key} bars: {len(data['h1']['time'])}")
    validate.HERE = HERE
    validate.fetch = lambda run: PAYLOADS[run["key"]]
    for name in RUNS:
        validate.main(name)
