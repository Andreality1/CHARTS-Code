"""Quantum XAUUSD Silver Trader (XPro by Xander, version 1.1), ported to the template's strategy contract.

The source is the MQL5 expert Quantum_XAUUSD_Silver_Trader.mq5 (MQL5 Code Base item 73622). This file keeps the gold
rules and the gold preset values of that expert. Each module of its signal is a named trigger with its own parameters.
SOURCE.md lists every input, the parts left out, and where this port differs from the expert.

Triggers, on closed bars only:
  RSI trigger           RSI distance from 50                                  (rsi_weight)
  ADX trigger           ADX trend strength                                    (adx_weight)
  average-gap trigger   fast average minus slow average, in points            (ma_weight)
  consistency trigger   |mean / standard deviation| of the last log returns   (consistency_weight)
  volatility filter     no entry while the consistency is below volatility_floor
  decision              a score above +threshold buys, below -threshold sells, at the next open
Exits:
  entry levels          stop sl_atr ATR away, target tp_atr ATR away (never closer than 0.5 ATR)
  trailing stop         once a trade is trail_activation ATR in profit, its stop follows the best price,
                        trail_base to trail_max ATR behind it, depending on the consistency
A weight of 0 switches its trigger off.

Orders, for the chart: every order that is placed (filled) is listed in `orders` with the candle of its signal
(signal_ms), the time it was placed (placed_ms: the close of that candle, with its close price placed_price), and the
time it started working (working_ms: the open of the next candle, where it fills). `pending` gives the same times for
a signal that is waiting at the last bar, and `marks` carries a marker for each placed order.
"""
import math

NAME = "Quantum XAUUSD Silver Trader (port)"
RULES = (
    "Each closed bar adds up the RSI distance from 50, the ADX strength, the gap between the 50 and 200 averages "
    "and a trend-consistency term, each with its weight. Above the threshold it buys, below minus the threshold it "
    "sells, at the next open, if the consistency is at least the floor. Stop 8 ATR away, target 0.7 ATR away. Once a "
    "trade is 1 ATR in profit its stop trails the best price. No limit on open trades."
)

PARAMS = {
    "threshold": 0.65,
    "rsi_period": 14, "rsi_weight": 2.0,
    "adx_period": 14, "adx_weight": 1.0,
    "fast_ma": 50, "slow_ma": 200, "ma_weight": 1.0,
    "consistency_period": 20, "consistency_weight": 1.0, "volatility_floor": 0.35,
    "atr_period": 14, "sl_atr": 8.0, "tp_atr": 0.7, "min_bars": 1,
    "trailing": True, "trail_base": 1.5, "trail_max": 4.0, "trail_activation": 1.0, "trail_sensitivity": 0.7,
}
PARAM_INFO = [
    {"key": "threshold", "label": "Decision threshold (score)", "min": 0.1, "max": 2.0, "step": 0.05},
    {"key": "rsi_period", "label": "RSI period (bars)", "min": 5, "max": 30, "step": 1},
    {"key": "rsi_weight", "label": "RSI weight (0 = off)", "min": 0, "max": 4, "step": 0.1},
    {"key": "adx_period", "label": "ADX period (bars)", "min": 5, "max": 30, "step": 1},
    {"key": "adx_weight", "label": "ADX weight (0 = off)", "min": 0, "max": 4, "step": 0.1},
    {"key": "fast_ma", "label": "Fast average (bars)", "min": 10, "max": 100, "step": 1},
    {"key": "slow_ma", "label": "Slow average (bars)", "min": 50, "max": 300, "step": 1},
    {"key": "ma_weight", "label": "Average gap weight (0 = off)", "min": 0, "max": 4, "step": 0.1},
    {"key": "consistency_period", "label": "Consistency window (bars)", "min": 5, "max": 60, "step": 1},
    {"key": "consistency_weight", "label": "Consistency weight (0 = off)", "min": 0, "max": 4, "step": 0.1},
    {"key": "volatility_floor", "label": "Minimum consistency to trade", "min": 0, "max": 1, "step": 0.01},
    {"key": "atr_period", "label": "ATR period (bars)", "min": 10, "max": 50, "step": 1},
    {"key": "sl_atr", "label": "Stop (ATR multiples)", "min": 1, "max": 15, "step": 0.1},
    {"key": "tp_atr", "label": "Target (ATR multiples)", "min": 0.5, "max": 5, "step": 0.1},
    {"key": "min_bars", "label": "Minimum bars between entries", "min": 0, "max": 10, "step": 1},
    {"key": "trail_base", "label": "Trailing distance, base (ATR)", "min": 0.5, "max": 5, "step": 0.1},
    {"key": "trail_max", "label": "Trailing distance, max (ATR)", "min": 1, "max": 8, "step": 0.1},
    {"key": "trail_activation", "label": "Trailing starts at profit (ATR)", "min": 0.1, "max": 5, "step": 0.1},
    {"key": "trail_sensitivity", "label": "Trailing sensitivity", "min": 0, "max": 2, "step": 0.05},
]
NEARBY = {"sl_atr": [6.0, 8.0, 10.0], "tp_atr": [0.5, 0.7, 0.9]}
OWN_CHART = True
LINE_BARS = 240

