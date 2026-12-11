"""The saved HistData bars of this template, read from the cache folder next to this file.

This is the template version of histdata_cache.py in the HistData program. It reads the saved bars only: bars.bin and
index.json in the cache folder. It does not build the bars from the one-minute zip files, so the template needs no zip
files. load() returns the same shape as the program's version, so histdata_mt5.py and validate_model.py work with either.
To refresh the bars, build them in the HistData program and copy its cache folder here.
"""
import json
import sys
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent               # the template folder
CACHE_FOLDER = HERE / "cache"
DATA_FOLDER = CACHE_FOLDER                           # histdata_mt5.py names the data folder this way
BARS_FILE = CACHE_FOLDER / "bars.bin"
INDEX_FILE = CACHE_FOLDER / "index.json"
TIMEFRAMES = ("M5", "M15", "H1", "D1")               # the order the bars are stored in
COLUMNS = ("time", "open", "high", "low", "close")   # five float64 arrays per timeframe, in this order


def load():
    """The bars of every timeframe, oldest first: {"M5": {"time": ..., "open": ..., ...}, ...}, and "saved file"."""
    if not BARS_FILE.exists() or not INDEX_FILE.exists():
        raise SystemExit(f"There are no saved bars in {CACHE_FOLDER}. Copy bars.bin and index.json there.")
    counts = json.loads(INDEX_FILE.read_text(encoding="utf-8"))["bars"]
    expected = sum(len(COLUMNS) * 8 * counts[name] for name in TIMEFRAMES)
    size = BARS_FILE.stat().st_size
    if size != expected:
        raise SystemExit(f"{BARS_FILE} has {size} bytes, but {INDEX_FILE} needs {expected}. Copy the cache again.")
    values = array("d")
    values.frombytes(BARS_FILE.read_bytes())
    if sys.byteorder != "little":
        values.byteswap()                            # the file is stored little-endian
    bars = {}
    start = 0
    for name in TIMEFRAMES:
        n = counts[name]
        bars[name] = {}
        for column in COLUMNS:
            bars[name][column] = values[start:start + n]
            start += n
    return bars, "saved file"
