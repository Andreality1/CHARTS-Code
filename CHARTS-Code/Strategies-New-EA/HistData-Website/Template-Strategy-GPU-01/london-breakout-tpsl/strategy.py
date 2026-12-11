"""London breakout (classic), ported from the public description in https://github.com/TradingTPSL/Trading-Strategies-TPSL.si
(strategies/london-breakout-classic.md and .json, MIT licence). SOURCE.md in this folder gives the rules in words, the
fill rules that the bar data needs, and every choice made in this port.

Clock: Europe/Athens, which is 2 hours ahead of UTC and 3 hours during EU summer time. Prices are dollars per ounce;
a point is 0.001 dollars. Bars are bid prices, and the spread from data["spread"] is added for buys, as in the template.
"""
from datetime import datetime, timedelta, timezone

NAME = "London breakout (classic, TPSL)"
RULES = ("Each weekday, the high and low from 03:00 to 08:00 Athens time form a range. The day is skipped when the range "
         "is under 0.3% or over 1.6% of price. At 08:00, a buy stop goes 0.20 above the range high and a sell stop 0.20 "
         "below the range low. The stop is the other side of the range, at most 0.6% of the entry. The target is 2.5 "
         "times the stop distance. The stop moves to the entry once the trade is 1.5 times the stop distance in profit. "
         "The first fill cancels the other order, one trade a day at most. Any open trade closes at 21:00 Athens time, "
         "and unfilled orders are cancelled then.")
PARAMS = {
    "range_from": 180,        # minutes after midnight, Athens clock (03:00)
    "range_to": 480,          # minutes after midnight, Athens clock (08:00): the orders go in here
    "close_at": 1260,         # minutes after midnight, Athens clock (21:00): time exit
    "entry_offset": 0.2,      # dollars beyond the range
    "min_range_pct": 0.3,     # percent of price
    "max_range_pct": 1.6,     # percent of price
    "max_stop_pct": 0.6,      # percent of the entry: the stop is at most this far away
    "target_r": 2.5,          # times the stop distance (R)
    "be_r": 1.5,              # times R in profit before the stop moves to the entry
}
PARAM_INFO = [
    {"key": "entry_offset", "label": "Order beyond the range ($)", "min": 0.0, "max": 2.0, "step": 0.05},
    {"key": "max_stop_pct", "label": "Largest stop (% of entry)", "min": 0.1, "max": 2.0, "step": 0.05},
    {"key": "target_r", "label": "Target (x R)", "min": 0.5, "max": 5.0, "step": 0.1},
    {"key": "be_r", "label": "Break-even after (x R)", "min": 0.5, "max": 4.0, "step": 0.1},
]
NEARBY = {"target_r": [1.9, 2.5, 3.1], "max_stop_pct": [0.45, 0.6, 0.75]}
LINE_BARS = 240
HOUR_MS = 3600000
DAY_MS = 86400000
MINUTE_MS = 60000


def _last_sunday_ms(year, month):
    """The last Sunday of the month at 01:00 UTC, in milliseconds (the EU daylight saving switch)."""
    day = datetime(year, month, 31, 1, tzinfo=timezone.utc)
    while day.weekday() != 6:
        day -= timedelta(days=1)
    return int(day.timestamp() * 1000)


_DST_CACHE = {}


def _athens_offset_ms(ms):
    """Athens is 2 hours ahead of UTC, and 3 hours ahead from the last Sunday of March to the last Sunday of October."""
    year = datetime.fromtimestamp(ms / 1000, timezone.utc).year
    if year not in _DST_CACHE:
        _DST_CACHE[year] = (_last_sunday_ms(year, 3), _last_sunday_ms(year, 10))
    start, end = _DST_CACHE[year]
    return 3 * HOUR_MS if start <= ms < end else 2 * HOUR_MS