AI_WEIGHT = 0.5       # the expert starts each adaptive weight at 0.5 when it finds no weights file
STATE_AVERAGE = 0.25  # the expert's random state (22.5 of 45) times its influence 0.5: the average effect


def rsi_trigger(rsi_value, p):
    """Trigger: RSI distance from 50. Positive above 50, negative below."""
    return float(p["rsi_weight"]) * AI_WEIGHT * (rsi_value - 50.0) / 50.0


def adx_trigger(adx_value, p):
    """Trigger: ADX trend strength, measured from 20."""
    return float(p["adx_weight"]) * AI_WEIGHT * (adx_value - 20.0) / 30.0


def average_gap_trigger(fast_value, slow_value, p, point):
    """Trigger: fast average minus slow average, in points. Positive while the fast average is above."""
    return float(p["ma_weight"]) * AI_WEIGHT * (fast_value - slow_value) / point


def consistency_trigger(consistency_value, p):
    """Trigger: trend consistency. Never negative."""
    return float(p["consistency_weight"]) * AI_WEIGHT * consistency_value


def consistency_filter(consistency_value, p):
    """Filter: True when the consistency is high enough to trade."""
    return consistency_value >= float(p["volatility_floor"])


def decision(score, threshold):
    """+1 to buy above the threshold, -1 to sell below minus the threshold, 0 to do nothing."""
    if score > threshold:
        return 1
    if score < -threshold:
        return -1
    return 0


def trailing_distance(consistency_value, p):
    """The trailing distance in ATR multiples: trail_base when the consistency is low, trail_max when it is high."""
    base, top = float(p["trail_base"]), float(p["trail_max"])
    return base + (top - base) * min(1.0, consistency_value * float(p["trail_sensitivity"]) + STATE_AVERAGE)


def sma_series(values, n):
    """Simple moving average of the last n values, bar by bar. None until there are n values."""
    out = [None] * len(values)
    if n < 1:
        return out
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= n:
            total -= values[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def _rsi_value(gain, loss):
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gain / loss)


def rsi_series(close, n):
    """Wilder's RSI on closes, as MetaTrader's iRSI."""
    out = [None] * len(close)
    if n < 1 or len(close) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        change = close[i] - close[i - 1]
        if change > 0:
            gain += change
        else:
            loss -= change
    gain /= n
    loss /= n
    out[n] = _rsi_value(gain, loss)
    for i in range(n + 1, len(close)):
        change = close[i] - close[i - 1]
        gain = (gain * (n - 1) + max(change, 0.0)) / n
        loss = (loss * (n - 1) + max(-change, 0.0)) / n
        out[i] = _rsi_value(gain, loss)
    return out


def atr_series(high, low, close, n):
    """Wilder's average true range, as MetaTrader's iATR."""
    count = len(close)
    out = [None] * count
    if n < 1 or count <= n:
        return out
    true_range = [high[0] - low[0]] + [
        max(high[i], close[i - 1]) - min(low[i], close[i - 1]) for i in range(1, count)]
    value = sum(true_range[1:n + 1]) / n
    out[n] = value
    for i in range(n + 1, count):
        value = (value * (n - 1) + true_range[i]) / n
        out[i] = value
    return out


