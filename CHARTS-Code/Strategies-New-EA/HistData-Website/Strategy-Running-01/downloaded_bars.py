"""The bars the test uses. Everything they come from is inside this folder:

data\HistData-XAUUSD-M1\   the 16 one-minute HistData zip files (copies; this code never changes them)
cache\bars.bin             the bars of four periods (5 and 15 minutes, 1 hour and 1 day), built from the zip files
cache\index.json           what the cache was built from: each zip file's name, size and CRC32 checksum, what was read
                           from each file, the bar counts and the first and last bar of each period
cache\XAUUSD-H1.csv        the hourly bars as text, written each time the cache is built

Nothing here reads another folder, any trading platform, a broker, tick data or a file saved by one.

How the bars are built:
- HistData times are fixed EST (UTC-5). Each time is moved to UTC by adding 5 hours.
- The one-minute bars are sorted by time. A minute repeated in the files is skipped, and minutes before
  15 Nov 2021 00:00 UTC are skipped.
- A bar is made from the one-minute bars in its period: the open of the first minute, the highest high,
  the lowest low and the close of the last minute.
- The prices are bid prices. HistData has no spread, so the test adds SPREAD_POINTS to each bar: an assumption.
- The newest hourly bar is left out by the test, because it can still be forming when the files end.

The cache is used while the zip files are unchanged (same names, sizes and checksums). Otherwise it is built again.

Commands, run from this folder:
  python -B downloaded_bars.py              use the cache if it is current, otherwise build it; then print a summary
  python -B downloaded_bars.py --rebuild    build the cache again from the zip files
  python -B downloaded_bars.py --export H1  write cache\XAUUSD-H1.csv (or M15, M5 or D1)
"""
import json
import os
import sys
import zipfile
import zlib
from array import array
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent              # this folder
DATA_DIR = HERE / "data" / "HistData-XAUUSD-M1"     # the zip files
CACHE_DIR = HERE / "cache"                          # the saved bars
BARS_FILE = CACHE_DIR / "bars.bin"
INDEX_FILE = CACHE_DIR / "index.json"

SYMBOL = "XAUUSD"
VERSION = 1                                                    # changes if the layout of bars.bin changes
TIMEFRAMES = {"M5": 300, "M15": 900, "H1": 3600, "D1": 86400}  # name -> length of a bar, in seconds
NAMES = ("time", "open", "high", "low", "close")
EST_TO_UTC_SECONDS = 5 * 3600                                  # HistData times are fixed EST (UTC-5)
FROM_UTC = int(datetime(2021, 11, 15, tzinfo=timezone.utc).timestamp())
POINT = 0.001                                                  # price per point: 0.001 dollars per ounce
SPREAD_POINTS = 200                                            # 200 steps of 0.001 = $0.20, an assumption
METHOD = [
    "HistData times are fixed EST (UTC-5); each time is moved to UTC by adding 5 hours.",
    "One-minute bars are sorted by time. A repeated minute is skipped; minutes before 15 Nov 2021 00:00 UTC are skipped.",
    "A bar takes the open of its first minute, the highest high, the lowest low and the close of its last minute.",
    "Prices are bid prices. The data has no spread: the test adds 200 steps of 0.001 ($0.20) to each bar.",
]


