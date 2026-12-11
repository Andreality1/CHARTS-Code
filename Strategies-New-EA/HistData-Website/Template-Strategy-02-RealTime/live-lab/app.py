"""Live Lab: XAUUSD ticks drawn as a live chart.

The bars of the last HISTORY_DAYS days come from the week file of the feed project (the feed brief's source A), and then
the live closed bars and ticks come from the MT5 feed in shared memory (see feed_source.py). The app asks for new ticks every POLL_SECONDS and streams them to the
page as they come. The ticks are kept in memory only; nothing is saved except styles.json (your shape styles).
Read only: it never trades.
"""

import importlib.util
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


def validation_text(run="H1"):
    """The report of one timeframe in the strategy folder, or None if the folder has no such file yet."""
    if STRATEGY_DIR is None:
        return None
    path = Path(STRATEGY_DIR) / REPORT_FILES.get(run, "validation-results.txt")
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


VALIDATION_ROW = re.compile(
    r"^(All, closed only|All, open at last price|In-sample|Out-of-sample, closed|Out-of-sample, with open)"
    r"\s+(\d+)\s+([\d.]+)\s+(no losses|[\d.]+)\s+([+-]?[\d.]+)")


def validation_rows(text):
    """The rows of validation-results.txt that the chart compares with its own numbers."""
    rows = {}
    for line in (text or "").splitlines():
        match = VALIDATION_ROW.match(line.strip())
        if match:
            rows[match.group(1)] = {"trades": int(match.group(2)), "win": float(match.group(3)),
                                    "pf": None if match.group(4) == "no losses" else float(match.group(4)),
                                    "net": float(match.group(5))}
    return rows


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
HISTORY_DAYS = 30                  # the most history the chart shows; the week file decides how far back it reaches
POLL_SECONDS = 0.25          # how often the tick source is asked for new ticks
MAX_POLL_TICKS = 100_000     # the most ticks taken in one request; the rest come on the next one


def new_ticks(found, last, same):
    """The ticks in `found` that were not taken yet, as (times, bids, asks, last, same).

    `last` is the newest millisecond already taken and `same` how many MT5 ticks at that
    millisecond were taken: MT5 works in whole seconds, so each request sends some ticks again.
    Ticks without a bid or ask are skipped but still counted, so they are not taken twice.
    """
    times, bids, asks = [], [], []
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
            asks.append(round(float(ask), 5))
    return times, bids, asks, newest, count


# ---------------------------------------------------------------------------
# Strategy test. The strategy folder given with --strategy holds strategy.py (NAME, RULES and run(data)).
# The reader thread runs it on closed hourly bars and this page shows the result.
# Simulated only: nothing here sends an order to MT5.
# ---------------------------------------------------------------------------
OPS_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # trades are counted from here
OPS_D1_FROM = datetime(2019, 1, 1, tzinfo=timezone.utc)  # daily history, for indicators that need it
OPS_SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
OPS_REFRESH_SECONDS = 60
OPS_ORDERS_SHOWN = 5         # the most recent orders listed under the strategy operations
OPS_SHOW_MS = 10 * 24 * 3600 * 1000  # the indicator lines the page draws: the last 10 days
STRATEGY_DIR = None  # the strategy folder, set by main()
FORWARD_FILE = "forward_test.json"  # when the forward test started, kept in the strategy folder
FORWARD_WEEKS = 4  # the forward test runs for at least this many weeks...
FORWARD_TRADES = 20  # ...and at least this many trades before it is judged
CACHE_SIZE = 12  # test results kept, so going back to a value already run is instant
CACHE_PER_TIMEFRAME = {"H1": 12, "M15": 2, "M5": 1}  # results kept per timeframe: a 5 or 15 minute result is large
# The report each timeframe is checked against, in the strategy folder (written by validate_model.py).
REPORT_FILES = {"H1": "validation-results-HISTDATA-H1.txt", "M15": "validation-results-HISTDATA-M15.txt",
                "M5": "validation-results-HISTDATA-M5.txt"}