def adx_series(high, low, close, n):
    """Wilder's average directional index, as the main line of MetaTrader's iADX."""
    count = len(close)
    out = [None] * count
    if n < 2 or count <= 2 * n:
        return out
    tr_sum = pdm_sum = mdm_sum = 0.0
    dx_values = []
    adx = None
    for i in range(1, count):
        up = high[i] - high[i - 1]
        down = low[i - 1] - low[i]
        pdm = up if (up > down and up > 0) else 0.0
        mdm = down if (down > up and down > 0) else 0.0
        tr = max(high[i], close[i - 1]) - min(low[i], close[i - 1])
        if i <= n:
            tr_sum += tr
            pdm_sum += pdm
            mdm_sum += mdm
            if i < n:
                continue
        else:
            tr_sum = tr_sum - tr_sum / n + tr
            pdm_sum = pdm_sum - pdm_sum / n + pdm
            mdm_sum = mdm_sum - mdm_sum / n + mdm
        pdi = 100.0 * pdm_sum / tr_sum if tr_sum else 0.0
        mdi = 100.0 * mdm_sum / tr_sum if tr_sum else 0.0
        total = pdi + mdi
        dx = 100.0 * abs(pdi - mdi) / total if total else 0.0
        dx_values.append(dx)
        if len(dx_values) == n:
            adx = sum(dx_values) / n
            out[i] = adx
        elif len(dx_values) > n:
            adx = (adx * (n - 1) + dx) / n
            out[i] = adx
    return out


def consistency_series(close, n):
    """|mean / standard deviation| of the last n log returns, bar by bar: the expert's 'chaos' measure."""
    out = [None] * len(close)
    if n < 2 or len(close) <= n:
        return out
    logs = [math.log(x) for x in close]
    returns = [0.0] + [logs[i] - logs[i - 1] for i in range(1, len(close))]
    for i in range(n, len(close)):
        window = returns[i - n + 1:i + 1]
        mean = sum(window) / n
        sd = math.sqrt(sum((r - mean) ** 2 for r in window) / n)
        out[i] = abs(mean / sd) if sd != 0 else 0.5
    return out


def _trail(pos, best_high, best_low, atr_now, consistency_now, p, point, ms):
    """The trailing stop, checked once per bar from the best price the bar reached (the expert checks every tick).
    best_high is the highest bid of the bar, best_low the lowest ask of the bar."""
    distance = trailing_distance(consistency_now, p)
    activation = float(p["trail_activation"]) * atr_now
    min_gap = 0.3 * atr_now
    if pos["side"] > 0:
        profit = best_high - pos["entry"]
        if profit < activation or profit < min_gap:
            return
        proposed = best_high - distance * atr_now
        if proposed - pos["stop"] >= 3 * point and proposed < best_high - min_gap:
            pos["stop"] = proposed
            pos["path"].append([ms, proposed])
    else:
        profit = pos["entry"] - best_low
        if profit < activation or profit < min_gap:
            return
        proposed = best_low + distance * atr_now
        if pos["stop"] - proposed >= 3 * point and proposed > best_low + min_gap:
            pos["stop"] = proposed
            pos["path"].append([ms, proposed])


def _path(pos, closed_ms):
    return {"entry_ms": pos["entry_ms"], "side": pos["side"], "entry": pos["entry"], "target": pos["target"],
            "initial": pos["initial"], "path": pos["path"], "closed_ms": closed_ms}


def _open_record(pos):
    return {"side": pos["side"], "entry_ms": pos["entry_ms"], "entry": pos["entry"], "stop": pos["stop"],
            "initial": pos["initial"], "be": pos["stop"] != pos["initial"],
            "placed_ms": pos["placed_ms"], "placed_price": pos["placed_price"]}


