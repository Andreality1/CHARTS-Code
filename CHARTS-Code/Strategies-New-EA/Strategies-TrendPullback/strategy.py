"""Trend Pullback: a model written here, not downloaded.

Rules, on hourly bars of XAUUSD:
- Trend: the fast average (50 hours) above the slow average (200 hours) is an uptrend; below it, a downtrend.
- Long: in an uptrend, a bar dips down to the fast average and closes back above it.
  The buy is made at the next bar's open (the ask).
- Short: the mirror image in a downtrend (a rally up to the fast average that closes back below it).
- Stop: 2 x ATR(14) from the entry. It does not move.
- Exit: the trend flips against the trade (the fast average crosses the slow one), and the trade closes
  at the next bar's open. Or the stop is hit first.
- No take-profit. One trade at a time.

Simulated on bars. Broker checks (margin, stop levels, the cooldown after a failed order) are not modelled.
"""

NAME = "Trend Pullback"
FORWARD_TEST = True  # the test page runs a forward test on live bars (paper only, no orders); see README.txt
RULES = (
    "Trend: the 50-hour average above the 200-hour average is up; below it, down. "
    "Long: in an uptrend the hourly bar dips to the 50-hour average and closes back above it; "
    "short: the mirror image. Stop: 2 x ATR(14), fixed. "
    "Exit: the trend flips against the trade, or the stop is hit. No take-profit, one trade at a time."
)
PARAMS = {"fast": 50, "slow": 200, "atr_len": 14, "stop_atr": 2.0, "allow_short": True}
# The values the test chart lets you change: name, range and step.
PARAM_INFO = [
    {"key": "fast", "label": "Fast average (hours)", "min": 10, "max": 150, "step": 1},
    {"key": "slow", "label": "Slow average (hours)", "min": 50, "max": 400, "step": 1},
    {"key": "stop_atr", "label": "Stop = ATR x", "min": 0.5, "max": 5.0, "step": 0.25},
]
LINE_BARS = 240  # hourly bars of lines returned by default (10 days)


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
    """Runs the rules on the hourly bars.

    data = {"point": price per point, "h1": {"time" (ms), "open", "high", "low", "close", "spread"}}
    The newest hourly bar must already be left out, because it is still forming.
    Returns the closed trades as [entry_ms, entry, stop, exit_ms, exit, reason, side] (side 1 = long,
    -1 = short), the open trade, the pending order for the next open, indicator lines, marks (none in
    this model), a status text and the position on every bar.
    start_ms: start flat from the first bar at or after this time (the averages still use all earlier bars).
    """
    p = dict(PARAMS, **(params or {}))
    if p["fast"] >= p["slow"]:
        raise ValueError("The fast average must be shorter than the slow average.")
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)
    fast = ema(c, p["fast"])
    slow = ema(c, p["slow"])
    atr = atr_wilder(h, l, c, p["atr_len"])
    begin = 3 * p["slow"]  # let the averages settle before the first decision
    if start_ms is not None:
        while begin < n and t[begin] < start_ms:
            begin += 1
    trades, pos_state = [], [0] * n
    position = None
    pending_entry = None   # (side, ATR of the signal bar) for the next bar's open
    pending_exit = False   # a trend flip seen on the previous bar: close at this bar's open
    for i in range(begin, n):
        # 1) a trend flip seen on the previous bar closes the trade at this bar's open
        if position and pending_exit:
            exit_price = o[i] if position["side"] > 0 else o[i] + sp[i] * point
            trades.append([position["entry_ms"], position["entry"], position["initial"], t[i], exit_price,
                           "trend flip", position["side"]])
            position = None
        pending_exit = False
        # 2) a pullback seen on the previous bar is traded at this bar's open
        if pending_entry and position is None:
            side, signal_atr = pending_entry
            entry = o[i] + sp[i] * point if side > 0 else o[i]  # buy at the ask, sell at the bid
            stop_distance = p["stop_atr"] * signal_atr
            position = {"side": side, "entry": entry, "entry_ms": t[i],
                        "initial": entry - side * stop_distance, "stop": entry - side * stop_distance}
        pending_entry = None
        # 3) the stop can be hit during this bar
        if position:
            side, stop = position["side"], position["stop"]
            if side > 0:
                hit, fill = l[i] <= stop, min(stop, o[i])
            else:
                hit, fill = h[i] + sp[i] * point >= stop, max(stop, o[i] + sp[i] * point)
            if hit:
                trades.append([position["entry_ms"], position["entry"], position["initial"], t[i], fill,
                               "stop", side])
                position = None
        pos_state[i] = position["side"] if position else 0
        # 4) this bar's close decides what happens at the next bar's open
        up, down = fast[i] > slow[i], fast[i] < slow[i]
        if position:
            if (position["side"] > 0 and down) or (position["side"] < 0 and up):
                pending_exit = True
        elif up and l[i] <= fast[i] and c[i] > fast[i]:
            pending_entry = (1, atr[i])
        elif down and p["allow_short"] and h[i] >= fast[i] and c[i] < fast[i]:
            pending_entry = (-1, atr[i])

    open_trade = None
    if position:
        open_trade = {"side": position["side"], "entry_ms": position["entry_ms"], "entry": position["entry"],
                      "stop": position["stop"], "be": False}
    pending = {"side": pending_entry[0]} if (pending_entry and position is None) else None
    if open_trade:
        status = ("Long" if open_trade["side"] > 0 else "Short") + " trade open: it closes on a trend flip or at its stop"
    elif fast[n - 1] > slow[n - 1]:
        status = "Trend up: buying pullbacks"
    elif fast[n - 1] < slow[n - 1]:
        status = "Trend down: selling rallies"
    else:
        status = "No trend"
    first = begin if full_lines else max(begin, n - LINE_BARS)
    lines = [
        {"name": "Fast average (%d h)" % p["fast"], "style": "ind-1", "ms": t[first:n], "values": fast[first:n]},
        {"name": "Slow average (%d h)" % p["slow"], "style": "ind-2", "ms": t[first:n], "values": slow[first:n]},
    ]
    return {"trades": trades, "open": open_trade, "pending": pending, "lines": lines, "marks": [],
            "status": status, "position": {"ms": t[:n], "value": pos_state}}
