"""The saved bars. The one-minute HistData zip files are read and turned into bars once, and the bars are kept in a
file. The two websites and the validation load that file instead of reading the zip files again.

The saved file is in HistData-Website\\cache: bars.bin (the bars) and index.json (the zip files they were built
from). When the zip files still have the same names, sizes and dates, the bars are loaded from the saved file.
When a zip file has changed, or the saved file is missing or damaged, the bars are built from the zip files again
and saved. The zip files themselves are never changed.

A bar is the open, high, low and close of its period, in UTC, from bid prices. The newest bar of each timeframe is
kept here; the callers leave it out, because it is still forming.

To rebuild the saved file by hand, from HistData-Program:  .\\.venv\\Scripts\\python.exe -B histdata_cache.py --rebuild
"""
import datetime as dt
import json
import os
import sys
import time
import zipfile
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent                      # HistData-Program
DATA_FOLDER = HERE.parent / "data" / "HistData-XAUUSD-M1"   # the 16 zip files, in HistData-Website\data
CACHE_FOLDER = HERE.parent / "cache"                        # the saved bars, in HistData-Website\cache
VERSION = 1                                                 # changes if the layout of bars.bin changes
TIMEFRAMES = {"M5": 300, "M15": 900, "H1": 3600, "D1": 86400}   # name -> length of a bar, in seconds
NAMES = ("time", "open", "high", "low", "close")
EST_TO_UTC_SECONDS = 5 * 3600                               # HistData timestamps are fixed EST (UTC-5)
FROM_UTC = int(dt.datetime(2021, 11, 15, tzinfo=dt.timezone.utc).timestamp())  # the same start as the validation


def zip_signature(data_folder=DATA_FOLDER):
    """The name, size and date of each zip file. If any of them changes, the saved bars are out of date."""
    out = []
    for path in sorted(Path(data_folder).glob("DAT_ASCII_XAUUSD_M1_*.zip")):
        info = path.stat()
        out.append({"name": path.name, "size": info.st_size, "modified_ns": info.st_mtime_ns})
    return out


def build(data_folder=DATA_FOLDER):
    """Reads each zip file once, sorts its minutes, and groups them into bars of every timeframe.
    Returns {timeframe: {"time": ..., "open": ..., "high": ..., "low": ..., "close": ...}}, oldest bar first."""
    bars = {tf: [] for tf in TIMEFRAMES}
    current = {tf: None for tf in TIMEFRAMES}
    day_start = {}
    for path in sorted(Path(data_folder).glob("DAT_ASCII_XAUUSD_M1_*.zip")):
        rows = []
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(name) as fh:
                for raw in fh:
                    line = raw.decode("ascii", "replace").strip()
                    if not line or not line[0].isdigit():
                        continue
                    parts = line.split(";")
                    stamp = parts[0]                          # like 20261110 160000, in EST
                    day = stamp[:8]
                    base = day_start.get(day)
                    if base is None:
                        base = int(dt.datetime(int(day[:4]), int(day[4:6]), int(day[6:8]),
                                               tzinfo=dt.timezone.utc).timestamp())
                        day_start[day] = base
                    t = (base + int(stamp[9:11]) * 3600 + int(stamp[11:13]) * 60 + int(stamp[13:15])
                         + EST_TO_UTC_SECONDS)
                    rows.append((t, float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])))
        rows.sort(key=lambda r: r[0])                         # a few rows are out of order in the files
        previous = None
        for t, o, h, l, c in rows:
            if t == previous or t < FROM_UTC:
                previous = t
                continue
            previous = t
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
    result = {}
    for tf in TIMEFRAMES:
        if current[tf] is not None:
            bars[tf].append(current[tf])
        finished = bars.pop(tf)                               # the list form is no longer needed
        result[tf] = {name: array("d", [row[i] for row in finished]) for i, name in enumerate(NAMES)}
    return result


def save(bars, signature, cache_folder=CACHE_FOLDER):
    """Writes the bars and what they were built from. Each file is written under a temporary name and then renamed,
    so a save that is stopped halfway never leaves a broken file in place."""
    cache_folder.mkdir(parents=True, exist_ok=True)
    tag = str(os.getpid())
    temporary_bars = cache_folder / f"bars.{tag}.tmp"
    with open(temporary_bars, "wb") as f:
        for tf in TIMEFRAMES:
            for name in NAMES:
                bars[tf][name].tofile(f)
    index = {"version": VERSION, "zips": signature, "bars": {tf: len(bars[tf]["time"]) for tf in TIMEFRAMES}}
    temporary_index = cache_folder / f"index.{tag}.tmp"
    temporary_index.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary_bars, cache_folder / "bars.bin")
    os.replace(temporary_index, cache_folder / "index.json")


def read(cache_folder, index):
    """The bars from the saved file, in the same shape build() returns."""
    counts = index["bars"]
    bars = {}
    with open(cache_folder / "bars.bin", "rb") as f:
        for tf in TIMEFRAMES:
            bars[tf] = {}
            for name in NAMES:
                column = array("d")
                column.fromfile(f, counts[tf])
                bars[tf][name] = column
    return bars


def load(data_folder=DATA_FOLDER, cache_folder=CACHE_FOLDER):
    """The bars of every timeframe, and where they came from: "saved file" or "zip files".
    If the saved file does not match the zip files, or cannot be read, the bars are built from the zip files and
    the saved file is written again."""
    signature = zip_signature(data_folder)
    try:
        index = json.loads((cache_folder / "index.json").read_text(encoding="utf-8"))
        if index.get("version") == VERSION and index.get("zips") == signature:
            expected = sum(index["bars"].values()) * len(NAMES) * 8
            if os.path.getsize(cache_folder / "bars.bin") == expected:
                return read(cache_folder, index), "saved file"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                       # no saved file yet, or it cannot be read: the bars are built again below
    bars = build(data_folder)
    try:
        save(bars, signature, cache_folder)
    except OSError:
        pass                       # the bars are right; the next start tries to save them again
    return bars, "zip files"


if __name__ == "__main__":
    started = time.time()
    if "--rebuild" in sys.argv:
        signature = zip_signature()
        bars = build()
        save(bars, signature)
        source = "zip files (rebuilt)"
    else:
        bars, source = load()
    counts = ", ".join(f"{name} {len(bars[name]['time'])}" for name in TIMEFRAMES)
    print(f"Bars from the {source}, in {time.time() - started:.2f} s: {counts}")
