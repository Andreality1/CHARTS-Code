"""Live Lab: every XAUUSD tick MT5 recorded from Monday 9 to Friday 13 November 2026, drawn as a chart.

It attaches to the signed-in MT5 terminal and loads the window from Monday 00:00 UTC
to the end of Friday 13 November. The window is kept in memory only; nothing is saved
except styles.json (your shape styles).
Read only: it never trades.
"""

import json
import queue
import re
import struct
import threading
import time
from array import array
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import ema_crossover_backtest as rules
import scalp_backtest as scalp

HERE = Path(__file__).resolve().parent
PORT = 8785  # 8775 belongs to the Strategies project, 8781 to Motion Lab
HOST_NAME = "live-lab.localhost"
SYMBOLS = ("XAUUSDm", "XAUUSD247m")
STATUS_SECONDS = 1

# Shape styles you set on the page: colour, opacity, thickness, fill, shown or hidden.
STYLES_PATH = HERE / "styles.json"
STYLES_LOCK = threading.Lock()
STYLE_NAME = re.compile(r"^[a-z0-9-]{1,40}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_STYLES = 100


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


# The window loaded: Monday 9 November 2026 00:00 UTC up to the end of Friday 13 November.
WINDOW_START = datetime(2026, 11, 9, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 11, 14, tzinfo=timezone.utc)


class WeekFeed:
    """Every tick MT5 recorded for one symbol in the previous week, loaded once per symbol."""

    def __init__(self, mt5, symbol=SYMBOLS[0]):
        self.mt5 = mt5
        self.symbol = symbol
        self.lock = threading.Lock()
        self.listeners = set()
        self.connected = False
        self.next_status = 0
        self.loaded = threading.Event()
        self.needs_load = True
        self.times = array("d")  # milliseconds since 1970 UTC, oldest first
        self.bids = array("d")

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
            self.needs_load = True
            self._publish({"type": "reset", "symbol": symbol})

    def load_week(self):
        """Read every tick of the previous week from MT5, one day at a time."""
        with self.lock:
            symbol = self.symbol
        times, bids = array("d"), array("d")
        day = WINDOW_START
        while day < WINDOW_END:
            stop = min(day + timedelta(days=1), WINDOW_END)
            found = self.mt5.copy_ticks_range(symbol, day, stop, self.mt5.COPY_TICKS_ALL)
            if found is not None and len(found):
                low, high = day.timestamp() * 1000, stop.timestamp() * 1000
                for msc, bid, ask in zip(found["time_msc"].tolist(), found["bid"].tolist(), found["ask"].tolist()):
                    if low <= msc < high and bid > 0 and ask > 0:
                        times.append(msc)
                        bids.append(round(float(bid), 5))
            day = stop
        with self.lock:
            if symbol != self.symbol:
                return  # the symbol changed while loading; the loop loads the new one
            self.times, self.bids = times, bids
            self.loaded.set()
            self._publish({"type": "snapshot", "symbol": symbol, "count": len(times)})

    def week_bytes(self, symbol):
        """The week as: 8 bytes tick count, then every time (float64), then every bid (float64)."""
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

    def run(self):
        while True:
            try:
                if self.needs_load:
                    self.needs_load = False
                    self.mt5.symbol_select(self.symbol, True)
                    self.load_week()
                if time.time() >= self.next_status:
                    self.next_status = time.time() + STATUS_SECONDS
                    self.status()
                time.sleep(0.5)
            except Exception as error:  # keep trying through a brief MT5 problem
                print(f"Reader problem: {error}", flush=True)
                self.needs_load = True
                time.sleep(1)


STRATEGY_CACHE = {}  # (symbol, strategy) -> the finished panel data, worked out once
STRATEGY_LOCK = threading.Lock()
STRATEGY_TITLES = {
    "ema": "Strategy: 9/21 EMA crossover (1-hour, long only)",
    "ema-m5": "Strategy: 9/21 EMA crossover (5-minute, long only)",
    "ema-m1": "Strategy: 9/21 EMA crossover (1-minute, long only)",
    "rsi2": "Strategy: RSI(2) pullback (5-minute, long only)",
}
EMA_NOTE = ("EMA lines are on {tf} bars. Green dot: entry. White dot: exit. "
            "Red line: stop at 2 × ATR(14), from entry to exit.")
STRATEGY_NOTES = {
    "ema": EMA_NOTE.format(tf="1-hour"),
    "ema-m5": EMA_NOTE.format(tf="5-minute"),
    "ema-m1": EMA_NOTE.format(tf="1-minute"),
    "rsi2": "Buy when price is above the 200 EMA and RSI(2) falls below 10 on 5-minute bars. Sell on the first close above the 5 EMA, or after 4 hours. Green dot: entry. White dot: exit. Red line: stop at 2 × ATR(14).",
}
# EMA crossover panels: the bars they use, and how far back the history goes.
EMA_SOURCES = {"ema": ("1-hour", None), "ema-m5": ("5-minute", 180), "ema-m1": ("1-minute", 30)}


def latest_index(times):
    """Index of the newest bar that opened inside the window, or None."""
    end, found = ms(WINDOW_END), None
    for i, moment in enumerate(times):
        if ms(moment) < end:
            found = i
    return found


def build_strategy(mt5, symbol, name):
    """Work out one strategy over its whole evaluation period, then keep what the panel shows."""
    if name in EMA_SOURCES:
        if name == "ema":
            times, opens, highs, lows, closes, spreads, point = rules.fetch_bars(mt5, symbol)
        else:
            bars = scalp.fetch(mt5.TIMEFRAME_M5 if name == "ema-m5" else mt5.TIMEFRAME_M1, EMA_SOURCES[name][1])
            times, opens, highs, lows = bars["times"], bars["open"], bars["high"], bars["low"]
            closes, spreads, point = bars["close"], bars["spread"], bars["point"]
        trades, fast, slow, atr = rules.backtest(times, opens, highs, lows, closes, spreads, point)
        for trade in trades:
            trade["R"] = trade["pnl"] / (trade["entry"] - trade["stop"])
        lines = {"ema-fast": fast, "ema-slow": slow}
        warmup, timeframe = rules.WARMUP, EMA_SOURCES[name][0]
        indicators = [("EMA 9", fast), ("EMA 21", slow), ("ATR 14", atr)]
        entry = None
    else:
        bars = scalp.fetch(mt5.TIMEFRAME_M5, 180)
        bars["days"] = 180
        setup = scalp.rsi2_rules(bars)
        trades = scalp.simulate(bars, setup["entry"], setup["exit"], setup["atr"], setup["stop_mult"],
                                setup["target_r"], setup["max_hold"], 250)
        times = bars["times"]
        lines = {"rsi-trend": setup["ema200"], "rsi-exit": setup["ema5"]}
        warmup, timeframe = 250, "5-minute"
        indicators = [("RSI(2)", setup["rsi2"]), ("EMA 5", setup["ema5"]), ("EMA 200", setup["ema200"]),
                      ("ATR 14", setup["atr"])]
        entry = setup["entry"]

    start, end = ms(WINDOW_START), ms(WINDOW_END)
    k = latest_index(times)
    days = max((times[-1] - times[0]).days, 1)
    summary = scalp.summarize(trades, days)

    payload_lines = []
    for style, values in lines.items():
        points = [[ms(times[i]), values[i]] for i in range(warmup, len(times)) if start <= ms(times[i]) < end]
        payload_lines.append({"style": style, "points": points})

    panel_trades = []
    for trade in trades:
        entered, exited = ms(trade["entry_time"]), ms(trade["exit_time"])
        if exited >= start and entered < end:  # open or closed inside the window
            risk = trade["entry"] - trade["stop"]
            panel_trades.append({
                "entry_ms": entered, "entry": trade["entry"], "exit_ms": exited, "exit": trade["exit"],
                "stop": trade["stop"], "reason": trade["reason"], "pnl": trade["pnl"],
                "R": trade["pnl"] / risk,
            })

    rows = []
    if k is not None:
        for label, values in indicators:
            rows.append([label, f"{values[k]:.3f}", ""])
        if name in EMA_SOURCES:
            trend_up = fast[k] > slow[k]
            rows.append(["Trend", "EMA 9 above 21" if trend_up else "EMA 9 below 21", "up" if trend_up else "down"])
        else:
            trend_up = setup["closes"][k] > setup["ema200"][k]
            rows.append(["Trend", "above 200 EMA" if trend_up else "below 200 EMA", "up" if trend_up else "down"])
            rows.append(["Entry signal on last bar", "yes" if entry[k] else "no", ""])
    if summary.get("trades"):
        ret, dd = summary["return_pct"], summary["max_drawdown_pct"]
        pf = summary["profit_factor"]
        rows += [
            ["Timeframe", timeframe, ""],
            ["Evaluated", f"{times[0]:%Y-%m-%d} to {times[-1]:%Y-%m-%d}", ""],
            ["Bars", f"{len(times)}", ""],
            ["Trades (operations)", f"{summary['trades']}", ""],
            ["Trades per day", f"{summary['per_day']:.2f}", ""],
            ["Win %", f"{summary['win_rate']:.1f}", ""],
            ["Profit factor", f"{pf:.2f}" if pf != float("inf") else "no losses", "up" if pf > 1 else "down"],
            ["Average R per trade", f"{summary['avg_R']:+.3f}", "up" if summary["avg_R"] > 0 else "down"],
            ["Return (1% risk per trade)", f"{ret:+.1f}%", "up" if ret > 0 else "down"],
            ["Max drawdown (1% risk)", f"{dd:.1f}%", "down"],
        ]
    return {
        "name": name, "title": STRATEGY_TITLES[name], "note": STRATEGY_NOTES[name],
        "window": [start, end], "lines": payload_lines, "trades": panel_trades, "rows": rows,
    }


def strategy_payload(mt5, symbol, name):
    with STRATEGY_LOCK:
        if (symbol, name) not in STRATEGY_CACHE:
            STRATEGY_CACHE[(symbol, name)] = build_strategy(mt5, symbol, name)
        return STRATEGY_CACHE[(symbol, name)]


def ms(moment):
    return moment.timestamp() * 1000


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
            return self._json(503, {"error": "The week is still loading."})
        body = self.feed.week_bytes(symbol)
        if body is None:
            return self._json(409, {"error": "The symbol changed. Load it again."})
        return self._send(200, body, "application/octet-stream")

    def _strategy(self, query):
        params = parse_qs(query)
        symbol = params.get("symbol", [""])[0]
        name = params.get("name", ["ema"])[0]
        if symbol not in SYMBOLS or name not in STRATEGY_TITLES:
            return self._json(400, {"error": "Unknown symbol or strategy."})
        try:
            payload = strategy_payload(self.feed.mt5, symbol, name)
        except (SystemExit, Exception) as error:
            return self._json(503, {"error": str(error) or "Could not work out the strategy."})
        return self._json(200, payload)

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
        if parsed.path == "/api/strategy":
            return self._strategy(parsed.query)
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
    import MetaTrader5 as mt5

    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Is Live Lab already open in another window?") from None
    Handler.feed = WeekFeed(mt5)
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    print(f"Loading {WINDOW_START:%Y-%m-%d %H:%M} to {WINDOW_END:%Y-%m-%d %H:%M} (UTC) for {Handler.feed.symbol}.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
