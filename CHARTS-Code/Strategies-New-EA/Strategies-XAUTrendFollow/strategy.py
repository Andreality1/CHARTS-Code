"""XAU Trend Follow, rebuilt in Python from the rules described by its author (maker-tung,
GitHub: xauusd-trend-follow). The MQL5 source is not copied; this file is a new implementation
of the same rules, so it can be checked on our own MT5 history.

Rules (H1 bars, long only, one trade at a time):
- Trend gate: the closed bar's close is above EMA(200).
- ADX filter (on by default): ADX(14) of the closed bar is at least 20.
- One trigger on the closed bar (any one of three):
    1. MACD line crosses above its signal line.
    2. Stochastic %K crosses above %D while %K is below 60.
    3. EMA(9) crosses above EMA(21).
- Entry at the open of the next bar, at the ask (open + spread).
- Stop = entry - 1.25 x ATR(14) of the signal bar. Target = entry + 6 x ATR(14).
- Time exit: closed at the open after 60 bars if neither level was hit.
- Stop first, if one bar touches both the stop and the target.

Assumed where the description gives no number: MACD 12/26/9 and Stochastic 5/3/3 (MT5 defaults).
Not modelled: the daily loss halts, the lot sizing and the magic number (they do not change which
trades the rules take, only how big they are and when the EA stops trading for the day).
Simulated on bars, using the spread MT5 recorded for each bar.
"""

NAME = "XAU Trend Follow (port)"
RULES = (
    "Long only, H1. Close above EMA(200), ADX(14) at least 20, and one of: MACD crossing up, "
    "Stochastic %K crossing above %D below 60, or EMA(9) crossing above EMA(21). "
    "Entry at the next open. Stop 1.25 x ATR(14), target 6 x ATR(14), time exit after 60 bars."
)
PARAMS = {
    "ema_trend": 200, "ema_fast": 9, "ema_slow": 21,
    "use_adx": True, "adx_len": 14, "adx_min": 20.0,
    "macd_fast": 12, "macd_slow": 26, "macd_signal": 9,
    "stoch_k": 5, "stoch_slow": 3, "stoch_d": 3, "stoch_max": 60.0,
    "atr_len": 14, "sl_atr": 1.25, "tp_atr": 6.0, "max_bars": 60,
}
# The values the test chart lets you change: name, range and step.
PARAM_INFO = [
    {"key": "sl_atr", "label": "Stop = ATR x", "min": 0.5, "max": 4.0, "step": 0.05},
    {"key": "tp_atr", "label": "Target = ATR x", "min": 1.0, "max": 12.0, "step": 0.1},
    {"key": "max_bars", "label": "Time exit (H1 bars)", "min": 10, "max": 200, "step": 1},
    {"key": "adx_min", "label": "ADX minimum", "min": 0.0, "max": 40.0, "step": 1.0},
    {"key": "stoch_max", "label": "Stochastic maximum", "min": 20.0, "max": 90.0, "step": 1.0},
    {"key": "ema_trend", "label": "Trend EMA period", "min": 20, "max": 400, "step": 1},
]
LINE_BARS = 240  # hourly bars of indicator lines returned by default (10 days)


