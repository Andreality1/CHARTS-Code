"""EMA 9/21 crossover, buys only: the rules of ema_crossover_backtest.py, run on closed hourly bars.

Rules, on hourly bars of XAUUSD:
- Buy: the 9-hour average crosses above the 21-hour average on a closed bar. The buy is made at the next
  bar's open, plus the spread (the ask).
- Stop: 2 x ATR(14) of the signal bar, below the entry. It does not move.
- Exit: the 9-hour average crosses back below the 21-hour average on a closed bar. The trade closes at the
  next bar's open, or the stop is hit first (the stop is checked on each bar's low).
- No short trades and no take-profit. One trade at a time.

Simulated on bars. Broker checks (margin, stop levels, the cooldown after a failed order) are not modelled.
"""

NAME = "EMA 9/21 crossover (buys only)"
RULES = (
    "Buy when the 9-hour average crosses above the 21-hour average; sell when it crosses back below. "
    "Stop: 2 x ATR(14) of the signal bar, fixed. No short trades, no take-profit, one trade at a time."
)
PARAMS = {"fast": 9, "slow": 21, "atr_len": 14, "stop_atr": 2.0, "warmup": 50}
# The values the test chart lets you change: name, range and step.
PARAM_INFO = [
    {"key": "fast", "label": "Fast average (hours)", "min": 3, "max": 60, "step": 1},
    {"key": "slow", "label": "Slow average (hours)", "min": 10, "max": 200, "step": 1},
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
    Returns the closed trades as [entry_ms, entry, stop, exit_ms, exit, reason, side] (side 1 = long),
    the open trade, the pending order for the next open, indicator lines, marks (none in this model),
    a status text and the position on every bar.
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
    begin = max(p["warmup"], p["slow"])  # the rules start at bar 50, as in the backtest
    if start_ms is not None:
        while begin < n and t[begin] < start_ms:
            begin += 1
    trades, pos_state = [], [0] * n
    position = None       # {"entry_ms", "entry", "initial", "stop"} while a buy is open
    pending_entry = None  # ATR of the signal bar, for the buy at the next bar's open
    pending_exit = False  # a cross down seen on the previous bar: sell at this bar's open
    for i in range(begin, n):
        # 1) a cross down seen on the previous bar closes the trade at this bar's open
        if position and pending_exit:
            trades.append([position["entry_ms"], position["entry"], position["initial"], t[i], o[i],
                           "EMA cross down", 1])
            position = None
        pending_exit = False
        # 2) a cross up seen on the previous bar buys at this bar's open
        if pending_entry is not None and position is None:
            entry = o[i] + sp[i] * point  # buy at the ask
            stop = entry - p["stop_atr"] * pending_entry
            position = {"entry_ms": t[i], "entry": entry, "initial": stop, "stop": stop}
        pending_entry = None
        # 3) the stop is checked on this bar's low
        if position and l[i] <= position["stop"]:
            trades.append([position["entry_ms"], position["entry"], position["initial"], t[i],
                           min(position["stop"], o[i]), "stop", 1])
            position = None
        pos_state[i] = 1 if position else 0
        # 4) this bar's close decides what happens at the next bar's open
        crossed_up = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        crossed_down = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
        if position and crossed_down:
            pending_exit = True
        if position is None and crossed_up:
            pending_entry = atr[i]

    open_trade = None
    if position:
        open_trade = {"side": 1, "entry_ms": position["entry_ms"], "entry": position["entry"],
                      "stop": position["stop"], "be": False}
    pending = {"side": 1} if (pending_entry is not None and position is None) else None
    if open_trade:
        status = "Buy trade open: it closes when the 9-hour average crosses back below the 21-hour average, or at its stop"
    elif fast[n - 1] > slow[n - 1]:
        status = "9-hour average above the 21-hour average: no trade open, waiting for the next cross up"
    else:
        status = "9-hour average below the 21-hour average: no trade open"
    first = begin if full_lines else max(begin, n - LINE_BARS)
    lines = [
        {"name": "EMA %d" % p["fast"], "style": "ind-1", "ms": t[first:n], "values": fast[first:n]},
        {"name": "EMA %d" % p["slow"], "style": "ind-2", "ms": t[first:n], "values": slow[first:n]},
    ]
    return {"trades": trades, "open": open_trade, "pending": pending, "lines": lines, "marks": [],
            "status": status, "position": {"ms": t[:n], "value": pos_state}}
