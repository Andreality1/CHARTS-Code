"""Checks GoldAutoEA's latest bar against the same rules, run on the bars it saved.

Run it after a new H1 bar has closed:
    python validate_auto.py                 (uses this PC's MQL4\\Files folder)
    python validate_auto.py "<folder>"      (any folder with auto_bars.csv and auto_log.csv)
Exit code 0 means every check passed, 1 means a mismatch, 2 means the last bar was skipped.
The EMA, Wilder ATR and crossover code is copied from Strategies-Outside/app.py.
"""
import csv
import os
import sys

DEFAULT_FILES = r"C:\Users\Elity\AppData\Roaming\MetaQuotes\Terminal\50CA3DFB510CC5A8F28B48D1BF2A5702\MQL4\Files"
FAST, SLOW, ATR_LEN = 9, 21, 14
TOL = 1e-6


def ema(values, length):  # app.py
    alpha = 2 / (length + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def atr_wilder(highs, lows, closes, length):  # app.py
    true_range = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        true_range.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    out = [0.0] * len(closes)
    out[length - 1] = sum(true_range[:length]) / length
    for i in range(length, len(closes)):
        out[i] = (out[i - 1] * (length - 1) + true_range[i]) / length
    return out


def check(folder):
    with open(os.path.join(folder, "auto_log.csv"), newline="", encoding="ascii") as f:
        last = list(csv.DictReader(f))[-1]
    if last["action"].startswith("SKIP_HISTORY"):
        print("The last bar was skipped (not enough history). Nothing to check yet.")
        return 2
    with open(os.path.join(folder, "auto_bars.csv"), newline="", encoding="ascii") as f:
        bars = list(csv.DictReader(f))
    times = [r["bar_server_time"] for r in bars]
    highs = [float(r["high"]) for r in bars]
    lows = [float(r["low"]) for r in bars]
    closes = [float(r["close"]) for r in bars]
    fast, slow = ema(closes, FAST), ema(closes, SLOW)
    atr = atr_wilder(highs, lows, closes, ATR_LEN)
    i = len(closes) - 1
    up = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
    down = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
    results = {
        "bar": last["bar_server_time"] == times[i],
        "close": abs(float(last["close"]) - closes[i]) <= TOL,
        "ema_fast": abs(float(last["ema_fast"]) - fast[i]) <= TOL,
        "ema_slow": abs(float(last["ema_slow"]) - slow[i]) <= TOL,
        "atr": abs(float(last["atr"]) - atr[i]) <= TOL,
        "cross": last["cross"] == ("UP" if up else "DOWN" if down else "NONE"),
    }
    for name, ok in results.items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"bars used: {len(closes)}   bar: {times[i]}   cross: {last['cross']}   action: {last['action']}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(check(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_FILES))
