"""Length lines: the swing rule used by DISTANCES BETWEEN LENGHT, as a small script.

Rule
----
* The chart starts at the first price. The first line starts there.
* A measure of `unit` (1 dollar) is checked on every price.
* While the price keeps rising, the highest price so far is tracked. The first price that
  falls `unit` below that high confirms a turn. The turn point is that high, the first time
  it was reached.
* The same happens the other way: while the price keeps falling, the lowest price is tracked,
  and the first price that rises `unit` above it confirms a turn at that low.
* Each line runs from one turn point to the next. A line is green (up) or red (down).

Usage
-----
    python length_lines.py                 # runs on a built-in synthetic price path
    python length_lines.py ticks.csv       # CSV with a column named "bid" (optional "time")
"""

import csv
import math
import random
import sys


def first_extreme(prices, start, end, want_high):
    """Index of the first highest (or lowest) price from start to end, inclusive."""
    best = start
    for k in range(start + 1, end + 1):
        if (prices[k] > prices[best]) if want_high else (prices[k] < prices[best]):
            best = k
    return best


def length_turns(prices, unit=1.0):
    """Return the indexes of the turn points. Index 0 (the first price) comes first."""
    if not prices:
        return []
    turns = [0]
    direction = 0            # 1 while measuring up, -1 while measuring down, 0 not known yet
    high = low = 0           # highest and lowest index since the start or the last turn

    for k in range(1, len(prices)):
        p = prices[k]
        if direction == 0:
            if p >= prices[low] + unit:          # rose one unit above the low: a valley, then up
                turns.append(low)
                direction = 1
                high = first_extreme(prices, low, k, want_high=True)
            elif p <= prices[high] - unit:       # fell one unit below the high: a crest, then down
                turns.append(high)
                direction = -1
                low = first_extreme(prices, high, k, want_high=False)
            else:
                if p > prices[high]:
                    high = k
                if p < prices[low]:
                    low = k
        elif direction > 0:
            if p > prices[high]:
                high = k
            elif p <= prices[high] - unit:       # turn down at the crest
                turns.append(high)
                direction = -1
                low = first_extreme(prices, high, k, want_high=False)
        else:
            if p < prices[low]:
                low = k
            elif p >= prices[low] + unit:        # turn up at the valley
                turns.append(low)
                direction = 1
                high = first_extreme(prices, low, k, want_high=True)
    return turns


def length_lines(prices, times=None, unit=1.0):
    """Return the lines as (start, end, 'up' or 'down') with times when given, else indexes."""
    turns = length_turns(prices, unit)
    lines = []
    for a, b in zip(turns, turns[1:]):
        direction = "up" if prices[b] > prices[a] else "down"
        start = times[a] if times else a
        end = times[b] if times else b
        lines.append((start, end, direction))
    return lines


def load_csv(path):
    times, prices = [], []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            prices.append(float(row["bid"]))
            times.append(row.get("time"))
    return times, prices


def synthetic(count=20000, seed=1):
    """The same price path as the test chart: random steps with a slow wave."""
    random.seed(seed)
    times, prices = [], []
    price, t = 4000.0, 1762646400000
    for i in range(count):
        t += random.randint(200, 4000)
        price += math.sin(i / 900) * 0.4 + random.gauss(0, 0.3)
        times.append(t)
        prices.append(round(price, 3))
    return times, prices


if __name__ == "__main__":
    if len(sys.argv) > 1:
        times, prices = load_csv(sys.argv[1])
    else:
        times, prices = synthetic()
    lines = length_lines(prices, times)
    print(f"{len(prices)} prices, {len(lines)} lines")
    for start, end, direction in lines[:10]:
        print(f"  {direction:4}  {start} -> {end}")
