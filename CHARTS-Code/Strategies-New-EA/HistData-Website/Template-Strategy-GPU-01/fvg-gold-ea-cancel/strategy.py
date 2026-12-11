"""FvgGold v2.01, ported from the MQL5 expert in https://github.com/foeed/FvgGold-EA (FvgGold.mq5, MIT licence).
SOURCE.md in this folder gives the source, the rules in words, and every difference from the expert.

The bars given to run() play the part of the expert's execution timeframe (FVGTimeframe), so the H1, M15 and M5 runs
each use their own bars. The higher timeframe that the expert uses for its trend (H1 EMA 50 and EMA 200) is built from
the same bars, one close per clock hour, and only hours that have finished are used.

Units: prices are dollars per ounce. A point is 0.001 dollars (data["point"]); the expert's "points" are converted with
it. A position is one ounce, which is the expert's 0.01 lot on gold.
"""
NAME = "FvgGold v2.01 with stale orders cancelled (our variant, not the published expert)"
RULES = ("A fair value gap (three bars with a gap between the first and the third) is scored from 0 to 100: gap size "
         "against the ATR, the body of the middle bar, agreement with the H1 trend (EMA 50 against EMA 200), freshness, "
         "and discount or premium against the H1 EMA 50. An order block of the same direction that overlaps the gap, or "
         "lies within 0.20 of it, adds 20. A gap scoring 50 or more, in the direction of the trend, gets one buy or sell "
         "limit at its middle buffer. The stop is 3.00 beyond the far edge and the target is 1.5 times the stop. Orders "
         "go in only from 07:00 to 10:00 and from 12:00 to 21:00 UTC. One order or trade at a time. The stop moves to "
         "break-even after half an ATR of profit. No new orders after a loss of $5 in the UTC day. Variant: an order that is still waiting is cancelled once its gap is more than 20 bars old. The published expert never cancels a waiting order.")
PARAMS = {
    "fvg_buffer": 3.0,         # dollars beyond the gap edge for the stop; the entry is half of it inside the gap
    "rr": 1.5,                 # target as a multiple of the stop distance
    "min_score": 50.0,         # 0 to 100
    "min_gap": 25,             # points: the smallest gap
    "max_age": 20,             # bars
    "min_age": 2,              # bars
    "w_gap": 30.0,             # score weight: gap size against the ATR
    "w_disp": 30.0,            # score weight: body of the middle bar
    "w_htf": 20.0,             # score weight: agreement with the H1 trend
    "w_fresh": 10.0,           # score weight: freshness
    "w_pd": 10.0,              # score weight: discount for buys, premium for sells
    "use_ob": True,            # order block bonus on or off
    "ob_atr": 1.5,             # an impulse candle's body must be this many ATR
    "ob_lookback": 50,         # bars
    "ob_min": 10,              # points
    "ob_bonus": 20.0,          # score added for an order block nearby
    "ob_dist": 200,            # points
    "ema_fast": 50,            # H1 bars
    "ema_slow": 200,           # H1 bars
    "daily_loss": 5.0,         # dollars per ounce in one UTC day; 0 is off
    "be_atr": 0.5,             # break-even after this many ATR of profit
    "use_killzone": True,
    "cancel_stale": True,      # variant: a waiting order is cancelled once its gap is older than max_age bars
}
PARAM_INFO = [
    {"key": "fvg_buffer", "label": "Buffer beyond the gap ($)", "min": 0.5, "max": 10.0, "step": 0.1},
    {"key": "rr", "label": "Target (x stop)", "min": 0.5, "max": 4.0, "step": 0.1},
    {"key": "min_score", "label": "Minimum score (0 to 100)", "min": 0.0, "max": 100.0, "step": 1.0},
    {"key": "be_atr", "label": "Break-even after (x ATR)", "min": 0.1, "max": 2.0, "step": 0.1},
    {"key": "daily_loss", "label": "Daily loss limit ($)", "min": 0.0, "max": 50.0, "step": 0.5},
]
NEARBY = {"fvg_buffer": [2.3, 3.0, 3.8], "rr": [1.1, 1.5, 1.9]}
LINE_BARS = 240
HOUR_MS = 3600000
DAY_MS = 86400000
ATR_PERIOD = 14
KZ_LONDON = (7, 10)        # UTC hours, start included, end excluded
KZ_OVERLAP = (12, 16)
KZ_NY_END = 21


def _ema(values, length):
    """Exponential average after each value, seeded with the first value."""
    out, alpha, value = [], 2.0 / (length + 1), None
    for v in values:
        value = v if value is None else value + alpha * (v - value)
        out.append(value)
    return out