def utc_text(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M")


def zip_paths():
    return sorted(DATA_DIR.glob("DAT_ASCII_XAUUSD_M1_*.zip"))


def zip_signature():
    """The name, size and CRC32 checksum of each zip file. If any of them changes, the saved bars are out of date."""
    out = []
    for path in zip_paths():
        crc = 0
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                crc = zlib.crc32(chunk, crc)
        out.append({"name": path.name, "size": path.stat().st_size, "crc32": f"{crc:08x}"})
    return out


def build():
    """Reads each zip file once and builds the bars of every period, oldest first.
    Returns (arrays, report): arrays[period][field] holds the numbers; report says what was read from each file."""
    paths = zip_paths()
    if not paths:
        raise SystemExit(f"No zip files found in {DATA_DIR.relative_to(HERE)}. Put the HistData zip files there.")
    bars = {tf: [] for tf in TIMEFRAMES}
    current = {tf: None for tf in TIMEFRAMES}
    day_start = {}
    report = []
    for path in paths:
        rows, parsed = [], 0
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(name) as fh:
                for raw in fh:
                    line = raw.decode("ascii", "replace").strip()
                    if not line or not line[0].isdigit():
                        continue
                    parsed += 1
                    parts = line.split(";")
                    stamp = parts[0]                     # like 20261110 160000, in EST
                    day = stamp[:8]
                    base = day_start.get(day)
                    if base is None:
                        base = int(datetime(int(day[:4]), int(day[4:6]), int(day[6:8]), tzinfo=timezone.utc).timestamp())
                        day_start[day] = base
                    t = base + int(stamp[9:11]) * 3600 + int(stamp[11:13]) * 60 + int(stamp[13:15]) + EST_TO_UTC_SECONDS
                    rows.append((t, float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])))
        out_of_order = sum(1 for a, b in zip(rows, rows[1:]) if b[0] < a[0])
        rows.sort(key=lambda r: r[0])
        repeated = before = used = 0
        previous = None
        for t, o, h, l, c in rows:
            if t == previous:
                repeated += 1
                continue
            previous = t
            if t < FROM_UTC:
                before += 1
                continue
            used += 1
            for tf, seconds in TIMEFRAMES.items():
                start = t - t % seconds
                bar = current[tf]
                if bar is None or bar[0] != start:
                    if bar is not None:
                        bars[tf].append(bar)
                    current[tf] = [start, o, h, l, c]
                else:
                    bar[2] = max(bar[2], h)
                    bar[3] = min(bar[3], l)
                    bar[4] = c
        report.append({
            "name": path.name,
            "bytes": path.stat().st_size,
            "minutes_read": parsed,
            "out_of_order": out_of_order,
            "repeated_skipped": repeated,
            "before_start_skipped": before,
            "minutes_used": used,
            "first_minute_utc": utc_text(rows[0][0]) if rows else None,
            "last_minute_utc": utc_text(rows[-1][0]) if rows else None,
        })
    arrays = {}
    for tf in TIMEFRAMES:
        if current[tf] is not None:
            bars[tf].append(current[tf])
        finished = bars.pop(tf)
        arrays[tf] = {name: array("d", [row[i] for row in finished]) for i, name in enumerate(NAMES)}
    return arrays, report


def write_csv(series, path):
    """Writes bars as text: time (UTC), open, high, low and close."""
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8", newline="") as f:
        f.write("time_utc,open,high,low,close\n")
        for t, o, h, l, c in zip(series["time"], series["open"], series["high"], series["low"], series["close"]):
            f.write(f"{utc_text(t)},{o:.3f},{h:.3f},{l:.3f},{c:.3f}\n")
    os.replace(temporary, path)


def save(arrays, signature, report):
    """Writes the bars, their index and the hourly text file. Each file is written under a temporary name and then
    renamed, so a save that stops halfway never leaves a broken file in place. Returns the index."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tag = str(os.getpid())
    temporary_bars = CACHE_DIR / f"bars.{tag}.tmp"
    with open(temporary_bars, "wb") as f:
        for tf in TIMEFRAMES:
            for name in NAMES:
                arrays[tf][name].tofile(f)
    counts = {tf: len(arrays[tf]["time"]) for tf in TIMEFRAMES}
    index = {
        "version": VERSION,
        "symbol": SYMBOL,
        "built_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "method": METHOD,
        "zips": signature,
        "zip_report": report,
        "bars": counts,
        "first_utc": {tf: utc_text(arrays[tf]["time"][0]) for tf in TIMEFRAMES},
        "last_utc": {tf: utc_text(arrays[tf]["time"][-1]) for tf in TIMEFRAMES},
    }
    temporary_index = CACHE_DIR / f"index.{tag}.tmp"
    temporary_index.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary_bars, BARS_FILE)
    os.replace(temporary_index, INDEX_FILE)
    write_csv(arrays["H1"], CACHE_DIR / f"{SYMBOL}-H1.csv")
    return index


def read_saved(index):
    """The bars from the saved file, in the same shape build() returns."""
    counts = index["bars"]
    arrays = {}
    with open(BARS_FILE, "rb") as f:
        for tf in TIMEFRAMES:
            arrays[tf] = {}
            for name in NAMES:
                column = array("d")
                column.fromfile(f, counts[tf])
                arrays[tf][name] = column
    return arrays


def load(rebuild=False):
    """Returns (arrays, index, source). Uses the saved bars when the zip files are the ones they were built from;
    otherwise builds them again from the zip files and saves them."""
    signature = zip_signature()
    if not rebuild and INDEX_FILE.exists() and BARS_FILE.exists():
        try:
            index = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
            if index.get("version") == VERSION and index.get("zips") == signature:
                if BARS_FILE.stat().st_size == sum(index["bars"].values()) * len(NAMES) * 8:
                    return read_saved(index), index, "saved cache"
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # the saved bars cannot be read: they are built again below
    arrays, report = build()
    index = save(arrays, signature, report)
    return arrays, index, "zip files (cache built now)"


def checks(series):
    """Checks on the bars: a bar's high must reach its open and close, and its low must not be above them."""
    bad = 0
    per_year = {}
    for t, o, h, l, c in zip(series["time"], series["open"], series["high"], series["low"], series["close"]):
        if not (h >= max(o, c) and l <= min(o, c) and h >= l):
            bad += 1
        year = datetime.fromtimestamp(t, timezone.utc).year
        per_year[year] = per_year.get(year, 0) + 1
    return {"ohlc_violations": bad, "bars_per_year": per_year}


