"""Live Lab: XAUUSD ticks from MT5, drawn as a live chart.

It attaches to the signed-in MT5 terminal, loads every tick of the last HISTORY_DAYS days,
then asks MT5 for new ticks every POLL_SECONDS and streams them to the page as they come.
The ticks are kept in memory only; nothing is saved except styles.json (your shape styles).
Read only: it never trades.
"""

import json
import os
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
# EMA 9/21 operations: the crossover rules of ema_crossover_backtest.py, run on closed hourly bars.
# Simulated on the chart only: this app never sends an order to MT5.
# ---------------------------------------------------------------------------
OPS_FAST, OPS_SLOW, OPS_ATR_LEN, OPS_STOP_ATR, OPS_WARMUP = 9, 21, 14, 2.0, 50
OPS_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # the same start as ema_crossover_backtest.py
OPS_SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
OPS_REFRESH_SECONDS = 60
OPS_EMA_HOURS = 240  # hourly points sent to the page (10 days)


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


def ema_rules(times, opens, highs, lows, closes, spreads, point):
    """Runs the rules bar by bar. Returns (closed trades, open trade or None, pending action or None, fast EMA, slow EMA).
    A closed trade is [entry_ms, entry, stop, exit_ms, exit, reason]."""
    fast, slow = ema(closes, OPS_FAST), ema(closes, OPS_SLOW)
    atr = atr_wilder(highs, lows, closes, OPS_ATR_LEN)
    trades = []
    in_position = pending_entry = pending_exit = False
    signal_atr = 0.0
    entry = stop = entry_time = None

    def close(exit_time, exit_price, reason):
        trades.append([entry_time, entry, stop, exit_time, exit_price, reason])

    for i in range(OPS_WARMUP, len(closes)):
        # Orders from the previous bar's close fill at this bar's open.
        if pending_exit and in_position:
            close(times[i], opens[i], "EMA cross down")
            in_position = pending_exit = False
        if pending_entry and not in_position:
            entry = opens[i] + spreads[i] * point  # buy at the ask
            entry_time = times[i]
            stop = entry - OPS_STOP_ATR * signal_atr
            in_position = True
            pending_entry = False
        # The stop is checked on the bar's low.
        if in_position and lows[i] <= stop:
            close(times[i], min(stop, opens[i]), "stop")
            in_position = pending_exit = False
        # Signals on this bar's close are acted on at the next bar's open.
        crossed_up = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        crossed_down = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
        if in_position and crossed_down:
            pending_exit = True
        if not in_position and crossed_up:
            pending_entry = True
            signal_atr = atr[i]
    open_trade = [entry_time, entry, stop] if in_position else None
    pending = "entry" if pending_entry else "exit" if pending_exit else None
    return trades, open_trade, pending, fast, slow


def ops_stats(trades):
    pnl = [t[4] - t[1] for t in trades]
    wins = sum(1 for p in pnl if p > 0)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p <= 0)
    return {
        "trades": len(trades),
        "win_rate": round(100 * wins / len(trades), 1) if trades else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "net": round(sum(pnl), 2),
    }


class LiveFeed:
    """Every tick of the last HISTORY_DAYS days for one symbol, kept up to date while the app runs."""

    def __init__(self, mt5, symbol=SYMBOLS[0]):
        self.mt5 = mt5
        self.symbol = symbol
        self.lock = threading.Lock()
        self.listeners = set()
        self.connected = False
        self.next_status = 0
        self.loaded = threading.Event()
        self.needs_load = True
        self.times = array("d")  # milliseconds since 1970 (MT5 tick time), oldest first
        self.bids = array("d")
        self.last_msc = 0        # newest tick taken, and how many MT5 ticks at that millisecond
        self.same_msc = 0
        self.ops = None  # the EMA 9/21 operations, refreshed by the reader thread
        self.next_ops = 0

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
        """Reads the closed hourly bars from MT5 and works out the EMA 9/21 operations. Runs in the reader thread."""
        with self.lock:
            symbol = self.symbol
        rates = self.mt5.copy_rates_range(symbol, self.mt5.TIMEFRAME_H1, OPS_FROM, datetime.now(timezone.utc))
        info = self.mt5.symbol_info(symbol)
        if rates is None or len(rates) < OPS_WARMUP + 2 or info is None:
            return
        rates = rates[:-1]  # the newest bar is still forming
        times = [int(t) * 1000 for t in rates["time"].tolist()]
        trades, open_trade, pending, fast, slow = ema_rules(
            times, rates["open"].tolist(), rates["high"].tolist(), rates["low"].tolist(),
            rates["close"].tolist(), rates["spread"].tolist(), info.point)
        cut = max(0, len(times) - OPS_EMA_HOURS)
        payload = {
            "ready": True, "symbol": symbol, "updated_ms": int(time.time() * 1000), "last_bar_ms": times[-1],
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r] for e, p, s, x, q, r in trades],
            "open": None if open_trade is None else {
                "entry_ms": open_trade[0], "entry": round(open_trade[1], 3), "stop": round(open_trade[2], 3)},
            "pending": pending,
            "ema": {"ms": times[cut:], "fast": [round(v, 4) for v in fast[cut:]], "slow": [round(v, 4) for v in slow[cut:]]},
            "stats": {
                "all": ops_stats(trades),
                "in_sample": ops_stats([t for t in trades if t[0] < OPS_SPLIT_MS]),
                "out_of_sample": ops_stats([t for t in trades if t[0] >= OPS_SPLIT_MS]),
            },
        }
        with self.lock:
            if symbol == self.symbol:  # the symbol may have changed while this ran
                self.ops = payload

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
            return self._send(200, (HERE / "live.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path == "/stream":
            return self._stream()
        if parsed.path == "/api/week":
            return self._week(parsed.query)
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
    Handler.feed = LiveFeed(mt5)
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    print(f"Loading the last {HISTORY_DAYS} days of {Handler.feed.symbol} ticks, then following live.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
