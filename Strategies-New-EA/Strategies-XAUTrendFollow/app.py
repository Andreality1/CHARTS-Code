"""Live Lab: XAUUSD ticks from MT5, drawn as a live chart.

It attaches to the signed-in MT5 terminal, loads every tick of the last HISTORY_DAYS days,
then asks MT5 for new ticks every POLL_SECONDS and streams them to the page as they come.
The ticks are kept in memory only; nothing is saved except styles.json (your shape styles).
Read only: it never trades.
"""

import importlib.util
from bisect import bisect_left, bisect_right
import json
import os
import queue
import re
import struct
import sys
import threading
import time
from array import array
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("LIVE_LAB_PORT", "8785"))  # the bat file picks a free port; 8775 and 8781 belong to other projects
HOST_NAME = "live-lab.localhost"
SYMBOLS = ("XAUUSDm", "XAUUSD247m")
STATUS_SECONDS = 1

# Shape styles you set on the page: colour, opacity, thickness, fill, shown or hidden.
STYLES_PATH = HERE / "styles.json"
STYLES_LOCK = threading.Lock()
STYLE_NAME = re.compile(r"^[a-z0-9-]{1,40}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_STYLES = 100


def validation_text():
    """The text of validation-results.txt in the strategy folder, or None if the folder has no such file yet."""
    if STRATEGY_DIR is None:
        return None
    path = Path(STRATEGY_DIR) / "validation-results.txt"
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def number(value, low, high):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def clean_styles(data):
    """Return the styles if every one is valid, otherwise raise ValueError."""
    if not isinstance(data, dict) or len(data) > MAX_STYLES:
        raise ValueError("Bad styles.")
    clean = {}
    for name, style in data.items():
        if not STYLE_NAME.match(str(name)) or not isinstance(style, dict):
            raise ValueError(f"Bad style {name}.")
        if not (
            isinstance(style.get("color"), str) and COLOR.match(style["color"])
            and number(style.get("opacity"), 0, 1)
            and number(style.get("width"), 0.5, 40)
            and number(style.get("fill"), 0, 1)
            and isinstance(style.get("visible"), bool)
        ):
            raise ValueError(f"Bad values for style {name}.")
        clean[name] = {key: style[key] for key in ("color", "opacity", "width", "fill", "visible")}
    return clean


def load_styles():
    try:
        data = json.loads(STYLES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    styles = {}
    for name, style in (data.items() if isinstance(data, dict) else ()):
        try:
            styles.update(clean_styles({name: style}))
        except ValueError:
            pass
    return styles


def save_styles(changes):
    changes = clean_styles(changes)
    with STYLES_LOCK:
        styles = load_styles()
        styles.update(changes)
        if len(styles) > MAX_STYLES:
            raise ValueError("Too many styles.")
        temporary = STYLES_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(styles, indent=2) + "\n", encoding="utf-8")
        temporary.replace(STYLES_PATH)
    return styles


# History loaded when the app starts (or the symbol changes), then live ticks on top.
HISTORY_DAYS = 7
POLL_SECONDS = 0.25          # how often MT5 is asked for new ticks
MAX_POLL_TICKS = 100_000     # the most ticks taken in one request; the rest come on the next one


def new_ticks(found, last, same):
    """The ticks in `found` that were not taken yet, as (times, bids, last, same).

    `last` is the newest millisecond already taken and `same` how many MT5 ticks at that
    millisecond were taken: MT5 works in whole seconds, so each request sends some ticks again.
    Ticks without a bid or ask are skipped but still counted, so they are not taken twice.
    """
    times, bids = [], []
    skip, newest, count = same, last, same
    for msc, bid, ask in zip(found["time_msc"].tolist(), found["bid"].tolist(), found["ask"].tolist()):
        if msc < last:
            continue
        if msc == last and skip:
            skip -= 1
            continue
        if msc == newest:
            count += 1
        else:
            newest, count = msc, 1
        if bid > 0 and ask > 0:
            times.append(float(msc))
            bids.append(round(float(bid), 5))
    return times, bids, newest, count


# ---------------------------------------------------------------------------
# Strategy test. The strategy folder given with --strategy holds strategy.py (NAME, RULES and run(data)).
# The reader thread runs it on closed hourly bars and this page shows the result.
# Simulated only: nothing here sends an order to MT5.
# ---------------------------------------------------------------------------
OPS_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # trades are counted from here
OPS_D1_FROM = datetime(2019, 1, 1, tzinfo=timezone.utc)  # daily history, for indicators that need it
OPS_SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
OPS_REFRESH_SECONDS = 60
OPS_SHOW_MS = 10 * 24 * 3600 * 1000  # the indicator lines the page draws: the last 10 days
STRATEGY_DIR = None  # the strategy folder, set by main()
FORWARD_FILE = "forward_test.json"  # when the forward test started, kept in the strategy folder
FORWARD_WEEKS = 4  # the forward test runs for at least this many weeks...
FORWARD_TRADES = 20  # ...and at least this many trades before it is judged
CACHE_SIZE = 12  # test results kept, so going back to a value already run is instant


def load_strategy(folder):
    """Loads strategy.py from the strategy folder. It must define NAME, RULES and run(data)."""
    path = Path(folder) / "strategy.py"
    if not path.exists():
        raise SystemExit(f"There is no strategy.py in {folder}")
    spec = importlib.util.spec_from_file_location("strategy", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("NAME", "RULES", "run"):
        if not hasattr(module, name):
            raise SystemExit(f"{path} does not define {name}")
    return module


def with_open(trades, data, open_trade):
    """The closed trades, plus the open trade valued at the newest closed bar's close."""
    if not open_trade:
        return list(trades)
    return list(trades) + [[open_trade["entry_ms"], open_trade["entry"], open_trade["stop"],
                            data["h1"]["time"][-1], data["h1"]["close"][-1], "open at last price",
                            open_trade["side"]]]


def ops_stats(trades):
    pnl = [t[6] * (t[4] - t[1]) for t in trades]  # side x (exit - entry), in price points
    wins = sum(1 for p in pnl if p > 0)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p <= 0)
    return {
        "trades": len(trades),
        "win_rate": round(100 * wins / len(trades), 1) if trades else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "net": round(sum(pnl), 2),
    }


def floating_drop_detail(data, trades, open_trade, start_ms=0, end_ms=None):
    """The largest fall of the account from a high point, with the open trade valued at every bar's close.
    Only the bars from start_ms to end_ms count; end_ms None means the newest bar.
    Returns the fall in points, and the high bar (from_ms) and the low bar (to_ms) of that fall."""
    t, c = data["h1"]["time"], data["h1"]["close"]
    spans = [[tr[0], tr[3], tr[1], tr[6], tr[6] * (tr[4] - tr[1])] for tr in trades]
    if open_trade:
        spans.append([open_trade["entry_ms"], None, open_trade["entry"], open_trade["side"], 0.0])
    realized, worst = 0.0, 0.0
    peak, peak_at = None, None  # the highest equity since start_ms, and the bar it was reached
    fall_from, fall_to = None, None
    idx = 0
    for k in range(len(t)):
        if end_ms is not None and t[k] > end_ms:
            break
        while idx < len(spans) and spans[idx][1] is not None and spans[idx][1] <= t[k]:
            realized += spans[idx][4]
            idx += 1
        floating = 0.0
        if idx < len(spans) and spans[idx][0] <= t[k]:
            floating = spans[idx][3] * (c[k] - spans[idx][2])
        equity = realized + floating
        if t[k] < start_ms:
            continue
        if peak is None or equity > peak:
            peak, peak_at = equity, t[k]
        if equity - peak < worst:
            worst, fall_from, fall_to = equity - peak, peak_at, t[k]
    return {"points": worst, "from_ms": fall_from, "to_ms": fall_to}


def floating_drop(data, trades, open_trade, start_ms=0, end_ms=None):
    """The largest fall of the account from a high point, in points (see floating_drop_detail)."""
    return floating_drop_detail(data, trades, open_trade, start_ms, end_ms)["points"]


def forward_start_ms(last_ms):
    """When the forward test started. last_ms is the open time of the first hourly bar not yet closed.
    Kept in forward_test.json in the strategy folder and written once; a damaged file is reported, never rewritten."""
    if STRATEGY_DIR is None:
        return None
    path = Path(STRATEGY_DIR) / FORWARD_FILE
    if path.exists():
        try:
            return int(json.loads(path.read_text(encoding="utf-8"))["start_ms"])
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError(f"{FORWARD_FILE} in the strategy folder cannot be read. "
                             "Fix it or delete it to start a new forward test.") from None
    started = datetime.fromtimestamp(last_ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    path.write_text(json.dumps({"start_ms": int(last_ms), "started": started,
                                "note": "Forward test: the rules run on live MT5 bars from this time. No orders are sent. Delete this file to start a new forward test."}, indent=2) + "\n", encoding="utf-8")
    return int(last_ms)


class LiveFeed:
    """Every tick of the last HISTORY_DAYS days for one symbol, kept up to date while the app runs."""

    def __init__(self, mt5, symbol=SYMBOLS[0]):
        self.mt5 = mt5
        self.symbol = symbol
        self.lock = threading.Lock()
        self.listeners = set()
        self.cache = {}  # test results by settings and newest bar
        self.connected = False
        self.next_status = 0
        self.loaded = threading.Event()
        self.needs_load = True
        self.times = array("d")  # milliseconds since 1970 (MT5 tick time), oldest first
        self.bids = array("d")
        self.last_msc = 0        # newest tick taken, and how many MT5 ticks at that millisecond
        self.same_msc = 0
        self.ops = None  # the strategy operations, refreshed by the reader thread
        self.next_ops = 0
        self.strategy = None  # the strategy module, set by main()
        self.bars = None  # the history the strategy last ran on, for the test chart
        self.runs = {}    # the last test runs by cache key: closed trades, open trade and bars, for the period stats
        self.last_key = None  # the cache key of the test run the page is showing

    def _publish(self, message):
        for listener in list(self.listeners):
            try:
                listener.put_nowait(message)
            except queue.Full:
                self.listeners.discard(listener)  # that page fell behind; it reloads on reconnect

    def add_listener(self):
        listener = queue.Queue(maxsize=2000)
        with self.lock:
            if self.loaded.is_set():
                listener.put({"type": "snapshot", "symbol": self.symbol, "count": len(self.times)})
            self.listeners.add(listener)
        return listener

    def remove_listener(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def set_symbol(self, symbol):
        if symbol not in SYMBOLS:
            raise ValueError("Unknown symbol.")
        if not self.mt5.symbol_select(symbol, True):
            raise ValueError(f"MT5 doesn't have {symbol}.")
        with self.lock:
            if symbol == self.symbol:
                return
            self.symbol = symbol
            self.loaded.clear()
            self.times, self.bids = array("d"), array("d")
            self.last_msc = self.same_msc = 0
            self.needs_load = True
            self._publish({"type": "reset", "symbol": symbol})

    def load_history(self):
        """Read every tick of the last HISTORY_DAYS days from MT5, one day at a time."""
        with self.lock:
            symbol = self.symbol
        start = datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS)
        end = datetime.now(timezone.utc) + timedelta(days=1)  # the broker's clock can run ahead of UTC
        start_msc = start.timestamp() * 1000
        times, bids, last, same = array("d"), array("d"), 0, 0
        day = start
        while day < end:
            stop = min(day + timedelta(days=1), end)
            found = self.mt5.copy_ticks_range(symbol, day, stop, self.mt5.COPY_TICKS_ALL)
            if found is not None and len(found):
                new_times, new_bids, last, same = new_ticks(found, last, same)
                for msc, bid in zip(new_times, new_bids):
                    if msc >= start_msc:
                        times.append(msc)
                        bids.append(bid)
            day = stop
        with self.lock:
            if symbol != self.symbol:
                return  # the symbol changed while loading; the loop loads the new one
            self.times, self.bids = times, bids
            self.last_msc, self.same_msc = last, same
            self.loaded.set()
            self._publish({"type": "snapshot", "symbol": symbol, "count": len(times)})

    def poll(self):
        """Take the ticks MT5 has received since the last one taken and send them to the pages."""
        with self.lock:
            if not self.loaded.is_set():
                return
            symbol, last, same = self.symbol, self.last_msc, self.same_msc
        since = (datetime.fromtimestamp(last // 1000, timezone.utc) if last
                 else datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS))
        found = self.mt5.copy_ticks_from(symbol, since, MAX_POLL_TICKS, self.mt5.COPY_TICKS_ALL)
        if found is None or not len(found):
            return
        times, bids, last, same = new_ticks(found, last, same)
        with self.lock:
            if symbol != self.symbol or not self.loaded.is_set():
                return  # the symbol changed meanwhile
            self.last_msc, self.same_msc = last, same
            if not times:
                return
            start = len(self.times)
            self.times.extend(times)
            self.bids.extend(bids)
            self._publish({"type": "ticks", "symbol": symbol, "start": start, "times": times, "bids": bids})

    def week_bytes(self, symbol):
        """All ticks so far as: 8 bytes tick count, then every time (float64), then every bid (float64)."""
        with self.lock:
            if symbol != self.symbol or not self.loaded.is_set():
                return None
            return struct.pack("<Q", len(self.times)) + self.times.tobytes() + self.bids.tobytes()

    def status(self):
        info = self.mt5.terminal_info()
        if info is None:
            self.mt5.initialize()
            info = self.mt5.terminal_info()
        self.connected = bool(info and info.connected)
        with self.lock:
            self._publish({
                "type": "status", "symbol": self.symbol, "connected": self.connected,
                "ping_ms": round(info.ping_last / 1000, 1) if info else None,
                "loaded": self.loaded.is_set(), "count": len(self.times),
            })

    def refresh_operations(self):
        """Runs the strategy on the closed hourly bars from MT5. Runs in the reader thread."""
        if self.strategy is None:
            return
        with self.lock:
            symbol = self.symbol
        now = datetime.now(timezone.utc)
        h1 = self.mt5.copy_rates_range(symbol, self.mt5.TIMEFRAME_H1, OPS_FROM, now)
        d1 = self.mt5.copy_rates_range(symbol, self.mt5.TIMEFRAME_D1, OPS_D1_FROM, now)
        info = self.mt5.symbol_info(symbol)
        if h1 is None or d1 is None or info is None or len(h1) < 3 or len(d1) < 2:
            return
        h1 = h1[:-1]  # the newest hourly bar is still forming
        data = {
            "point": info.point,
            "h1": {"time": [int(v) * 1000 for v in h1["time"].tolist()], "open": h1["open"].tolist(),
                   "high": h1["high"].tolist(), "low": h1["low"].tolist(), "close": h1["close"].tolist(),
                   "spread": h1["spread"].tolist()},
            "d1": {"time": [int(v) * 1000 for v in d1["time"].tolist()], "open": d1["open"].tolist(),
                   "high": d1["high"].tolist(), "low": d1["low"].tolist(), "close": d1["close"].tolist()},
        }
        try:
            result = self.strategy.run(data)
        except Exception as error:  # keep the page up if the strategy fails
            print(f"Strategy problem: {error}", flush=True)
            return
        last_ms = data["h1"]["time"][-1]
        cut = last_ms - OPS_SHOW_MS
        closed = result["trades"]
        full = with_open(closed, data, result["open"])
        lines = []
        for line in result["lines"]:
            keep = [i for i, ms in enumerate(line["ms"]) if ms >= cut]
            lines.append({"name": line["name"], "style": line["style"], "ms": [line["ms"][i] for i in keep],
                          "values": [round(line["values"][i], 4) for i in keep]})
        o = result["open"]
        payload = {
            "ready": True, "symbol": symbol, "updated_ms": int(time.time() * 1000),
            "strategy": {"name": self.strategy.NAME, "rules": self.strategy.RULES},
            "status": result["status"], "last_bar_ms": last_ms,
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"]},
            "pending": result["pending"],
            "lines": lines,
            "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]}
                      for m in result["marks"] if m["ms"] >= cut],
            "stats": {
                "all_closed": ops_stats(closed),
                "all_with_open": ops_stats(full),
                "in_sample": ops_stats([x for x in closed if x[0] < OPS_SPLIT_MS]),
                "out_of_sample_closed": ops_stats([x for x in closed if x[0] >= OPS_SPLIT_MS]),
                "out_of_sample_with_open": ops_stats([x for x in full if x[0] >= OPS_SPLIT_MS]),
            },
            "drop": round(floating_drop(data, closed, o), 1),
        }
        with self.lock:
            if symbol == self.symbol:  # the symbol may have changed while this ran
                self.ops = payload
                self.bars = data

    def test_payload(self, request):
        """Runs the strategy again with the values sent from the test chart, on the history already loaded."""
        with self.lock:
            bars, strategy, symbol = self.bars, self.strategy, self.symbol
        if bars is None or strategy is None:
            raise ValueError("The history is still loading. Try again in a few seconds.")
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        info = {p["key"]: p for p in strategy.PARAM_INFO}
        params = {}
        for key, value in (request.get("params") or {}).items():
            if key not in info:
                raise ValueError(f"Unknown setting {key}.")
            low, high = info[key]["min"], info[key]["max"]
            if not number(value, low, high):
                raise ValueError(f"{info[key]['label']} must be between {low} and {high}.")
            params[key] = int(value) if isinstance(strategy.PARAMS[key], int) else float(value)
        merged = {**strategy.PARAMS, **params}
        if "lock_r" in merged and "be_r" in merged and merged["lock_r"] >= merged["be_r"]:
            raise ValueError("The break-even lock must be smaller than the break-even trigger.")
        cache_key = ("test", json.dumps(merged, sort_keys=True), bars["h1"]["time"][-1])
        with self.lock:
            cached = self.cache.get(cache_key)
            self.last_key = cache_key  # the period stats use the run of these settings
        if cached is not None:
            return {**cached, "updated_ms": int(time.time() * 1000)}
        result = strategy.run(bars, params, full_lines=True)
        closed = result["trades"]
        full = with_open(closed, bars, result["open"])
        o = result["open"]
        with self.lock:
            self.runs[cache_key] = {"closed": closed, "open": o, "bars": bars}
            self.last_key = cache_key
            while len(self.runs) > CACHE_SIZE:
                self.runs.pop(next(iter(self.runs)))

        def seconds(values):
            return [v // 1000 for v in values]

        def prices(values):
            return [round(v, 3) for v in values]

        h1, d1 = bars["h1"], bars["d1"]
        last_ms = h1["time"][-1]
        windows = {}
        for key, label, days in (("d1", "Last 1 day", 1), ("d2", "Last 2 days", 2), ("d3", "Last 3 days", 3),
                                 ("d5", "Last 5 days", 5), ("d7", "Last 7 days", 7), ("d10", "Last 10 days", 10),
                                 ("d15", "Last 15 days", 15), ("d20", "Last 20 days", 20), ("d30", "Last 30 days", 30),
                                 ("all", "All history", None)):
            start = 0 if days is None else last_ms - days * 86400000
            ended = [x for x in closed if x[3] >= start]
            windows[key] = {"label": label, "from_ms": start, "closed": ops_stats(ended),
                            "drop": round(floating_drop(bars, closed, o, start), 1)}
        forward = None
        # The forward test is switched on by FORWARD_TEST = True in the strategy's strategy.py.
        # It starts at the first hourly bar that has not closed yet, so a bar already closed is never counted.
        fwd_start = forward_start_ms(last_ms + 3600 * 1000) if getattr(strategy, "FORWARD_TEST", False) else None
        if fwd_start is not None:
            # The forward test always uses the frozen default values, never the ones typed on the page.
            run_f = strategy.run(bars, None, full_lines=False, start_ms=fwd_start)
            f_closed = run_f["trades"]
            fo_f = run_f["open"]
            forward = {
                "from_ms": fwd_start,
                "status": run_f["status"],
                "weeks_needed": FORWARD_WEEKS,
                "trades_needed": FORWARD_TRADES,
                "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in f_closed],
                "open": None if fo_f is None else {"entry_ms": fo_f["entry_ms"], "entry": round(fo_f["entry"], 3),
                                                 "stop": round(fo_f["stop"], 3), "side": fo_f["side"], "be": fo_f["be"]},
                "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in run_f["marks"]],
                "position": {"time": seconds(run_f["position"]["ms"]), "value": run_f["position"]["value"]},
                "closed": ops_stats(f_closed),
                "drop": round(floating_drop(bars, f_closed, fo_f, fwd_start), 1),
            }
        fresh = {}  # the what-if runs come from fresh_payload, one period at a time, when the page shows them
        payload = {
            "symbol": symbol,
            "strategy": {"name": strategy.NAME, "rules": strategy.RULES},
            "validation": validation_text(),
            "status": result["status"],
            "params": merged,
            "defaults": strategy.PARAMS,
            "params_info": strategy.PARAM_INFO,
            "split_ms": OPS_SPLIT_MS,
            "windows": windows,
            "default_window": "d7",
            "fresh": fresh,
            "forward": forward,
            "updated_ms": int(time.time() * 1000),
            "position": {"time": seconds(result["position"]["ms"]), "value": result["position"]["value"]},
            "h1": {"time": seconds(h1["time"]), "open": prices(h1["open"]), "high": prices(h1["high"]),
                   "low": prices(h1["low"]), "close": prices(h1["close"])},
            "d1": {"time": seconds(d1["time"]), "open": prices(d1["open"]), "high": prices(d1["high"]),
                   "low": prices(d1["low"]), "close": prices(d1["close"])},
            "lines": [{"name": line["name"], "style": line["style"], "time": seconds(line["ms"]),
                       "values": [round(v, 4) for v in line["values"]]} for line in result["lines"]],
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"]},
            "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in result["marks"]],
            "stats": {
                "all_closed": ops_stats(closed),
                "all_with_open": ops_stats(full),
                "in_sample": ops_stats([x for x in closed if x[0] < OPS_SPLIT_MS]),
                "out_of_sample_closed": ops_stats([x for x in closed if x[0] >= OPS_SPLIT_MS]),
                "out_of_sample_with_open": ops_stats([x for x in full if x[0] >= OPS_SPLIT_MS]),
            },
            "drop": round(floating_drop(bars, closed, o), 1),
        }
        with self.lock:
            self.cache[cache_key] = payload
            while len(self.cache) > CACHE_SIZE:
                self.cache.pop(next(iter(self.cache)))
        return payload

    def box_payload(self, request):
        """Every figure of the box, for the last test run. The box runs from from_ms to to_ms (milliseconds).
        A trade is entered in the box when its entry bar is inside it, closed in the box when its exit is inside it,
        and still open when the box ends if it had not exited by the box's last bar."""
        with self.lock:
            run = self.runs.get(self.last_key)
        if run is None:
            raise ValueError("Run the test first.")
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        try:
            start_ms = int(request["from_ms"])
            end_ms = int(request["to_ms"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Bad box.")
        bars, open_trade, closed = run["bars"], run["open"], run["closed"]
        h1 = bars["h1"]
        start_ms = max(start_ms, h1["time"][0])
        end_ms = min(end_ms, h1["time"][-1])
        if end_ms <= start_ms:
            raise ValueError("The box must end after it starts.")
        first = bisect_left(h1["time"], start_ms)     # the bars first..after-1 are inside the box
        after = bisect_right(h1["time"], end_ms)
        if after <= first:
            raise ValueError("No bars inside the box.")
        last_close = h1["close"][after - 1]

        def line(x):  # a trade as the chart and the table show it
            return [x[0], round(x[1], 3), round(x[2], 3), x[3],
                    round(x[4], 3) if x[4] is not None else None, x[5], x[6]]

        inside = [x for x in closed if start_ms <= x[3] <= end_ms]
        entered = [x for x in closed if start_ms <= x[0] <= end_ms]
        still = [x for x in closed if x[0] <= end_ms < x[3]]
        if open_trade and open_trade["entry_ms"] <= end_ms:
            open_line = [open_trade["entry_ms"], open_trade["entry"], open_trade["stop"], None, None, "open",
                         open_trade["side"]]
            still.append(open_line)
            if start_ms <= open_trade["entry_ms"] <= end_ms:
                entered.append(open_line)
        pnl = [x[6] * (x[4] - x[1]) for x in inside]  # side x (exit - entry), in points
        wins = [p for p in pnl if p > 0]
        losses = [p for p in pnl if p <= 0]
        exits = {}
        for x in inside:
            exits[x[5]] = exits.get(x[5], 0) + 1
        net = sum(pnl)
        floating_end = sum(x[6] * (last_close - x[1]) for x in still)  # the trades still open, at the last close
        drawdown = floating_drop_detail(bars, closed, open_trade, start_ms, end_ms)
        opened = h1["open"][first]
        change = (last_close / opened - 1) * 100 if opened else None
        return {
            "from_ms": start_ms, "to_ms": end_ms, "bars": after - first,
            "entered": {"trades": len(entered), "buys": sum(1 for x in entered if x[6] > 0),
                        "sells": sum(1 for x in entered if x[6] < 0)},
            "closed": {**ops_stats(inside), "won": len(wins), "lost": len(losses),
                       "gross_win": round(sum(wins), 2), "gross_loss": round(-sum(losses), 2),
                       "average": round(net / len(pnl), 2) if pnl else None, "exits": exits},
            "drawdown": {"points": round(drawdown["points"], 2), "from_ms": drawdown["from_ms"],
                         "to_ms": drawdown["to_ms"]},
            "equity_end": {"points": round(net + floating_end, 2), "closed_points": round(net, 2),
                           "open_points": round(floating_end, 2)},
            "still_open": [line(x) for x in still],
            "price": {"first_open": round(opened, 3), "last_close": round(last_close, 3),
                      "change_pct": round(change, 2) if change is not None else None,
                      "high": round(max(h1["high"][first:after]), 3), "low": round(min(h1["low"][first:after]), 3)},
            "trades": [line(x) for x in inside][:300],
        }

    def fresh_payload(self, request):
        """The what-if run for one period: the rules start flat at the first hourly bar of that period.
        Only the period the page asks for is run."""
        with self.lock:
            bars, strategy = self.bars, self.strategy
        if bars is None or strategy is None:
            raise ValueError("The history is still loading. Try again in a few seconds.")
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        window = request.get("window")
        days = {"1y": 365, "2y": 730, "3y": 1095, "4y": 1460}.get(window)
        if days is None:
            raise ValueError("Unknown period.")
        info = {p["key"]: p for p in strategy.PARAM_INFO}
        params = {}
        for key, value in (request.get("params") or {}).items():
            if key not in info:
                raise ValueError(f"Unknown setting {key}.")
            low, high = info[key]["min"], info[key]["max"]
            if not number(value, low, high):
                raise ValueError(f"{info[key]['label']} must be between {low} and {high}.")
            params[key] = int(value) if isinstance(strategy.PARAMS[key], int) else float(value)
        last_ms = bars["h1"]["time"][-1]
        cache_key = ("fresh", json.dumps({**strategy.PARAMS, **params}, sort_keys=True), last_ms, window)
        with self.lock:
            entry = self.cache.get(cache_key)
        if entry is None:
            start = last_ms - days * 86400000
            run_fresh = strategy.run(bars, params, full_lines=False, start_ms=start)
            f_closed = run_fresh["trades"]
            fo = run_fresh["open"]
            entry = {
                "from_ms": start,
                "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in f_closed],
                "open": None if fo is None else {"entry_ms": fo["entry_ms"], "entry": round(fo["entry"], 3),
                                                 "stop": round(fo["stop"], 3), "side": fo["side"], "be": fo["be"]},
                "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in run_fresh["marks"]],
                "position": {"time": [v // 1000 for v in run_fresh["position"]["ms"]], "value": run_fresh["position"]["value"]},
                "closed": ops_stats(f_closed),
                "drop": round(floating_drop(bars, f_closed, fo, start), 1),
            }
            with self.lock:
                self.cache[cache_key] = entry
                while len(self.cache) > CACHE_SIZE:
                    self.cache.pop(next(iter(self.cache)))
        return {"fresh": {window: entry}, "updated_ms": int(time.time() * 1000)}

    def operations_payload(self):
        with self.lock:
            return self.ops or {"ready": False, "symbol": self.symbol}

    def run(self):
        while True:
            try:
                if self.needs_load:
                    self.needs_load = False
                    self.mt5.symbol_select(self.symbol, True)
                    self.load_history()
                else:
                    self.poll()
                if time.time() >= self.next_ops:
                    self.next_ops = time.time() + OPS_REFRESH_SECONDS
                    self.refresh_operations()
                if time.time() >= self.next_status:
                    self.next_status = time.time() + STATUS_SECONDS
                    self.status()
                time.sleep(POLL_SECONDS)
            except Exception as error:  # keep trying through a brief MT5 problem
                print(f"Reader problem: {error}", flush=True)
                if not self.loaded.is_set():
                    self.needs_load = True  # the history did not finish loading; load it again
                time.sleep(1)


class Handler(BaseHTTPRequestHandler):
    feed = None
    allowed_hosts = {f"{HOST_NAME}:{PORT}", f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, payload):
        self._send(code, json.dumps(payload).encode(), "application/json")

    def _host_ok(self):
        return self.headers.get("Host") in self.allowed_hosts

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        return origin is None or origin.split("://", 1)[-1] in self.allowed_hosts

    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        listener = self.feed.add_listener()
        try:
            while True:
                try:
                    message = listener.get(timeout=10)
                    self.wfile.write(f"data: {json.dumps(message)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionError, OSError):
            pass
        finally:
            self.feed.remove_listener(listener)

    def _week(self, query):
        symbol = parse_qs(query).get("symbol", [""])[0]
        if not self.feed.loaded.wait(timeout=180):
            return self._json(503, {"error": "The ticks are still loading."})
        body = self.feed.week_bytes(symbol)
        if body is None:
            return self._json(409, {"error": "The symbol changed. Load it again."})
        return self._send(200, body, "application/octet-stream")

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "Not allowed."})
        parsed = urlparse(self.path)
        if parsed.path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path == "/stream":
            return self._stream()
        if parsed.path == "/api/week":
            return self._week(parsed.query)
        if parsed.path == "/chart":
            return self._send(200, (HERE / "chart.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path == "/api/operations":
            return self._json(200, self.feed.operations_payload())
        if parsed.path == "/api/styles":
            return self._json(200, load_styles())
        return self._json(404, {"error": "Not found."})

    def do_POST(self):
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip()
        if not self._host_ok() or not self._origin_ok() or content_type != "application/json":
            return self._json(403, {"error": "Not allowed."})
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 50000)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/test":
                return self._json(200, self.feed.test_payload(payload))
            if self.path == "/api/box":
                return self._json(200, self.feed.box_payload(payload))
            if self.path == "/api/fresh":
                return self._json(200, self.feed.fresh_payload(payload))
            if self.path == "/api/styles":
                return self._json(200, save_styles(payload))
            if self.path == "/api/symbol":
                if not isinstance(payload, dict):
                    raise ValueError("Bad request.")
                self.feed.set_symbol(payload.get("symbol"))
                return self._json(200, {"symbol": self.feed.symbol})
        except ValueError as error:
            return self._json(400, {"error": str(error)})
        return self._json(404, {"error": "Not found."})


class OwnPortServer(ThreadingHTTPServer):
    # Refuse to share the port: on Windows the default lets two apps take the same
    # port without an error, which mixes up their pages.
    allow_reuse_address = False
    daemon_threads = True


def main():
    global STRATEGY_DIR
    import MetaTrader5 as mt5

    if "--strategy" not in sys.argv:
        raise SystemExit("Start with: python app.py --strategy <strategy folder>")
    strategy = load_strategy(sys.argv[sys.argv.index("--strategy") + 1])
    STRATEGY_DIR = Path(sys.argv[sys.argv.index("--strategy") + 1])

    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Is Live Lab already open in another window?") from None
    Handler.feed = LiveFeed(mt5)
    Handler.feed.strategy = strategy
    print(f"Strategy: {strategy.NAME}", flush=True)
    print(f"Test chart: http://{HOST_NAME}:{PORT}/chart", flush=True)
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    print(f"Loading the last {HISTORY_DAYS} days of {Handler.feed.symbol} ticks, then following live.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
