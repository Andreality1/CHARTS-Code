"""GOLD ORB (Open Range Breakout), rebuilt in Python from the rules its author describes
(yulz008, GitHub: GOLD_ORB). The MQL5 code is not copied; these rules are a new implementation,
so they can be checked on our own MT5 history.

Rules (MT5 server time; the main test is on H1 bars, and the 15-minute and 5-minute runs use the same rules):
- Session range: the bar that starts at 01:00, the first bar after the open.
- The range grows with every later bar that breaks it, until 3 bars in a row stay inside it.
  Then the range is final.
- Once final, a closed bar that closes above the range high sends a buy, and one that
  closes below the range low sends a sell. The order is placed at the next bar's open:
  a buy at the ask (open + spread), a sell at the bid.
- At most one buy and one sell per session. A session's range is used until the next session
  start, and dropped if no session start comes within 30 hours (holidays).
- Stop, target and trailing are in dollars per ounce. The author's inputs are in points: on a
  2-digit gold symbol 400 points = $4.00, which is the main test. On XAUUSDm (3 digits, one point
  = $0.001) the same inputs would mean $0.40, which the validation tests too.
- Trailing: once a trade is $7.00 in profit, its stop follows the best price at $1.00 behind it.
- Simulated on the bars of the run. If one bar touches both the stop and the target, the stop is taken first.
  These bars are counted in the validation.

Not modelled: the virtual-trade module, the loss-streak counter, the 10% equity halt (the
validation reports the drawdown instead) and lot sizing (results are in dollars and in R,
where 1 R = the stop distance).
"""

NAME = "GOLD ORB (port)"
OWN_CHART = True  # the Live Lab page draws this strategy's history on its Days and hours tab (see app.py)
RULES = (
    "Session range from the 01:00 server hourly bar, widened by later bars until 3 bars in a row "
    "stay inside. A close above the range high buys and a close below the range low sells, at the "
    "next open. Stop $4.00, target $12.00, trailing from +$7.00 at $1.00 behind. One buy and one "
    "sell per session."
)
PARAMS = {
    "stop": 4.0, "target": 12.0, "trailing": True, "trail_start": 7.0, "trail": 1.0,
    "quiet_bars": 3, "session_hour": 1,
    "allow_long": True, "allow_short": True, "max_per_side": 1,
    "optimistic": False,  # True: on a bar that touches both levels, the best price comes first (a bound, not the rule)
}
# The values the test chart lets you change: name, range and step.
PARAM_INFO = [
    {"key": "stop", "label": "Stop ($ from entry)", "min": 0.5, "max": 15.0, "step": 0.1},
    {"key": "target", "label": "Target ($ from entry)", "min": 1.0, "max": 40.0, "step": 0.1},
    {"key": "trail_start", "label": "Trailing starts at +$", "min": 0.5, "max": 30.0, "step": 0.1},
    {"key": "trail", "label": "Trailing distance ($)", "min": 0.1, "max": 10.0, "step": 0.1},
    {"key": "quiet_bars", "label": "Quiet bars to set the range", "min": 1, "max": 6, "step": 1},
    {"key": "session_hour", "label": "Session start hour (server)", "min": 0, "max": 23, "step": 1},
]
LINE_BARS = 240  # hourly bars of indicator lines returned by default (10 days)
HOUR_MS = 3600000
DAY_MS = 24 * HOUR_MS
SESSION_WINDOW_MS = 30 * HOUR_MS


def trail_stop(pos, side, px_high, px_low, p, ms):
    """Moves the stop to follow the best price, once the trade is trail_start in profit.
    Every move is written to pos["path"] as [time, stop], so the chart can draw the steps."""
    before = pos["stop"]
    if side > 0 and px_high - pos["entry"] >= p["trail_start"]:
        pos["stop"] = max(pos["stop"], px_high - p["trail"])
    elif side < 0 and pos["entry"] - px_low >= p["trail_start"]:
        pos["stop"] = min(pos["stop"], px_low + p["trail"])
    if pos["stop"] != before:
        pos["path"].append([ms, pos["stop"]])


def path_record(pos, closed_ms):
    """One trade's stop path for the chart: its entry, target, initial stop and every stop move."""
    return {"entry_ms": pos["entry_ms"], "side": pos["side"], "entry": pos["entry"], "target": pos["target"],
            "initial": pos["initial"], "path": pos["path"], "closed_ms": closed_ms}