def _atr(h, l, c, length):
    """Wilder's average true range after each bar. It is 0 until there are enough bars."""
    out, total, atr = [], 0.0, 0.0
    for i in range(len(c)):
        tr = h[0] - l[0] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i < length:
            total += tr
            if i == length - 1:
                atr = total / length
        else:
            atr = (atr * (length - 1) + tr) / length
        out.append(atr)
    return out


def _ob_confluence(obs, side, top, bot, max_dist):
    """True when a live order block of the same side overlaps the gap or lies within max_dist of it."""
    for _, kind, ob_top, ob_bot in obs:
        if kind != side:
            continue
        if top >= ob_bot and bot <= ob_top:
            return True
        dist = bot - ob_top if side == 1 else ob_bot - top
        if 0 <= dist <= max_dist:
            return True
    return False


def run(data, params=None, full_lines=False, start_ms=None):
    """The expert's rules on the bars given. start_ms is accepted for compatibility and is not used."""
    p = dict(PARAMS, **(params or {}))
    point = data["point"]
    t, o, h, l, c, sp = (data["h1"][k] for k in ("time", "open", "high", "low", "close", "spread"))
    n = len(c)
    buf, rr, min_score = float(p["fvg_buffer"]), float(p["rr"]), float(p["min_score"])
    min_gap, max_age, min_age = float(p["min_gap"]) * point, int(p["max_age"]), int(p["min_age"])
    w_gap, w_disp, w_htf = float(p["w_gap"]), float(p["w_disp"]), float(p["w_htf"])
    w_fresh, w_pd = float(p["w_fresh"]), float(p["w_pd"])
    use_ob, ob_bonus, ob_atr = bool(p["use_ob"]), float(p["ob_bonus"]), float(p["ob_atr"])
    ob_min, ob_dist, ob_lb = float(p["ob_min"]) * point, float(p["ob_dist"]) * point, int(p["ob_lookback"])
    daily_loss, be_atr, use_kz = float(p["daily_loss"]), float(p["be_atr"]), bool(p["use_killzone"])
    ema_f_len, ema_s_len = int(p["ema_fast"]), int(p["ema_slow"])
    cancel_stale = bool(p["cancel_stale"])
    period = min(d for d in (t[i + 1] - t[i] for i in range(n - 1)) if d > 0)   # milliseconds per bar

    hk = [ms // HOUR_MS for ms in t]
    dk = [ms // DAY_MS for ms in t]

    # The higher timeframe: one close per clock hour, from the bars given.
    h1_key, h1_close = [], []
    for k, close in zip(hk, c):
        if h1_key and h1_key[-1] == k:
            h1_close[-1] = close
        else:
            h1_key.append(k)
            h1_close.append(close)
    ema_f_h1, ema_s_h1 = _ema(h1_close, ema_f_len), _ema(h1_close, ema_s_len)
    ema_f, ema_s, bias, ncomp = [0.0] * n, [0.0] * n, [0] * n, [0] * n
    j = -1                                   # the last H1 bar that has finished
    for i in range(n):
        while j + 1 < len(h1_key) and h1_key[j + 1] < hk[i]:
            j += 1
        ncomp[i] = j + 1
        if j >= 0:
            ema_f[i], ema_s[i] = ema_f_h1[j], ema_s_h1[j]
            bias[i] = (ema_f_h1[j] > ema_s_h1[j]) - (ema_f_h1[j] < ema_s_h1[j])

    atr_now = _atr(h, l, c, ATR_PERIOD)
    atr_prev = [0.0] + atr_now[:-1]          # the ATR the expert reads at each bar's open
    body = [abs(c[i] - o[i]) for i in range(n)]
    disp = [body[i] / (h[i] - l[i]) if h[i] > l[i] else 0.0 for i in range(n)]
    gap_kind, gap_top, gap_bot = [0] * n, [0.0] * n, [0.0] * n
    for m in range(1, n - 1):                # m is the middle bar; the first bar is m - 1, the third is m + 1
        if l[m + 1] > h[m - 1]:
            gap_kind[m], gap_top[m], gap_bot[m] = 1, l[m + 1], h[m - 1]
        elif h[m + 1] < l[m - 1]:
            gap_kind[m], gap_top[m], gap_bot[m] = -1, l[m - 1], h[m + 1]
    ob_kind, ob_top, ob_bot = [0] * n, [0.0] * n, [0.0] * n   # x is the impulse candle; x - 1 is the candle before
    for x in range(1, n):
        y = x - 1
        if c[x] > o[x] and c[y] < o[y]:
            ob_kind[x] = 1
        elif c[x] < o[x] and c[y] > o[y]:
            ob_kind[x] = -1
        else:
            continue
        ob_top[x], ob_bot[x] = max(o[y], c[y]), min(o[y], c[y])

    start = max(next((i for i in range(n) if ncomp[i] >= ema_s_len), n), ob_lb + 6, max_age + 3, ATR_PERIOD + 6)

    def killzone(hour):
        if not use_kz:
            return True
        london = KZ_LONDON[0] <= hour < KZ_LONDON[1]
        overlap = KZ_OVERLAP[0] <= hour < KZ_OVERLAP[1]
        new_york = KZ_OVERLAP[0] <= hour < KZ_NY_END
        return london or overlap or new_york

    zones, zone_mids = [], set()   # zone: [middle bar, side, top, bottom, middle price, score, placed]
    obs, ob_ids = [], set()        # order block: [candle before, side, top, bottom]
    pending = None                 # the limit order waiting: side, entry, stop, target
    pos = None                     # the open trade
    trades, paths_out = [], []
    realized = {}                  # dollars per ounce closed in each UTC day
    ambiguous = 0
    pos_value = [0] * n
    zones_listed = orders = fills = cancelled = 0
    order_log = []                 # diagnostics: [bar time, side, entry, stop, target] of each order placed

    for i in range(n):
        spread = sp[i] * point
        bid, ask = o[i], o[i] + spread         # the bid and the ask when this bar opens
        day = dk[i]
        limit_hit = daily_loss > 0 and realized.get(day, 0.0) <= -daily_loss
        atr = atr_prev[i]
        active = i >= start and not limit_hit  # the expert's detection and orders run on these ticks only

        if active:
            # Order blocks: the impulse candles in the window, then drop the old and the mitigated ones.
            for x in range(i - 2, max(i - ob_lb - 4, 1) - 1, -1):
                kind = ob_kind[x]
                if not kind or body[x] < atr * ob_atr or ob_top[x] - ob_bot[x] < ob_min or (x - 1) in ob_ids:
                    continue
                obs.append([x - 1, kind, ob_top[x], ob_bot[x]])
                ob_ids.add(x - 1)
            oldest = t[i] - ob_lb * period
            kept = []
            for ob in obs:
                y, kind, top, bot = ob
                if t[y] < oldest or (kind == 1 and bid < bot) or (kind == -1 and ask > top):
                    ob_ids.discard(y)
                else:
                    kept.append(ob)
            obs = kept

            # Fair value gaps: each middle bar that is 2 to max_age bars old and not yet listed, then the pruning.
            if atr > 0:
                for m in range(i - min_age, max(i - max_age, 1) - 1, -1):
                    kind = gap_kind[m]
                    if not kind or m in zone_mids or gap_top[m] - gap_bot[m] < min_gap:
                        continue
                    gap = gap_top[m] - gap_bot[m]
                    age = i - m
                    score = (min(gap / atr, 1.0) * w_gap + disp[m] * w_disp + (w_htf if kind == bias[i] else 0.0)
                             + (1.0 - age / max_age) * w_fresh)
                    if ema_f[i] > 0 and ((kind == 1 and bid < ema_f[i]) or (kind == -1 and bid > ema_f[i])):
                        score += w_pd
                    score = round(score, 1)
                    if score + (ob_bonus if use_ob else 0.0) < min_score:
                        continue
                    if use_ob and _ob_confluence(obs, kind, gap_top[m], gap_bot[m], ob_dist):
                        score += ob_bonus
                    if score >= min_score:
                        zones.append([m, kind, gap_top[m], gap_bot[m], (gap_top[m] + gap_bot[m]) / 2, score, False])
                        zone_mids.add(m)
                        zones_listed += 1
            oldest = t[i] - max_age * period
            kept = []
            for zone in zones:
                m, kind, top, bot, mid, score, placed = zone
                if t[m] < oldest or (kind == 1 and bid < mid) or (kind == -1 and ask > mid):
                    zone_mids.discard(m)
                else:
                    kept.append(zone)
            zones = kept

            # Orders: one at a time, in the trend's direction, from the first listed gap that the price allows.
            side_trend = bias[i]
            if side_trend and pending is None and pos is None and killzone((hk[i]) % 24):
                for zone in zones:
                    m, kind, top, bot, mid, score, placed = zone
                    if placed or kind != side_trend or score < min_score:
                        continue
                    if kind == 1:
                        entry = bot + buf * 0.5
                        stop = bot - buf
                        if ask - entry < spread:
                            continue
                        target = entry + (entry - stop) * rr
                    else:
                        entry = top - buf * 0.5
                        stop = top + buf
                        if entry - bid < spread:
                            continue
                        target = entry - (stop - entry) * rr
                    zone[6] = True
                    pending = {"side": kind, "entry": entry, "stop": stop, "target": target, "mid": m}
                    order_log.append([t[i], kind, entry, stop, target])
                    orders += 1
                    break

        # The price path through this bar. A limit order fills when the price reaches it.
        fresh = False
        if pending is not None and cancel_stale and i - pending["mid"] > max_age:
            pending = None                 # variant only: the gap that made the order is older than its lifetime
            cancelled += 1
        if pending is not None:
            side, entry = pending["side"], pending["entry"]
            if (side == 1 and l[i] + spread <= entry) or (side == -1 and h[i] >= entry):
                fill = min(entry, ask) if side == 1 else max(entry, bid)
                pos = {"side": side, "entry_ms": t[i], "entry": fill, "initial": pending["stop"],
                       "stop": pending["stop"], "target": pending["target"], "be": False,
                       "path": [[t[i], pending["stop"]]]}
                pending = None
                fresh = True
                fills += 1
        if pos is not None:
            side, stop, target = pos["side"], pos["stop"], pos["target"]
            if side == 1:
                hit_stop, hit_target = l[i] <= stop, h[i] >= target
            else:
                hit_stop, hit_target = h[i] + spread >= stop, l[i] + spread <= target
            if hit_stop and hit_target:
                ambiguous += 1                 # both touched: the stop is taken first
            if fresh:
                hit_target = False             # the bar that fills the order cannot also take the target
            if hit_stop or hit_target:
                if hit_stop:
                    exit_px, reason = (min(stop, bid) if side == 1 else max(stop, ask)), "stop"
                else:
                    exit_px, reason = (max(target, bid) if side == 1 else min(target, ask)), "target"
                trades.append([pos["entry_ms"], pos["entry"], pos["initial"], t[i], exit_px, reason, side])
                paths_out.append({"entry_ms": pos["entry_ms"], "side": side, "entry": pos["entry"],
                                  "target": pos["target"], "initial": pos["initial"], "path": pos["path"],
                                  "closed_ms": t[i]})
                realized[day] = realized.get(day, 0.0) + side * (exit_px - pos["entry"])
                pos = None
            elif not fresh:
                trigger = be_atr * atr         # break-even: the stop goes to the entry plus two points
                if side == 1 and h[i] - pos["entry"] >= trigger and stop < pos["entry"]:
                    pos["stop"], pos["be"] = pos["entry"] + 2 * point, True
                    pos["path"].append([t[i], pos["stop"]])
                elif side == -1 and pos["entry"] - (l[i] + spread) >= trigger and stop > pos["entry"]:
                    pos["stop"], pos["be"] = pos["entry"] - 2 * point, True
                    pos["path"].append([t[i], pos["stop"]])
            pos_value[i] = pos["side"] if pos is not None else 0

        # Intrabar mitigation: a gap or block is used up once the price has crossed its middle or its edge.
        if active:
            if zones:
                kept = []
                for zone in zones:
                    if (zone[1] == 1 and l[i] < zone[4]) or (zone[1] == -1 and h[i] + spread > zone[4]):
                        zone_mids.discard(zone[0])
                    else:
                        kept.append(zone)
                zones = kept
            if obs:
                kept = []
                for ob in obs:
                    if (ob[1] == 1 and l[i] < ob[3]) or (ob[1] == -1 and h[i] + spread > ob[2]):
                        ob_ids.discard(ob[0])
                    else:
                        kept.append(ob)
                obs = kept

    open_list = [] if pos is None else [{"side": pos["side"], "entry_ms": pos["entry_ms"], "entry": pos["entry"],
                                         "stop": pos["stop"], "initial": pos["initial"], "be": pos["be"]}]
    paths_all = paths_out + ([] if pos is None else [{"entry_ms": pos["entry_ms"], "side": pos["side"],
                                                      "entry": pos["entry"], "target": pos["target"],
                                                      "initial": pos["initial"], "path": pos["path"],
                                                      "closed_ms": None}])
    if pending is not None:
        status = "Limit " + ("buy" if pending["side"] > 0 else "sell") + " waiting at " + f"{pending['entry']:.2f}"
    elif open_list:
        status = "Open: " + ("buy" if open_list[0]["side"] > 0 else "sell")
    else:
        status = "Flat"
    first = 0 if full_lines else max(0, n - LINE_BARS)
    lines = []
    for name, style, values in (("H1 EMA 50", "ind-2", ema_f), ("H1 EMA 200", "ind-3", ema_s)):
        keep = [i for i in range(first, n) if ncomp[i] > 0]
        lines.append({"name": name, "style": style, "ms": [t[i] for i in keep], "values": [values[i] for i in keep]})
    diagnostics = {"zones_listed": zones_listed, "orders_placed": orders, "orders_filled": fills,
                   "orders_cancelled": cancelled, "order_log": order_log,
                   "waiting_order": None if pending is None else [pending["side"], pending["entry"]]}
    return {"trades": trades, "open": open_list[-1] if open_list else None, "open_list": open_list,
            "lines": lines, "marks": [], "status": status, "paths": paths_all,
            "position": {"ms": t, "value": pos_value}, "pending": None, "ambiguous": ambiguous,
            "diagnostics": diagnostics}
