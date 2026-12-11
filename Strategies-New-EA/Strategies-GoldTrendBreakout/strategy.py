"""Gold Trend Breakout Lite, rebuilt in Python from GoldTrendBreakoutLite.mq5.

Source: Shipra Gupta (SGupta30), MQL5 Code Base 79733. The rules follow the source code.

- Trend: the D1 EMA(100) must be rising over the last 3 completed days for longs, falling for shorts.
- Breakout: a closed H1 bar must close above the highest high (or below the lowest low) of the
  120 H1 bars before it.
- Entry: at the open of the next H1 bar (buy at the ask, sell at the bid).
  Stop = 3 x ATR(14) of the signal bar.
- Break-even: once a closed H1 bar is +1R or better, the stop moves to 0.1R beyond the entry.
- No take-profit. One trade at a time. Shorts allowed.

Simulated on bars. Broker checks (margin, stop levels, the cooldown after a failed order) are not modelled.
"""

NAME = "Gold Trend Breakout Lite"
RULES = (
    "Trend: the daily EMA(100) must be rising (longs) or falling (shorts) over the last 3 completed days. "
    "Breakout: a closed hourly bar beyond the highest high or lowest low of the 120 bars before it. "
    "Stop: 3 x ATR(14). Break-even: the stop moves to +0.1R once a trade is +1R. "
    "No take-profit, one trade at a time."
)
PARAMS = {
    "donchian": 120, "trend_ema": 100, "slope_bars": 3, "allow_short": True,
    "atr_len": 14, "stop_atr": 3.0, "be_r": 1.0, "lock_r": 0.1,
}
# The values the test chart lets you change: name, range and step.
PARAM_INFO = [
    {"key": "donchian", "label": "Channel length (H1 bars)", "min": 20, "max": 300, "step": 1},
    {"key": "trend_ema", "label": "Daily EMA period", "min": 10, "max": 300, "step": 1},
    {"key": "slope_bars", "label": "Daily EMA slope (days)", "min": 1, "max": 10, "step": 1},
    {"key": "stop_atr", "label": "Stop = ATR x", "min": 0.5, "max": 6.0, "step": 0.1},
    {"key": "be_r", "label": "Break-even trigger (R)", "min": 0.5, "max": 3.0, "step": 0.1},
    {"key": "lock_r", "label": "Break-even lock (R)", "min": 0.0, "max": 1.0, "step": 0.05},
]
LINE_BARS = 240  # hourly bars of indicator lines returned by default (10 days)