def run(data, params=None, full_lines=False, start_ms=None):
    """Runs the rules on the bars given. start_ms is accepted for compatibility and not used.

    data = {"point": price per point,
            "h1": {"time" (ms, server clock), "open", "high", "low", "close", "spread"}}
    The newest bar must already be left out, because it is still forming.
    Returns the closed trades as [entry_ms, entry, stop, exit_ms, exit, reason, side]
    (side 1 = buy, -1 = sell), the trades still open, the order waiting for the next open,
    indicator lines and a short status text.
    """
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)

    trades = []
    paths_out = []           # the stop path of every trade, closed or open (see path_record)
    positions = []           # trades that are open now
    pos_state = [0] * n      # 1 while a buy is open, -1 while only a sell is open, else 0
    hi_line = [None] * n     # the session range, bar by bar, for the chart
    lo_line = [None] * n
    pending = None           # side waiting for the next bar's open
    range_start = range_hi = range_lo = None
    inside = 0               # quiet bars in a row inside the range
    final = False
    taken = {1: 0, -1: 0}    # entries in the current session, per side
    ambiguous = 0            # bars that touched both the stop and the target

    for i in range(n):
        # The session bar is the bar that starts at the session hour: the 01:00 bar on H1, and the 01:00 bar
        # of a 15-minute or 5-minute run. (Before, every bar that started in that hour counted.)
        is_session = t[i] % DAY_MS == p["session_hour"] * HOUR_MS

        # 1. Enter the order sent by the previous bar's close, at this bar's open.
        if pending is not None and not is_session:
            side, pending = pending, None
            if side > 0:
                entry = o[i] + sp[i] * point                  # buy at the ask
                stop, target = entry - p["stop"], entry + p["target"]
            else:
                entry = o[i]                                  # sell at the bid
                stop, target = entry + p["stop"], entry - p["target"]
            positions.append({"side": side, "entry_ms": t[i], "entry": entry, "initial": stop,
                              "stop": stop, "target": target, "path": [[t[i], stop]]})
            taken[side] += 1
        pending = None if is_session else pending

        # 2. Check the open trades against this bar. Buys close at the bid, sells at the ask.
        still_open = []
        for pos in positions:
            side = pos["side"]
            shift = sp[i] * point if side < 0 else 0.0
            px_open, px_high, px_low = o[i] + shift, h[i] + shift, l[i] + shift
            if p["optimistic"] and p["trailing"]:
                trail_stop(pos, side, px_high, px_low, p, t[i])  # optimistic: the high came first
            hit_stop = px_low <= pos["stop"] if side > 0 else px_high >= pos["stop"]
            hit_target = px_high >= pos["target"] if side > 0 else px_low <= pos["target"]
            if hit_stop and hit_target:
                ambiguous += 1  # this bar touched both: the pessimistic test takes the stop first
            if hit_target and (p["optimistic"] or not hit_stop):
                fill = max(pos["target"], px_open) if side > 0 else min(pos["target"], px_open)
                trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], fill, "target", side])
                paths_out.append(path_record(pos, t[i]))
            elif hit_stop:
                fill = min(pos["stop"], px_open) if side > 0 else max(pos["stop"], px_open)
                reason = "trailing stop" if pos["stop"] != pos["initial"] else "stop"
                trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], fill, reason, side])
                paths_out.append(path_record(pos, t[i]))
            else:
                if p["trailing"] and not p["optimistic"]:
                    trail_stop(pos, side, px_high, px_low, p, t[i])  # pessimistic: the stop moves after the bar
                still_open.append(pos)
        positions = still_open
        sides = {pos["side"] for pos in positions}
        pos_state[i] = 1 if 1 in sides else (-1 if -1 in sides else 0)

        # 3. The session range, from this closed bar. A signal here enters at the next open.
        if range_start is not None and t[i] - range_start > SESSION_WINDOW_MS:
            range_start = range_hi = range_lo = None  # no session start in time: no range
        if is_session:
            range_start, range_hi, range_lo = t[i], h[i], l[i]
            inside, final = 0, False
            taken = {1: 0, -1: 0}
        elif range_hi is not None:
            if not final:
                if h[i] <= range_hi and l[i] >= range_lo:
                    inside += 1
                    final = inside >= p["quiet_bars"]
                else:
                    range_hi, range_lo = max(range_hi, h[i]), min(range_lo, l[i])
                    inside = 0
            elif c[i] > range_hi and p["allow_long"] and taken[1] < p["max_per_side"]:
                pending = 1
            elif c[i] < range_lo and p["allow_short"] and taken[-1] < p["max_per_side"]:
                pending = -1
        hi_line[i], lo_line[i] = range_hi, range_lo

    open_list = [{"side": pos["side"], "entry_ms": pos["entry_ms"], "entry": pos["entry"],
                  "stop": pos["stop"], "initial": pos["initial"], "be": pos["stop"] != pos["initial"]}
                 for pos in positions]
    open_trade = open_list[-1] if open_list else None

    if open_list:
        status = "Open: " + " and ".join("buy" if x["side"] > 0 else "sell" for x in open_list)
    elif pending is not None:
        status = "Signal: enters at the next hourly open"
    elif range_hi is None:
        status = "No session range yet"
    elif not final:
        status = f"Range forming: {inside} of {p['quiet_bars']} quiet bars"
    else:
        status = "Range final: waiting for a close outside it"

    first = 0 if full_lines else max(0, n - LINE_BARS)
    ms_line = [t[i] for i in range(first, n) if hi_line[i] is not None]
    lines = [
        {"name": "Session high", "style": "ind-2", "ms": ms_line,
         "values": [hi_line[i] for i in range(first, n) if hi_line[i] is not None]},
        {"name": "Session low", "style": "ind-3", "ms": ms_line,
         "values": [lo_line[i] for i in range(first, n) if lo_line[i] is not None]},
    ]
    return {"trades": trades, "open": open_trade, "open_list": open_list,
            "paths": paths_out + [path_record(pos, None) for pos in positions],
            "pending": None if pending is None else {"side": pending},
            "lines": lines, "marks": [], "status": status,
            "position": {"ms": t, "value": pos_state}, "ambiguous": ambiguous}
