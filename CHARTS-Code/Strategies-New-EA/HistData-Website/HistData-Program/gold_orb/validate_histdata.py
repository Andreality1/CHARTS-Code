"""Runs the GOLD ORB validation on HistData's one-minute XAU/USD bars (bid prices). The hourly, 15-minute and 5-minute
bars come from the saved bars in HistData-Website\\cache (see histdata_cache.py in HistData-Program), which are built
from the zip files in HistData-Website\\data when those change. HistData has no ask prices, so every bar gets a spread
of 200 points ($0.20), the typical spread in the saved Exness data. Then it runs the same checks as validate.py and
writes validation-results-HISTDATA-H1.txt, -M15.txt and -M5.txt into this folder. No orders are sent, and nothing is
downloaded.
Run from HistData-Program:  .\\.venv\\Scripts\\python.exe -B gold_orb\\validate_histdata.py
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent            # ...\HistData-Program\gold_orb
sys.path[:0] = [str(HERE), str(HERE.parent)]      # validate.py is in this folder; histdata_cache.py one level up
import validate  # noqa: E402  the checks of validate.py, reused unchanged
import histdata_cache  # noqa: E402  the saved bars

POINT = 0.001
SPREAD_POINTS = 200                  # 200 points = $0.20, the median spread in the saved Exness bars


def payload(bars):
    """The same shape as the MT5 data in validate.py: times in milliseconds, prices, spread in points."""
    return {"point": POINT, "h1": {
        "time": [b[0] * 1000 for b in bars],
        "open": [b[1] for b in bars],
        "high": [b[2] for b in bars],
        "low": [b[3] for b in bars],
        "close": [b[4] for b in bars],
        "spread": [SPREAD_POINTS] * len(bars)}}


def finished_bars(columns):
    """The bars as (UTC seconds, open, high, low, close), without the newest bar, which may still be forming."""
    count = len(columns["time"]) - 1
    return [(int(t), o, h, l, c) for t, o, h, l, c in zip(
        columns["time"][:count], columns["open"][:count], columns["high"][:count],
        columns["low"][:count], columns["close"][:count])]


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
    bars, source = histdata_cache.load()
    print(f"Bars from the {source}: " + ", ".join(f"{name} {len(bars[name]['time'])}" for name in ("H1", "M15", "M5")))
    PAYLOADS = {key: payload(finished_bars(bars[key])) for key in ("H1", "M15", "M5")}
    for key, data in PAYLOADS.items():
        print(f"{key} bars: {len(data['h1']['time'])}")
    validate.HERE = HERE
    validate.fetch = lambda run: PAYLOADS[run["key"]]
    for name in RUNS:
        validate.main(name)
