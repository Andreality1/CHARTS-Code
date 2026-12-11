"""MODEL TEMPLATE. Copy this folder to start a new model, and give the copy its own name.

One model is one folder with one strategy.py. The Live Lab chart can show any model folder, and validate_model.py
checks any model folder in the same way. A model needs the names below; the rules and the values are the only parts
you change.

Read by the chart and by the validation:
  NAME        the name shown on the page and in the reports
  RULES       a short text of the rules, shown on the page
  PARAMS      the values. These are the defaults; the chart's "Values you set" box starts from them.
  PARAM_INFO  the values the chart lets you change: key, label, min, max and step
  NEARBY      optional: two values to vary for the nearby-settings check (the first is the columns of the table)
  OWN_CHART   True opens the chart on the Days and hours tab, with this model's history
  run(data, params=None, full_lines=False, start_ms=None)   the rules themselves

run() receives the bars in data["h1"]: "time" in milliseconds, "open", "high", "low", "close", and "spread" in
points, plus data["point"], the price of one point. The bars can be hourly, 15-minute or 5-minute bars, and the
newest bar has already been left out. The validation runs run() on each of them.

run() returns a dictionary with:
  trades      closed trades: [entry_ms, entry, stop, exit_ms, exit, reason, side]; side is 1 for a buy, -1 for a sell
  open_list   trades still open: dicts with side, entry_ms, entry, stop, initial and be
  open        the last item of open_list, or None
  lines       indicator lines for the chart: dicts with name, style, ms and values
  marks       [] (markers for the chart, optional)
  status      a short text, such as "Flat" or "Open: buy"
  paths       the stop path of each trade: dicts with entry_ms, side, entry, target, initial, path and closed_ms
  position    {"ms": [...], "value": [...]}: 1 while long, -1 while short, 0 while flat
  pending     None, or {"side": 1 or -1} for an order that enters at the next bar's open
  ambiguous   how many bars touched both the stop and the target (the stop is taken first)

The rules below are an example only: a moving-average crossover. Put your own rules in run() and your values in PARAMS.
"""
NAME = "Template: moving-average crossover"
RULES = ("Buy when the fast average crosses above the slow average, sell when it crosses below. The order enters at "
         "the next bar's open. Each trade has a fixed stop and target from its entry, and only one trade is open at a time.")
PARAMS = {"fast": 20, "slow": 50, "stop": 4.0, "target": 12.0}
PARAM_INFO = [
    {"key": "fast", "label": "Fast average (bars)", "min": 2, "max": 100, "step": 1},
    {"key": "slow", "label": "Slow average (bars)", "min": 5, "max": 300, "step": 1},
    {"key": "stop", "label": "Stop ($ from entry)", "min": 0.5, "max": 15.0, "step": 0.1},
    {"key": "target", "label": "Target ($ from entry)", "min": 1.0, "max": 40.0, "step": 0.1},
]
NEARBY = {"stop": [3.0, 4.0, 5.0], "target": [9.0, 12.0, 15.0]}
OWN_CHART = True
LINE_BARS = 240    # the bars of indicator lines that run() returns when full_lines is False


def average(values, length):
    """The simple moving average of the last `length` values, bar by bar. None until there are enough values."""
    out = [None] * len(values)
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= length:
            total -= values[i - length]
        if i >= length - 1:
            out[i] = total / length
    return out


def run(data, params=None, full_lines=False, start_ms=None):
    """The rules on the bars given. start_ms is accepted for compatibility and is not used by this example."""
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)
    fast = average(c, int(p["fast"]))
    slow = average(c, int(p["slow"]))
    trades, paths_out, positions = [], [], []
    position_value = [0] * n
    pending = None
    ambiguous = 0
    for i in range(n):
        # 1. An order sent after the previous bar's close enters at this bar's open.
        if pending is not None:
            side, pending = pending, None
            if side > 0:
                entry = o[i] + sp[i] * point          # a buy pays the ask
                stop, target = entry - p["stop"], entry + p["target"]
            else:
                entry = o[i]                          # a sell receives the bid
                stop, target = entry + p["stop"], entry - p["target"]
            positions.append({"side": side, "entry_ms": t[i], "entry": entry, "initial": stop, "stop": stop,
                              "target": target, "path": [[t[i], stop]]})
        # 2. The open trades are checked against this bar. Sells are checked at the ask.
        still_open = []
        for pos in positions:
            side = pos["side"]
            shift = sp[i] * point if side < 0 else 0.0
            px_open, px_high, px_low = o[i] + shift, h[i] + shift, l[i] + shift
            hit_stop = px_low <= pos["stop"] if side > 0 else px_high >= pos["stop"]
            hit_target = px_high >= pos["target"] if side > 0 else px_low <= pos["target"]
            if hit_stop and hit_target:
                ambiguous += 1                        # both touched: the stop is taken first
            if hit_stop:
                fill = min(pos["stop"], px_open) if side > 0 else max(pos["stop"], px_open)
                reason = "stop"
            elif hit_target:
                fill = max(pos["target"], px_open) if side > 0 else min(pos["target"], px_open)
                reason = "target"
            else:
                still_open.append(pos)
                continue
            trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], fill, reason, side])
            paths_out.append({"entry_ms": pos["entry_ms"], "side": side, "entry": pos["entry"],
                              "target": pos["target"], "initial": pos["initial"], "path": pos["path"],
                              "closed_ms": t[i]})
        positions = still_open
        # 3. A crossover on this bar's close sends an order for the next bar's open, when no trade is open.
        if not positions and i > 0 and None not in (fast[i - 1], slow[i - 1], fast[i], slow[i]):
            if fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]:
                pending = 1
            elif fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]:
                pending = -1
        position_value[i] = positions[0]["side"] if positions else 0

    open_list = [{"side": pos["side"], "entry_ms": pos["entry_ms"], "entry": pos["entry"], "stop": pos["stop"],
                  "initial": pos["initial"], "be": pos["stop"] != pos["initial"]} for pos in positions]
    paths_all = paths_out + [{"entry_ms": pos["entry_ms"], "side": pos["side"], "entry": pos["entry"],
                              "target": pos["target"], "initial": pos["initial"], "path": pos["path"],
                              "closed_ms": None} for pos in positions]
    if pending is not None:
        status = "Signal: enters at the next open"
    elif open_list:
        status = "Open: " + ("buy" if open_list[0]["side"] > 0 else "sell")
    else:
        status = "Flat"
    first = 0 if full_lines else max(0, n - LINE_BARS)
    lines = []
    for name, style, values in (("Fast average", "ind-2", fast), ("Slow average", "ind-3", slow)):
        keep = [i for i in range(first, n) if values[i] is not None]
        lines.append({"name": name, "style": style, "ms": [t[i] for i in keep], "values": [values[i] for i in keep]})
    return {"trades": trades, "open": open_list[-1] if open_list else None, "open_list": open_list,
            "lines": lines, "marks": [], "status": status, "paths": paths_all,
            "position": {"ms": t, "value": position_value},
            "pending": None if pending is None else {"side": pending}, "ambiguous": ambiguous}