def ema(values, length):
    alpha = 2 / (length + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def sma(values, length):
    out = [values[0]] * len(values)
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= length:
            total -= values[i - length]
        if i >= length - 1:
            out[i] = total / length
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


def adx_wilder(highs, lows, closes, length):
    """Average directional index (Wilder). Values are valid from about bar 2 x length."""
    n = len(closes)
    tr, plus, minus = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        up, down = highs[i] - highs[i - 1], lows[i - 1] - lows[i]
        plus[i] = up if up > down and up > 0 else 0.0
        minus[i] = down if down > up and down > 0 else 0.0
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
    out = [0.0] * n
    if n <= 2 * length:
        return out
    s_tr = sum(tr[1:length + 1])
    s_plus = sum(plus[1:length + 1])
    s_minus = sum(minus[1:length + 1])
    dx = [0.0] * n
    for i in range(length, n):
        if i > length:
            s_tr = s_tr - s_tr / length + tr[i]
            s_plus = s_plus - s_plus / length + plus[i]
            s_minus = s_minus - s_minus / length + minus[i]
        di_plus = 100 * s_plus / s_tr if s_tr else 0.0
        di_minus = 100 * s_minus / s_tr if s_tr else 0.0
        total = di_plus + di_minus
        dx[i] = 100 * abs(di_plus - di_minus) / total if total else 0.0
    first = 2 * length
    out[first] = sum(dx[length + 1:first + 1]) / length
    for i in range(first + 1, n):
        out[i] = (out[i - 1] * (length - 1) + dx[i]) / length
    return out


def stochastic(highs, lows, closes, k_len, slow, d_len):
    raw = [0.0] * len(closes)
    for i in range(len(closes)):
        start = max(0, i - k_len + 1)
        hh, ll = max(highs[start:i + 1]), min(lows[start:i + 1])
        raw[i] = 100 * (closes[i] - ll) / (hh - ll) if hh > ll else 50.0
    k = sma(raw, slow)
    d = sma(k, d_len)
    return k, d


def run(data, params=None, full_lines=False, start_ms=None):
    """Runs the rules on the bars.

    data = {"point": price per point,
            "h1": {"time" (ms), "open", "high", "low", "close", "spread"},
            "d1": {"time" (ms), "close"}}   (the daily bars are not needed by these rules)
    The newest hourly bar must already be left out, because it is still forming.
    Returns the closed trades as [entry_ms, entry, stop, exit_ms, exit, reason, side] (side 1 = long),
    the open trade, the pending order for the next open, indicator lines, marks and a status text.
    """
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)

    trend_ema = ema(c, p["ema_trend"])
    fast = ema(c, p["ema_fast"])
    slow = ema(c, p["ema_slow"])
    macd_line = [a - b for a, b in zip(ema(c, p["macd_fast"]), ema(c, p["macd_slow"]))]
    macd_signal = ema(macd_line, p["macd_signal"])
    stoch_k, stoch_d = stochastic(h, l, c, p["stoch_k"], p["stoch_slow"], p["stoch_d"])
    adx_values = adx_wilder(h, l, c, p["adx_len"])
    atr = atr_wilder(h, l, c, p["atr_len"])

    def signal(s):
        """1 when the closed bar s gives a long signal, otherwise 0."""
        if c[s] <= trend_ema[s]:
            return 0
        if p["use_adx"] and adx_values[s] < p["adx_min"]:
            return 0
        macd_cross = macd_line[s] > macd_signal[s] and macd_line[s - 1] <= macd_signal[s - 1]
        stoch_cross = stoch_k[s] > stoch_d[s] and stoch_k[s - 1] <= stoch_d[s - 1] and stoch_k[s] < p["stoch_max"]
        ema_cross = fast[s] > slow[s] and fast[s - 1] <= slow[s - 1]
        return 1 if (macd_cross or stoch_cross or ema_cross) else 0

    warm_up = max(p["ema_trend"], 2 * p["adx_len"] + 2, p["macd_slow"] + p["macd_signal"], 50) + 2
    begin = warm_up
    if start_ms is not None:
        while begin < n and t[begin] < start_ms:
            begin += 1

    trades, marks = [], []
    pos_state = [0] * n  # 1 while a long is open during that bar, otherwise 0
    position = None
    pending = None
    for i in range(begin, n + 1):
        s = i - 1          # the signal bar: the last closed bar
        last = i == n     # bar i is still forming, so its decisions are shown as pending
        closed_now = False
        if position and not last:
            held = i - position["index"]
            stop, target = position["stop"], position["target"]
            if held >= p["max_bars"]:
                trades.append([position["entry_ms"], position["entry"], position["stop"], t[i], o[i], "time exit", 1])
                position, closed_now = None, True
            elif l[i] <= stop:
                trades.append([position["entry_ms"], position["entry"], position["stop"], t[i], min(stop, o[i]), "stop", 1])
                position, closed_now = None, True
            elif h[i] >= target:
                trades.append([position["entry_ms"], position["entry"], position["stop"], t[i], max(target, o[i]), "target", 1])
                position, closed_now = None, True
        if position is None and not closed_now and s >= 1 and signal(s):
            if last:
                pending = {"side": 1}
            else:
                entry = o[i] + sp[i] * point   # buy at the ask
                risk = p["sl_atr"] * atr[s]
                position = {"index": i, "entry_ms": t[i], "entry": entry,
                            "stop": entry - risk, "target": entry + p["tp_atr"] * atr[s]}
        if i < n:
            pos_state[i] = 1 if position else 0

    open_trade = None
    if position:
        open_trade = {"side": 1, "entry_ms": position["entry_ms"], "entry": position["entry"],
                      "stop": position["stop"], "be": False}

    if open_trade:
        status = "Long trade open"
    elif pending:
        status = "Long signal: enters at the next hourly open"
    elif trend_ema and c[n - 1] > trend_ema[n - 1]:
        status = "Trend up: waiting for a trigger"
    else:
        status = "Price below the trend EMA: no trades"

    first = begin if full_lines else max(begin, n - LINE_BARS)
    ema_ms = t[first:n]
    lines = [{"name": "EMA %d" % p["ema_trend"], "style": "ind-1", "ms": ema_ms, "values": trend_ema[first:n]}]
    return {"trades": trades, "open": open_trade, "pending": pending, "lines": lines,
            "marks": marks, "status": status,
            "position": {"ms": t[begin:n], "value": pos_state[begin:n]}}