def run(data, params=None, full_lines=False, start_ms=None):
    """The rules on the bars given. start_ms is accepted for compatibility and is not used."""
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)
    range_from, range_to, close_at = int(p["range_from"]), int(p["range_to"]), int(p["close_at"])
    offset_px, target_r, be_r = float(p["entry_offset"]), float(p["target_r"]), float(p["be_r"])
    min_pct, max_pct, stop_pct = float(p["min_range_pct"]), float(p["max_range_pct"]), float(p["max_stop_pct"])

    # The Athens calendar: each bar's local day, and its minute of that day.
    days = {}
    minute = [0] * n
    for i in range(n):
        local = t[i] + _athens_offset_ms(t[i])
        day = local // DAY_MS
        minute[i] = (local % DAY_MS) // MINUTE_MS
        days.setdefault(day, []).append(i)

    trades, paths_out = [], []
    pos_value = [0] * n
    ambiguous = 0
    days_traded = days_skipped = both_triggered = 0
    pos = None
    lines = []

    for day in sorted(days):
        weekday = (day + 3) % 7                  # 0 is Monday; 1 January 1970 was a Thursday
        if weekday > 4:
            continue
        idx = days[day]
        range_idx = [i for i in idx if range_from <= minute[i] < range_to]
        entry_idx = [i for i in idx if range_to <= minute[i] < close_at]
        if not range_idx or not entry_idx:
            days_skipped += 1
            continue
        hi = max(h[i] for i in range_idx)
        lo = min(l[i] for i in range_idx)
        price = o[entry_idx[0]]
        width = hi - lo
        if width < min_pct / 100.0 * price or width > max_pct / 100.0 * price:
            days_skipped += 1
            continue
        buy_level, sell_level = hi + offset_px, lo - offset_px
        stop_buy = max(lo, buy_level * (1 - stop_pct / 100.0))      # other side of the range, at most stop_pct away
        stop_sell = min(hi, sell_level * (1 + stop_pct / 100.0))
        r_buy, r_sell = buy_level - stop_buy, stop_sell - sell_level
        orders = {1: (buy_level, stop_buy, buy_level + target_r * r_buy, buy_level + be_r * r_buy),
                  -1: (sell_level, stop_sell, sell_level - target_r * r_sell, sell_level - be_r * r_sell)}
        done = False                              # one trade a day, and the first fill cancels the other order
        for i in idx:
            m = minute[i]
            if m < range_to or done and pos is None:
                continue
            if m >= close_at:
                if pos is not None:              # time exit at the 21:00 open
                    spread = sp[i] * point
                    exit_px = o[i] if pos["side"] == 1 else o[i] + spread
                    trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], exit_px, "time", pos["side"]])
                    paths_out.append({"entry_ms": pos["entry_ms"], "side": pos["side"], "entry": pos["entry"],
                                      "target": pos["target"], "initial": pos["initial"], "path": pos["path"],
                                      "closed_ms": t[i]})
                    pos = None
                break
            spread = sp[i] * point
            bid_o, ask_o = o[i], o[i] + spread
            fresh = False
            if pos is None:
                buy_hit = h[i] + spread >= buy_level  # a buy stop fills at the ask
                sell_hit = l[i] <= sell_level         # a sell stop fills at the bid
                if buy_hit or sell_hit:
                    if buy_hit and sell_hit:
                        both_triggered += 1
                        ambiguous += 1
                        side = 1 if (buy_level - bid_o) <= (bid_o - sell_level) else -1   # the nearer level first
                    else:
                        side = 1 if buy_hit else -1
                    level, stop, target, be_level = orders[side]
                    fill = max(level, ask_o) if side == 1 else min(level, bid_o)
                    pos = {"side": side, "entry_ms": t[i], "entry": fill, "initial": stop, "stop": stop,
                           "target": target, "be_level": be_level, "be": False,
                           "path": [[t[i], stop]]}
                    fresh = True
                    done = True
                    days_traded += 1
            if pos is None:
                continue
            side, stop, target = pos["side"], pos["stop"], pos["target"]
            if side == 1:
                hit_stop, hit_target = l[i] <= stop, h[i] >= target
            else:
                hit_stop, hit_target = h[i] + spread >= stop, l[i] + spread <= target
            if hit_stop and hit_target:
                ambiguous += 1                   # both touched: the stop is taken first
            if hit_stop or hit_target:
                if hit_stop:
                    exit_px, reason = (min(stop, bid_o) if side == 1 else max(stop, ask_o)), "stop"
                else:
                    exit_px, reason = (max(target, bid_o) if side == 1 else min(target, ask_o)), "target"
                trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], exit_px, reason, side])
                paths_out.append({"entry_ms": pos["entry_ms"], "side": side, "entry": pos["entry"],
                                  "target": pos["target"], "initial": pos["initial"], "path": pos["path"],
                                  "closed_ms": t[i]})
                pos = None
            elif not fresh and not pos["be"]:
                if (side == 1 and h[i] >= pos["be_level"]) or (side == -1 and l[i] + spread <= pos["be_level"]):
                    pos["stop"], pos["be"] = pos["entry"], True
                    pos["path"].append([t[i], pos["entry"]])
            if pos is not None:
                pos_value[i] = pos["side"]

    open_list = [] if pos is None else [{"side": pos["side"], "entry_ms": pos["entry_ms"], "entry": pos["entry"],
                                         "stop": pos["stop"], "initial": pos["initial"], "be": pos["be"]}]
    paths_all = paths_out + ([] if pos is None else [{"entry_ms": pos["entry_ms"], "side": pos["side"],
                                                      "entry": pos["entry"], "target": pos["target"],
                                                      "initial": pos["initial"], "path": pos["path"],
                                                      "closed_ms": None}])
    status = "Flat" if not open_list else "Open: " + ("buy" if open_list[0]["side"] > 0 else "sell")
    diagnostics = {"days_traded": days_traded, "days_skipped": days_skipped, "both_triggered": both_triggered}
    return {"trades": trades, "open": open_list[-1] if open_list else None, "open_list": open_list,
            "lines": lines, "marks": [], "status": status, "paths": paths_all,
            "position": {"ms": t, "value": pos_value}, "pending": None, "ambiguous": ambiguous,
            "diagnostics": diagnostics}