def ema(values, length):
    alpha = 2 / (length + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def atr_wilder(highs, lows, closes, length):
    true_range = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        true_range.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    out = [0.0] * len(closes)
    out[length - 1] = sum(true_range[:length]) / length
    for i in range(length, len(closes)):
        out[i] = (out[i - 1] * (length - 1) + true_range[i]) / length
    return out


def run(data, params=None, full_lines=False, start_ms=None):
    """Runs the rules on the bars.

    data = {"point": price per point,
            "h1": {"time" (ms), "open", "high", "low", "close", "spread"},
            "d1": {"time" (ms), "close"}}
    The newest hourly bar must already be left out, because it is still forming.
    Returns the closed trades as [entry_ms, entry, stop, exit_ms, exit, reason, side] (side 1 = long,
    -1 = short), the open trade, the pending order for the next open, indicator lines, break-even marks
    and a short status text. full_lines=True returns the indicator lines for the whole history.
    """
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)
    N = p["donchian"]
    dtimes = data["d1"]["time"]
    dema = ema(data["d1"]["close"], p["trend_ema"])
    atr = atr_wilder(h, l, c, p["atr_len"])

    # Trend for each hourly bar, from the completed daily bars before that bar's day.
    trend, daily = [0] * n, [None] * n
    j = 0
    for i in range(n):
        while j + 1 < len(dtimes) and dtimes[j + 1] <= t[i]:
            j += 1
        if dtimes[j] > t[i]:
            continue
        new, old = j - 1, j - 1 - p["slope_bars"]
        if old < 0:
            continue
        daily[i] = dema[new]
        trend[i] = 1 if dema[new] > dema[old] else (-1 if dema[new] < dema[old] else 0)

    trades, marks = [], []
    pos_state = [0] * n  # the position while each hourly bar runs: 1 long, -1 short, 0 none
    position = None
    pending = None
    # start_ms: start flat from the first bar at or after this time (the indicators still use all earlier bars).
    begin = N + 1
    if start_ms is not None:
        while begin < n and t[begin] < start_ms:
            begin += 1
    for i in range(begin, n + 1):
        s = i - 1                  # the signal bar: the last closed bar
        last = i == n            # bar i is still forming, so its decisions are shown as pending
        now_ms = t[i] if not last else t[s] + 3600000
        if position:
            # The EA checks break-even on the bar that just closed.
            side, entry, r = position["side"], position["entry"], position["r"]
            if side * (c[s] - entry) / r >= p["be_r"]:
                be = entry + side * p["lock_r"] * r
                if (side > 0 and be > position["stop"]) or (side < 0 and be < position["stop"]):
                    position["stop"], position["be"] = be, True
                    marks.append({"ms": now_ms, "price": be, "style": "op-be"})
        else:
            hh, ll = max(h[s - N:s]), min(l[s - N:s])
            trend_now = trend[s] if last else trend[i]
            long_ok = c[s] > hh and trend_now > 0
            short_ok = p["allow_short"] and c[s] < ll and trend_now < 0
            if long_ok or short_ok:
                side = 1 if long_ok else -1
                if last:
                    pending = {"side": side}
                else:
                    entry = o[i] + sp[i] * point if side > 0 else o[i]  # buy at the ask, sell at the bid
                    r = p["stop_atr"] * atr[s]
                    position = {"side": side, "entry": entry, "entry_ms": t[i], "r": r,
                                "stop": entry - side * r, "initial": entry - side * r, "be": False}
        # The stop can be hit during bar i. The newest bar is still open, so it is not checked yet.
        if position and not last:
            side, stop = position["side"], position["stop"]
            if side > 0:
                hit, fill = l[i] <= stop, min(stop, o[i])
            else:
                ask_open = o[i] + sp[i] * point
                hit, fill = h[i] + sp[i] * point >= stop, max(stop, ask_open)
            if hit:
                trades.append([position["entry_ms"], position["entry"], position["initial"], t[i], fill,
                               "breakeven stop" if position["be"] else "stop", side])
                position = None
        if i < n:
            pos_state[i] = position["side"] if position else 0

    open_trade = None
    if position:
        open_trade = {"side": position["side"], "entry_ms": position["entry_ms"], "entry": position["entry"],
                      "stop": position["stop"], "be": position["be"]}

    if open_trade:
        status = "Long trade open" if open_trade["side"] > 0 else "Short trade open"
    else:
        status = {1: "Trend up: longs only", -1: "Trend down: shorts only"}.get(trend[n - 1], "No trend: no trades")

    first = N + 1 if full_lines else max(N + 1, n - LINE_BARS)
    daily_ms, daily_vals, hi_ms, hi_vals, lo_vals = [], [], [], [], []
    for i in range(first, n):
        if daily[i] is not None:
            daily_ms.append(t[i])
            daily_vals.append(daily[i])
        hi_ms.append(t[i])
        hi_vals.append(max(h[i - N:i]))
        lo_vals.append(min(l[i - N:i]))
    lines = [
        {"name": "Daily EMA %d" % p["trend_ema"], "style": "ind-1", "ms": daily_ms, "values": daily_vals},
        {"name": "Breakout high (%d bars)" % N, "style": "ind-2", "ms": hi_ms, "values": hi_vals},
        {"name": "Breakout low (%d bars)" % N, "style": "ind-3", "ms": hi_ms, "values": lo_vals},
    ]
    return {"trades": trades, "open": open_trade, "pending": pending, "lines": lines,
            "marks": marks, "status": status,
            "position": {"ms": t[N + 1:n], "value": pos_state[N + 1:n]}}