def load_data():
    """Returns (data, description). data is what strategy.run reads. description says what the bars are made of."""
    data, description, _ = load_with_bars()
    return data, description


def load_with_bars():
    """Returns (data, description, arrays): the same as load_data, and arrays holds the bars of every period."""
    arrays, index, source = load()
    h1 = arrays["H1"]
    count = len(h1["time"]) - 1                  # the newest hourly bar is left out: it can still be forming
    used = {name: values[:count] for name, values in h1.items()}
    times = [int(seconds) * 1000 for seconds in used["time"]]
    data = {
        "point": POINT,
        "h1": {
            "time": times,
            "open": list(used["open"]),
            "high": list(used["high"]),
            "low": list(used["low"]),
            "close": list(used["close"]),
            "spread": [SPREAD_POINTS] * count,
        },
    }
    spread_text = f"${SPREAD_POINTS * POINT:.2f} ({SPREAD_POINTS} steps of ${POINT:.3f})"
    files = [item["name"] for item in index["zips"]]
    first, last = utc_text(times[0] // 1000), utc_text(times[-1] // 1000)
    description = {
        "symbol": SYMBOL,
        "folder": str(DATA_DIR.relative_to(HERE)),
        "cache": str(CACHE_DIR.relative_to(HERE)),
        "files": files,
        "file_bytes": sum(item["size"] for item in index["zips"]),
        "zip_report": index["zip_report"],
        "bars_source": source,
        "built_utc": index["built_utc"],
        "count": count,
        "first_ms": times[0],
        "last_ms": times[-1],
        "left_out_utc": utc_text(h1["time"][count]),
        "point": POINT,
        "spread_points": SPREAD_POINTS,
        "spread_text": spread_text,
        "timezone": "UTC",
        "price": "bid prices; the ask is the bid plus the spread",
    }
    description.update(checks(used))
    description["summary"] = (
        f"{SYMBOL} hourly bars: {count} bars from {first} to {last} (UTC), from the cache in this folder "
        f"(built from {len(files)} HistData one-minute zip files in data\\HistData-XAUUSD-M1). "
        f"Bid prices, and a fixed spread of {spread_text} on every bar (an assumption; HistData has no spread)."
    )
    return data, description, arrays


def chart_candles(arrays, count):
    """The candles the chart can show besides the hourly bars of the test, by period name (M5, M15, D1).
    Each one is a dict of lists: time (seconds, UTC), open, high, low and close.
    The test leaves out the newest hourly bar, which begins at arrays["H1"]["time"][count]. No candle here begins at or
    after that time, so the 5-minute and 15-minute candles end where the test's hourly bars end. The daily candles are made
    from the hourly bars the test uses, so the day still forming ends at the same hour."""
    cutoff = arrays["H1"]["time"][count]
    series = {}
    for name in ("M5", "M15"):
        bars = arrays[name]
        n = bisect_left(bars["time"], cutoff)
        series[name] = {field: bars[field][:n] for field in NAMES}
    hourly = arrays["H1"]
    days = []  # one [start, open, high, low, close] per day, oldest first
    for i in range(count):
        start = hourly["time"][i] - hourly["time"][i] % 86400
        if days and days[-1][0] == start:
            day = days[-1]
            day[2] = max(day[2], hourly["high"][i])
            day[3] = min(day[3], hourly["low"][i])
            day[4] = hourly["close"][i]
        else:
            days.append([start, hourly["open"][i], hourly["high"][i], hourly["low"][i], hourly["close"][i]])
    series["D1"] = {field: [day[i] for day in days] for i, field in enumerate(NAMES)}
    return series


def export_csv(period):
    period = period.upper()
    if period not in TIMEFRAMES:
        raise SystemExit(f"Unknown period {period}. Use one of: {', '.join(TIMEFRAMES)}.")
    arrays, index, source = load()
    path = CACHE_DIR / f"{SYMBOL}-{period}.csv"
    write_csv(arrays[period], path)
    print(f"Wrote {len(arrays[period]['time'])} bars to {path.relative_to(HERE)}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--export":
        export_csv(args[1])
    else:
        arrays, index, source = load(rebuild="--rebuild" in args)
        print(f"Bars from the {source}. Cache folder: {CACHE_DIR.relative_to(HERE)}")
        print(f"Zip files: {len(index['zips'])}; one-minute rows read: "
              f"{sum(r['minutes_read'] for r in index['zip_report'])}")
        for tf in TIMEFRAMES:
            print(f"  {tf}: {index['bars'][tf]} bars, {index['first_utc'][tf]} to {index['last_utc'][tf]} (UTC)")