def run(data, params=None, full_lines=False, start_ms=None):
    """The rules on the bars given. The newest bar is already left out. start_ms is accepted for compatibility."""
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)

    fast_n = int(p["fast_ma"])
    slow_n = int(p["slow_ma"])
    if fast_n >= slow_n:                                       # the expert's correction
        slow_n = fast_n + 10
    rsi = rsi_series(c, int(p["rsi_period"]))
    adx = adx_series(h, l, c, int(p["adx_period"]))
    atr = atr_series(h, l, c, max(10, int(p["atr_period"])))  # the expert's shortest ATR period is 10
    fast = sma_series(c, fast_n)
    slow = sma_series(c, slow_n)
    consistency = consistency_series(c, int(p["consistency_period"]))

    threshold = float(p["threshold"])
    sl_atr = float(p["sl_atr"])
    tp_atr = float(p["tp_atr"])
    min_bars = int(p["min_bars"])
    trail_on = bool(p["trailing"])

    trades, paths_out, positions = [], [], []
    orders, marks = [], []              # every order that was placed (filled), and the markers for the chart
    pos_state = [0] * n                 # 1 while a buy is open, -1 while only sells are open, else 0
    pending = None                      # the signal of the last closed bar, entering at the next open
    last_entry = -10 ** 9
    ambiguous = 0

    for i in range(n):
        spread_price = sp[i] * point
        # 1. The signal of the previous closed bar enters at this bar's open, if the spacing allows.
        if pending is not None:
            side, atr_signal, s = pending["side"], pending["atr"], pending["signal_i"]
            pending = None
            if i - last_entry >= min_bars:
                target_distance = max(tp_atr, 0.5) * atr_signal
                if side > 0:
                    entry = o[i] + spread_price                # a buy pays the ask
                    stop = entry - sl_atr * atr_signal
                    target = entry + target_distance
                else:
                    entry = o[i]                               # a sell receives the bid
                    stop = entry + sl_atr * atr_signal
                    target = entry - target_distance
                positions.append({"side": side, "entry_ms": t[i], "entry": entry, "initial": stop,
                                  "stop": stop, "target": target, "path": [[t[i], stop]],
                                  "signal_ms": t[s], "placed_ms": t[i], "placed_price": c[s]})
                orders.append({"side": side, "signal_ms": t[s], "placed_ms": t[i], "placed_price": c[s],
                               "working_ms": t[i], "entry": entry, "stop": stop, "target": target})
                marks.append({"ms": t[s], "price": c[s], "style": "op-placed"})
                last_entry = i
        # 2. Open trades are checked against this bar. Buys are closed at the bid, sells at the ask.
        if positions:
            still_open = []
            for pos in positions:
                side = pos["side"]
                shift = spread_price if side < 0 else 0.0
                px_open, px_high, px_low = o[i] + shift, h[i] + shift, l[i] + shift
                hit_stop = px_low <= pos["stop"] if side > 0 else px_high >= pos["stop"]
                hit_target = px_high >= pos["target"] if side > 0 else px_low <= pos["target"]
                if hit_stop and hit_target:
                    ambiguous += 1                             # both touched: the stop is taken first
                if hit_stop:
                    fill = min(pos["stop"], px_open) if side > 0 else max(pos["stop"], px_open)
                    reason = "trailing stop" if pos["stop"] != pos["initial"] else "stop"
                    trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], fill, reason, side])
                    paths_out.append(_path(pos, t[i]))
                elif hit_target:
                    fill = max(pos["target"], px_open) if side > 0 else min(pos["target"], px_open)
                    trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], fill, "target", side])
                    paths_out.append(_path(pos, t[i]))
                else:
                    # 3. The trailing stop moves after the bar, from the best price the bar reached.
                    if trail_on and atr[i] is not None and consistency[i] is not None:
                        _trail(pos, px_high, px_low, atr[i], consistency[i], p, point, t[i])
                    still_open.append(pos)
            positions = still_open
            sides = {pos["side"] for pos in positions}
            pos_state[i] = 1 if 1 in sides else (-1 if -1 in sides else 0)
        # 4. The score of this closed bar. A buy or sell it gives enters at the next bar's open.
        if None not in (rsi[i], adx[i], atr[i], fast[i], slow[i], consistency[i]) and \
                consistency_filter(consistency[i], p):
            score = (rsi_trigger(rsi[i], p) + adx_trigger(adx[i], p)
                     + average_gap_trigger(fast[i], slow[i], p, point) + consistency_trigger(consistency[i], p))
            side = decision(score, threshold)
            if side:
                pending = {"side": side, "atr": atr[i], "signal_i": i}

    pending_out = None
    if pending is not None:
        s = pending["signal_i"]
        step = t[-1] - t[-2] if n >= 2 else 0
        pending_out = {"side": pending["side"], "signal_ms": t[s], "placed_ms": t[s] + step,
                       "placed_price": c[s], "working_ms": None, "entry": None}
        marks.append({"ms": t[s], "price": c[s], "style": "op-placed"})

    open_list = [_open_record(pos) for pos in positions]
    open_trade = open_list[-1] if open_list else None
    if open_list:
        buys = sum(1 for item in open_list if item["side"] > 0)
        status = f"Open: {buys} buy, {len(open_list) - buys} sell"
    elif pending is not None:
        status = "Signal: enters at the next open"
    else:
        status = "Flat"
    first = 0 if full_lines else max(0, n - LINE_BARS)
    lines = []
    for name, style, values in (("Fast average", "ind-2", fast), ("Slow average", "ind-3", slow)):
        keep = [i for i in range(first, n) if values[i] is not None]
        lines.append({"name": name, "style": style, "ms": [t[i] for i in keep],
                      "values": [values[i] for i in keep]})
    return {"trades": trades, "open": open_trade, "open_list": open_list, "lines": lines, "marks": marks,
            "status": status, "paths": paths_out + [_path(pos, None) for pos in positions],
            "position": {"ms": t, "value": pos_state},
            "pending": pending_out, "orders": orders, "ambiguous": ambiguous}