# The timeframes the test chart can run the strategy on, and the MT5 constant of each.
RUN_TIMEFRAMES = {"H1": "TIMEFRAME_H1", "M15": "TIMEFRAME_M15", "M5": "TIMEFRAME_M5"}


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


def order_json(order):
    """An order as the page reads it: times in milliseconds, prices rounded to 3 decimals."""
    return {key: (round(value, 3) if isinstance(value, float) else value) for key, value in order.items()}


def open_trades_of(result):
    """Every trade still open in a run: the strategy's open_list when it has one, otherwise its open trade."""
    if "open_list" in result:
        return result["open_list"]
    return [result["open"]] if result["open"] else []


def with_open(trades, data, open_trade):
    """The closed trades, plus every open trade valued at the newest closed bar: a buy at its close, a sell at its close plus the spread (the ask), as in validate_model.py.
    open_trade: None, one open trade, or a list of open trades."""
    opens = open_trade if isinstance(open_trade, list) else ([open_trade] if open_trade else [])
    return list(trades) + [[o["entry_ms"], o["entry"], o.get("initial", o["stop"]), data["h1"]["time"][-1],
                            data["h1"]["close"][-1] + (data["h1"]["spread"][-1] * data["point"] if o["side"] < 0 else 0.0), "open at last price", o["side"]] for o in opens]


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


def floating_drop(data, trades, open_trade, start_ms=0):
    """The largest fall of the account from a peak, bar by bar: the profit of the trades that have ended,
    plus the profit of every trade still open, valued at each bar's close.
    open_trade: None, one open trade, or a list of open trades (GOLD ORB can hold two at once)."""
    t, c = data["h1"]["time"], data["h1"]["close"]
    opens = open_trade if isinstance(open_trade, list) else ([open_trade] if open_trade else [])
    # every trade as [entry_ms, exit_ms (None while open), entry price, side, profit once ended]
    everything = [[tr[0], tr[3], tr[1], tr[6], tr[6] * (tr[4] - tr[1])] for tr in trades]
    everything += [[o["entry_ms"], None, o["entry"], o["side"], 0.0] for o in opens]
    everything.sort(key=lambda s: s[0])
    realized, worst = 0.0, 0.0
    peak = None  # the highest value since start_ms
    active, nxt = [], 0
    for k in range(len(t)):
        # Added first, so a trade that opens and ends on the same bar is realized on that bar, at its exit price.
        while nxt < len(everything) and everything[nxt][0] <= t[k]:
            active.append(everything[nxt])
            nxt += 1
        for s in [s for s in active if s[1] is not None and s[1] <= t[k]]:
            realized += s[4]
            active.remove(s)
        equity = realized + sum(s[3] * (c[k] - s[2]) for s in active)
        if t[k] < start_ms:
            continue
        if peak is None or equity > peak:
            peak = equity
        worst = min(worst, equity - peak)
    return worst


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


def build_series(mt5, symbol, timeframe):
    """The strategy's input for one timeframe: its closed bars and the daily bars, from OPS_FROM (the daily bars
    from OPS_D1_FROM), with the point size. The newest bar is still forming, so it is left out. Times are in
    milliseconds. The bars go under "h1" whatever the timeframe, as in validate_model.py.
    Returns None while MT5 has no bars yet."""
    now = datetime.now(timezone.utc)
    rates = mt5.copy_rates_range(symbol, timeframe, OPS_FROM, now)
    d1 = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_D1, OPS_D1_FROM, now)
    info = mt5.symbol_info(symbol)
    if rates is None or d1 is None or info is None or len(rates) < 3 or len(d1) < 2:
        return None
    rates = rates[:-1]
    return {
        "point": info.point,
        "h1": {"time": [int(v) * 1000 for v in rates["time"].tolist()], "open": rates["open"].tolist(),
               "high": rates["high"].tolist(), "low": rates["low"].tolist(), "close": rates["close"].tolist(),
               "spread": rates["spread"].tolist()},
        "d1": {"time": [int(v) * 1000 for v in d1["time"].tolist()], "open": d1["open"].tolist(),
               "high": d1["high"].tolist(), "low": d1["low"].tolist(), "close": d1["close"].tolist()},
    }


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
        self.series_cache = {}  # (symbol, timeframe) -> (when built, the strategy's input), see series()
        self.engine = None           # the strategy's tick engine (strategy.LiveEngine), made by warm_up()
        self.ops_version = -1        # the engine version the page's operations were built from
        self.next_ops_publish = 0    # the earliest time the operations are built again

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
            raise ValueError(f"{symbol} is not available from the data sources.")
        with self.lock:
            if symbol == self.symbol:
                return
            self.symbol = symbol
            self.loaded.clear()
            self.times, self.bids = array("d"), array("d")
            self.last_msc = self.same_msc = 0
            self.needs_load = True
            self._publish({"type": "reset", "symbol": symbol})

    def now_utc(self):
        """The time the app treats as now: the wall clock (the feed's broker clock runs on UTC)."""
        return datetime.now(timezone.utc)

    def load_history(self):
        """Read every tick of the last HISTORY_DAYS days from the tick source, one day at a time. The tick engine gets them too."""
        with self.lock:
            symbol = self.symbol
        start = self.now_utc() - timedelta(days=HISTORY_DAYS)
        end = self.now_utc() + timedelta(days=1)  # the broker's clock can run ahead of UTC
        start_msc = start.timestamp() * 1000
        times, bids, last, same = array("d"), array("d"), 0, 0
        day = start
        while day < end:
            stop = min(day + timedelta(days=1), end)
            found = self.mt5.copy_ticks_range(symbol, day, stop, self.mt5.COPY_TICKS_ALL)
            if found is not None and len(found):
                new_times, new_bids, new_asks, last, same = new_ticks(found, last, same)
                for msc, bid, ask in zip(new_times, new_bids, new_asks):
                    if msc >= start_msc:
                        times.append(msc)
                        bids.append(bid)
                        self.feed_engine(msc, bid, ask)
            day = stop
        with self.lock:
            if symbol != self.symbol:
                return  # the symbol changed while loading; the loop loads the new one
            self.times, self.bids = times, bids
            self.last_msc, self.same_msc = last, same
            self.loaded.set()
            self._publish({"type": "snapshot", "symbol": symbol, "count": len(times)})
        self.publish_operations(force=True)

    def poll(self):
        """Take the ticks the tick source has received since the last one taken, and send them to the pages and to the tick engine."""
        with self.lock:
            if not self.loaded.is_set():
                return
            symbol, last, same = self.symbol, self.last_msc, self.same_msc
        since = (datetime.fromtimestamp(last // 1000, timezone.utc) if last
                 else self.now_utc() - timedelta(days=HISTORY_DAYS))
        found = self.mt5.copy_ticks_from(symbol, since, MAX_POLL_TICKS, self.mt5.COPY_TICKS_ALL)
        if found is None or not len(found):
            return
        times, bids, asks, last, same = new_ticks(found, last, same)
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
        for msc, bid, ask in zip(times, bids, asks):
            self.feed_engine(msc, bid, ask)

    def feed_engine(self, msc, bid, ask):
        """Gives one tick, in time order, to the strategy's tick engine (strategy.LiveEngine), when it has one."""
        if self.engine is not None:
            self.engine.on_tick(int(msc), bid, ask)

    def warm_up(self):
        """Makes the strategy's tick engine and runs it over every saved tick before the chart's history, so the engine is in
        the state the rules would be in at that time. Only for a strategy with a LiveEngine; the warm-up ticks are the HistData bars."""
        live_engine = getattr(self.strategy, "LiveEngine", None)
        self.engine = None
        if live_engine is None or not hasattr(self.mt5, "replay_ticks"):
            return
        with self.lock:
            symbol = self.symbol
        engine = live_engine(point=self.mt5.symbol_info(symbol).point)
        first = self.mt5.history_start_ms() if hasattr(self.mt5, "history_start_ms") else None
        history_start = (datetime.fromtimestamp(first / 1000, timezone.utc) if first
                         else self.now_utc() - timedelta(days=HISTORY_DAYS))  # the warm-up stops where the week starts
        for msc, bid, ask in self.mt5.replay_ticks(int(OPS_FROM.timestamp() * 1000), int(history_start.timestamp() * 1000)):
            engine.on_tick(msc, bid, ask)
        self.engine = engine
        self.ops_version = -1

    def publish_operations(self, force=False):
        """Rebuilds the operations the page shows when the tick engine has changed (at most once a second), and tells the pages."""
        engine = self.engine
        if engine is None or not self.loaded.is_set() or engine.version == self.ops_version:
            return
        now = time.time()
        if not force and now < self.next_ops_publish:
            return
        self.next_ops_publish = now + 1
        self.ops_version = engine.version
        payload = self.engine_operations(engine)
        with self.lock:
            self.ops = payload
            self._publish({"type": "operations", "symbol": self.symbol})

    def engine_operations(self, engine):
        """The operations the page reads (the same shape as refresh_operations), from the tick engine's state."""
        snap = engine.snapshot()
        closed = snap["trades"]
        last_ms = engine.last_tick_ms
        open_now = [[o["entry_ms"], o["entry"], o["initial"], last_ms,
                     engine.last_bid if o["side"] > 0 else engine.last_ask, "open at last price", o["side"]]
                    for o in snap["open_list"]]
        data = {"h1": {"time": engine.bar_times, "close": engine.bar_closes}}
        o = snap["open"]
        return {
            "ready": True, "symbol": self.symbol, "own_chart": bool(getattr(self.strategy, "OWN_CHART", False)),
            "updated_ms": int(time.time() * 1000),
            "strategy": {"name": self.strategy.NAME, "rules": self.strategy.RULES},
            "status": snap["status"], "last_bar_ms": snap["last_bar_ms"],
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"],
                                            "placed_ms": o["placed_ms"], "placed_price": o["placed_price"]},
            "open_list": [{"entry_ms": item["entry_ms"], "entry": round(item["entry"], 3), "stop": round(item["stop"], 3),
                           "side": item["side"], "be": item["be"]} for item in snap["open_list"]],
            "pending": None if snap["pending"] is None else order_json(snap["pending"]),
            "orders": [order_json(x) for x in snap["orders"][-OPS_ORDERS_SHOWN:]],
            "lines": [{"name": line["name"], "style": line["style"], "ms": line["ms"],
                       "values": [round(v, 4) for v in line["values"]]} for line in snap["lines"]],
            "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in snap["marks"]],
            "stats": {
                "all_closed": ops_stats(closed),
                "all_with_open": ops_stats(closed + open_now),
                "in_sample": ops_stats([x for x in closed if x[0] < OPS_SPLIT_MS]),
                "out_of_sample_closed": ops_stats([x for x in closed if x[0] >= OPS_SPLIT_MS]),
                "out_of_sample_with_open": ops_stats([x for x in closed + open_now if x[0] >= OPS_SPLIT_MS]),
            },
            "drop": round(floating_drop(data, closed, snap["open_list"]), 1),
        }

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
                "feed": info.feed_status if info else None, "feed_detail": info.feed_detail if info else "",
                "forming": info.forming if info else None, "quote": info.quote if info else None,
                "ping_ms": round(info.ping_last / 1000, 1) if info else None,
                "loaded": self.loaded.is_set(), "count": len(self.times),
            })

    def refresh_operations(self):
        """Runs the strategy on the closed hourly bars (the HistData bars). Runs in the reader thread."""
        if self.strategy is None:
            return
        with self.lock:
            symbol = self.symbol
        data = build_series(self.mt5, symbol, self.mt5.TIMEFRAME_H1)
        if data is None:
            return
        try:
            result = self.strategy.run(data)
        except Exception as error:  # keep the page up if the strategy fails
            print(f"Strategy problem: {error}", flush=True)
            return
        last_ms = data["h1"]["time"][-1]
        cut = last_ms - OPS_SHOW_MS
        closed = result["trades"]
        full = with_open(closed, data, open_trades_of(result))
        lines = []
        for line in result["lines"]:
            keep = [i for i, ms in enumerate(line["ms"]) if ms >= cut]
            lines.append({"name": line["name"], "style": line["style"], "ms": [line["ms"][i] for i in keep],
                          "values": [round(line["values"][i], 4) for i in keep]})
        o = result["open"]
        payload = {
            "ready": True, "symbol": symbol, "own_chart": bool(getattr(self.strategy, "OWN_CHART", False)),
            "updated_ms": int(time.time() * 1000),
            "strategy": {"name": self.strategy.NAME, "rules": self.strategy.RULES},
            "status": result["status"], "last_bar_ms": last_ms,
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"],
                                            "placed_ms": o.get("placed_ms"), "placed_price": o.get("placed_price")},
            "open_list": [{"entry_ms": item["entry_ms"], "entry": round(item["entry"], 3), "stop": round(item["stop"], 3),
                           "side": item["side"], "be": item["be"]}
                          for item in (result.get("open_list") or ([o] if o is not None else []))],
            "pending": None if result["pending"] is None else order_json(result["pending"]),
            "orders": [order_json(x) for x in result.get("orders", [])[-OPS_ORDERS_SHOWN:]],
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
            "drop": round(floating_drop(data, closed, open_trades_of(result)), 1),
        }
        with self.lock:
            if symbol == self.symbol:  # the symbol may have changed while this ran
                self.ops = payload
                self.bars = data

    def series(self, run):
        """The strategy's input for one timeframe (see build_series), kept for OPS_REFRESH_SECONDS."""
        if run not in RUN_TIMEFRAMES:
            raise ValueError(f"Unknown timeframe: {run}.")
        with self.lock:
            symbol = self.symbol
            built, data = self.series_cache.get((symbol, run), (0, None))
        if data is not None and time.time() - built < OPS_REFRESH_SECONDS:
            return data
        data = build_series(self.mt5, symbol, getattr(self.mt5, RUN_TIMEFRAMES[run]))
        if data is None:
            raise ValueError("The history is still loading. Try again in a few seconds.")
        with self.lock:
            self.series_cache[(symbol, run)] = (time.time(), data)
        return data

    def test_payload(self, request):
        """Runs the strategy again with the values sent from the test chart, on the history already loaded.
        request["tf"] picks the timeframe the strategy runs on: H1 (the default), M15 or M5."""
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        run = str(request.get("tf") or "H1")
        if run not in RUN_TIMEFRAMES:
            raise ValueError(f"Unknown timeframe: {run}.")
        with self.lock:
            strategy, symbol = self.strategy, self.symbol
        if strategy is None:
            raise ValueError("The history is still loading. Try again in a few seconds.")
        bars = self.series(run)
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
        cache_key = ("test", run, json.dumps(merged, sort_keys=True), bars["h1"]["time"][-1])
        with self.lock:
            cached = self.cache.get(cache_key)
        if cached is not None:
            return {**cached, "updated_ms": int(time.time() * 1000)}
        result = strategy.run(bars, params, full_lines=True)
        closed = result["trades"]
        full = with_open(closed, bars, open_trades_of(result))
        o = result["open"]

        def seconds(values):
            return [v // 1000 for v in values]

        def prices(values):
            return [round(v, 3) for v in values]

        h1, d1 = bars["h1"], bars["d1"]
        last_ms = h1["time"][-1]
        windows = {}
        for key, label, days in (("1y", "Last 1 year", 365), ("2y", "Last 2 years", 730), ("3y", "Last 3 years", 1095),
                                 ("4y", "Last 4 years", 1460), ("all", "All history", None)):
            start = 0 if days is None else last_ms - days * 86400000
            ended = [x for x in closed if x[3] >= start]
            windows[key] = {"label": label, "from_ms": start, "closed": ops_stats(ended),
                            "drop": round(floating_drop(bars, closed, open_trades_of(result), start), 1)}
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
                "drop": round(floating_drop(bars, f_closed, open_trades_of(run_f), fwd_start), 1),
            }
        fresh = {}  # the what-if runs come from fresh_payload, one period at a time, when the page shows them
        payload = {
            "symbol": symbol,
            "strategy": {"name": strategy.NAME, "rules": strategy.RULES},
            "timeframe": run,
            "validation_file": REPORT_FILES[run],
            "validation": validation_text(run),
            "validation_rows": validation_rows(validation_text(run)),
            "paths": result.get("paths", []),
            "point": bars["point"],
            "own_chart": bool(getattr(strategy, "OWN_CHART", False)),
            "status": result["status"],
            "params": merged,
            "defaults": strategy.PARAMS,
            "params_info": strategy.PARAM_INFO,
            "split_ms": OPS_SPLIT_MS,
            "windows": windows,
            "default_window": "2y",
            "fresh": fresh,
            "forward": forward,
            "updated_ms": int(time.time() * 1000),
            "bars": {"time": seconds(h1["time"]), "open": prices(h1["open"]), "high": prices(h1["high"]),
                   "low": prices(h1["low"]), "close": prices(h1["close"]),
                   "spread": [int(v) for v in h1["spread"]]},
            "d1": {"time": seconds(d1["time"]), "open": prices(d1["open"]), "high": prices(d1["high"]),
                   "low": prices(d1["low"]), "close": prices(d1["close"])},
            "lines": [{"name": line["name"], "style": line["style"], "time": seconds(line["ms"]),
                       "values": [round(v, 4) for v in line["values"]]} for line in result["lines"]],
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"],
                                            "placed_ms": o.get("placed_ms"), "placed_price": o.get("placed_price")},
            "pending": None if result["pending"] is None else order_json(result["pending"]),
            "orders": [order_json(x) for x in result.get("orders", [])],
            "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in result["marks"]],
            "stats": {
                "all_closed": ops_stats(closed),
                "all_with_open": ops_stats(full),
                "in_sample": ops_stats([x for x in closed if x[0] < OPS_SPLIT_MS]),
                "out_of_sample_closed": ops_stats([x for x in closed if x[0] >= OPS_SPLIT_MS]),
                "out_of_sample_with_open": ops_stats([x for x in full if x[0] >= OPS_SPLIT_MS]),
            },
            "drop": round(floating_drop(bars, closed, open_trades_of(result)), 1),
        }
        with self.lock:
            self.cache[cache_key] = payload
            kept = [key for key in self.cache if key[:2] == ("test", run)]
            while len(kept) > CACHE_PER_TIMEFRAME[run]:
                del self.cache[kept.pop(0)]
            while len(self.cache) > CACHE_SIZE:
                self.cache.pop(next(iter(self.cache)))
        return payload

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
                "drop": round(floating_drop(bars, f_closed, open_trades_of(run_fresh), start), 1),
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
                    self.warm_up()
                    self.load_history()
                else:
                    self.poll()
                self.publish_operations()
                if self.engine is None and time.time() >= self.next_ops:  # no tick engine: the batch run, every minute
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
        self._send(code, json.dumps(payload, separators=(",", ":")).encode(), "application/json")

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
            if getattr(self.feed.strategy, "OWN_CHART", False):
                # This strategy's own chart: the Live Lab page, opened on its Days and hours tab.
                page = (HERE / "index.html").read_text(encoding="utf-8").replace("<body>", '<body data-start-view="history">', 1)
                return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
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
        raise SystemExit("Could not read the HistData bars.")
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Is Live Lab already open in another window?") from None
    Handler.feed = LiveFeed(mt5)
    Handler.feed.strategy = strategy
    print(f"Strategy: {strategy.NAME}", flush=True)
    print(f"Test chart: http://{HOST_NAME}:{PORT}/chart", flush=True)
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    print(f"{Handler.feed.symbol}: the week from the feed project's week file; live ticks from the MT5 feed when the feeder runs.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
