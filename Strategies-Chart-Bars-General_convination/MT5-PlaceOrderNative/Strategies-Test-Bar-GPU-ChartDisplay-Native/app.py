"""Live Lab: XAUUSD ticks from MT5, drawn as a live chart.

It attaches to the signed-in MT5 terminal, loads every tick of the last HISTORY_DAYS days,
then asks MT5 for new ticks every POLL_SECONDS and streams them to the page as they come.
The ticks are kept in memory only; nothing is saved except styles.json (your shape styles).
It never trades itself: the order placer sends its requests to the order hub (ORDER_HUB_URL), which places the orders.
"""

import json
import os
import queue
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from array import array
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("LIVE_LAB_PORT", "8785"))  # the bat file picks a free port; 8775 and 8781 belong to other projects
# Which MetaTrader terminal to attach to: the one in MT5_TERMINAL_PATH (its terminal64.exe), or the default when empty.
# A second terminal runs from its own folder, so the chart for it names that folder's terminal64.exe.
MT5_TERMINAL = os.environ.get("MT5_TERMINAL_PATH", "")


def mt5_attach(mt5):
    """Attaches to the MetaTrader terminal named by MT5_TERMINAL_PATH, or to the default terminal when it is empty."""
    return mt5.initialize(MT5_TERMINAL) if MT5_TERMINAL else mt5.initialize()


HOST_NAME = "live-lab.localhost"
SYMBOLS = ("XAUUSDm", "XAUUSDz", "XAUUSD247m")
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
        self.orders = None  # the newest orders message (see OrderFeed); every new page gets it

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
            if self.orders is not None:
                listener.put(self.orders)
            self.listeners.add(listener)
        return listener

    def remove_listener(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def set_orders(self, message):
        with self.lock:
            self.orders = message
            self._publish(message)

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
        if not len(times):
            # MT5 can answer with no ticks while it is still loading its history. Do not mark the history as loaded:
            # the reader tries again, so the chart fills in once MT5 has the ticks.
            raise RuntimeError(f"MT5 gave no ticks for {symbol} yet; trying again")
        print(f"Loaded {len(times)} ticks of {symbol}", flush=True)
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
            mt5_attach(self.mt5)
            info = self.mt5.terminal_info()
        self.connected = bool(info and info.connected)
        # The account amount, for display only: read from MT5, never used to place or close anything.
        account = self.mt5.account_info()
        account_view = None
        if account is not None:
            account_view = {"balance": account.balance, "equity": account.equity, "profit": account.profit,
                            "currency": account.currency}
        with self.lock:
            self._publish({
                "type": "status", "symbol": self.symbol, "connected": self.connected,
                "ping_ms": round(info.ping_last / 1000, 1) if info else None,
                "loaded": self.loaded.is_set(), "count": len(self.times), "account": account_view,
            })

    def run(self):
        while True:
            try:
                if self.needs_load:
                    self.needs_load = False
                    self.mt5.symbol_select(self.symbol, True)
                    self.load_history()
                else:
                    self.poll()
                if time.time() >= self.next_status:
                    self.next_status = time.time() + STATUS_SECONDS
                    self.status()
                time.sleep(POLL_SECONDS)
            except Exception as error:  # keep trying through a brief MT5 problem
                print(f"Reader problem: {error}", flush=True)
                if not self.loaded.is_set():
                    self.needs_load = True  # the history did not finish loading; load it again
                time.sleep(1)


# ---- Orders from the order page ---------------------------------------------
# The order page's hub (hub.py, started by Start-Bridge-Hub.bat) lists this PC's orders at /api/orders. This
# program reads that list every ORDER_SECONDS, sends the pages each change, and never sends the hub anything.
# The hub is on this PC, so these requests never go through a proxy.
ORDER_HUB_URL = os.environ.get("ORDER_HUB_URL", "http://127.0.0.1:8793").rstrip("/")   # the native order window
ORDER_SECONDS = 0.5      # how often the hub is asked
ORDER_TIMEOUT = 2.0      # seconds to wait for the hub before it counts as not reachable
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# The order placer on the page sends its requests through this server to the order hub, which places the orders.
# Only the hub's order routes are passed on; the chart adds no rules of its own.
HUB_ROUTES = ("/api/results",)   # the chart only reads the placed orders; orders are placed in GoldOrderApp.exe


def hub_route_allowed(path):
    return path in HUB_ROUTES


def forward_to_hub(method, path, payload=None, base=None):
    """Sends one request to the order hub. Returns (status, body bytes); an unreachable hub is a 503 answer."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request((base or ORDER_HUB_URL) + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with NO_PROXY.open(request, timeout=ORDER_TIMEOUT) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:       # the hub answered with a refusal: pass it on as it is
        return error.code, error.read()
    except OSError as error:
        return 503, json.dumps({"error": f"The order hub is not answering ({error})."}).encode("utf-8")


def order_message(view):
    """The orders message for the pages, from the hub's answer. Times are epoch milliseconds, the clock of the
    ticks (MT5 server time, as the hub gives it), so each order sits at the same time as the ticks around it."""
    def ms(seconds):
        return int(seconds) * 1000 if seconds else None

    def order(item):
        return {
            "ticket": item.get("ticket"), "side": item.get("side"), "lot": item.get("lots"),
            "opened": ms(item.get("open_at")), "open_price": item.get("open_price"),
            "stop": item.get("stop_loss"), "take": item.get("take_profit"),
            "closed": ms(item.get("close_at")), "close_price": item.get("close_price"),
            "earned": item.get("profit"), "comment": item.get("comment"),
        }

    rows = [item for item in view.get("orders", []) if isinstance(item, dict)]
    return {
        "type": "orders", "hub": True,
        "symbol": view.get("symbol"), "marked": view.get("marked"),
        "account": view.get("account"), "account_is_demo": view.get("account_is_demo"),
        "trades_fresh": bool(view.get("trades_fresh")),
        "open": [order(item) for item in rows if item.get("state") == "open"],
        "closed": [order(item) for item in rows if item.get("state") == "closed"],
    }


def offline_message(reason):
    return {"type": "orders", "hub": False, "reason": reason, "open": [], "closed": []}


class OrderFeed:
    """Asks the order page's hub for its orders every ORDER_SECONDS, and sends the pages each change."""

    def __init__(self, feed, base_url=ORDER_HUB_URL):
        self.feed = feed
        self.url = base_url + "/api/orders"
        self.sent = None  # the last message sent: a message is sent only when it changes

    def poll_once(self):
        try:
            with NO_PROXY.open(self.url, timeout=ORDER_TIMEOUT) as reply:
                message = order_message(json.loads(reply.read().decode("utf-8")))
        except (OSError, ValueError, TypeError, AttributeError) as error:
            message = offline_message(str(error))
        if message != self.sent:
            self.sent = message
            self.feed.set_orders(message)
        return message

    def run(self):
        while True:
            try:
                self.poll_once()
            except Exception as error:  # keep polling; say what failed
                print(f"Orders problem: {error}", flush=True)
            time.sleep(ORDER_SECONDS)


# ---- Orders from the shared block (SHARED-MEMORY-V4.md) -------------------------------------------------------
# The EA writes the orders into the block. This program reads the block and sends the pages each change as soon as
# the EA has written it. It only reads. ORDER_SOURCE=hub uses the order hub's HTTP path instead.
ORDER_BLOCK_NAME = os.environ.get("ORDER_BLOCK_NAME", "Local\\NativeOrderBridgeV4")
ORDER_BLOCK_PATH = os.environ.get("ORDER_BLOCK_PATH", str(HERE))
MARKET_MAX_AGE = 3.0      # seconds without a market write before the EA counts as not running
MARKED = {1: "DEMO", 2: "REAL"}
SIDE_TEXT = {1: "buy", 2: "sell"}
try:
    if ORDER_BLOCK_PATH not in sys.path:
        sys.path.insert(0, ORDER_BLOCK_PATH)
    from bridge import now_us
    from bridge4 import Bridge4
except ImportError:       # the order project is not next to this one: the hub path still works
    Bridge4 = None


def _when(seconds):
    return int(seconds) * 1000 if seconds else None


def _order_row(item, closed, market=None):
    row = {"ticket": item["ticket"], "side": SIDE_TEXT.get(int(item["side"])), "lot": round(item["volume"], 2),
           "opened": _when(item["open_time"]), "open_price": item["open_price"], "stop": item["sl"] or None,
           "take": item["tp"] or None, "earned": item["profit"], "comment": item["comment"]}
    if closed:
        row["closed"] = _when(item["close_time"])
        row["close_price"] = item["close_price"] or None
    elif market is not None:    # the price it would close at now: the bid for a buy, the ask for a sell
        row["price_now"] = market["bid"] if row["side"] == "buy" else market["ask"]
    return row


class BlockFeed:
    """Reads the order block and sends the pages each change, as soon as the EA has written it."""

    def __init__(self, feed, name=ORDER_BLOCK_NAME):
        self.feed = feed
        self.block = Bridge4(name, writer=False)
        self.key = None           # what the last message was built from; a message is sent only when it changes
        self.orders_seq = None
        self.closed_seq = None
        self.open_rows = []
        self.closed_rows = []

    def poll_once(self):
        block = self.block
        if not block.layout_ok():
            key = ("not open",)
            if key != self.key:
                self.key = key
                self.feed.set_orders({"type": "orders", "hub": False, "source": "block",
                                      "reason": "the EA has not opened the order block", "open": [], "closed": []})
            return
        market = block.market()
        seq = block.seq_snapshot()
        fresh = bool(market["updated_us"]) and (now_us() - market["updated_us"]) / 1e6 <= MARKET_MAX_AGE
        if seq["orders"] != self.orders_seq:
            self.open_rows = block.orders()
            self.orders_seq = seq["orders"]
        # With open orders, the price now is part of the key: a new tick sends the page the new price at once.
        price_key = (market["bid"], market["ask"]) if self.open_rows else None
        key = (seq["orders"], seq["closed"], seq["params"], market["symbol"], market["account"], market["demo"],
               fresh, market["ea_started"], price_key)
        if key == self.key:
            return
        if seq["closed"] != self.closed_seq:
            self.closed_rows = block.closed()
            self.closed_seq = seq["closed"]
        _, values = block.read_params()
        message = {
            "type": "orders", "hub": True, "source": "block", "symbol": market["symbol"],
            "marked": MARKED.get(int(values["environment"])) if values["trading_enabled"] >= 0.5 else None,
            "account": int(market["account"]) or None, "account_is_demo": bool(market["demo"]),
            "trades_fresh": fresh,
            "open": [_order_row(item, False, market) for item in self.open_rows],
            "closed": [_order_row(item, True) for item in self.closed_rows],
            "block": {"orders_updated_us": block.section_updated_us("orders"),
                      "closed_updated_us": block.section_updated_us("closed"), "seen_us": now_us()},
        }
        self.key = key
        self.feed.set_orders(message)

    def run(self):
        while True:
            try:
                self.poll_once()
            except Exception as error:      # keep reading through a brief problem; say what failed
                print(f"Order block problem: {error}", flush=True)
            time.sleep(0.001)


def log_to_hub(action, detail, result, message=""):
    """Sends one chart action to the hub's record, in the background: the chart never waits for it."""
    def send():
        try:
            body = json.dumps({"source": "chart", "action": action, "detail": detail, "result": result,
                               "message": message}).encode("utf-8")
            request = urllib.request.Request(f"{ORDER_HUB_URL}/api/log", data=body, method="POST",
                                             headers={"Content-Type": "application/json"})
            NO_PROXY.open(request, timeout=ORDER_TIMEOUT).close()
        except OSError:
            pass
    threading.Thread(target=send, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    feed = None
    allowed_hosts = {f"{HOST_NAME}:{PORT}", f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    # A message is a few small writes: send each at once, not after the previous one is acknowledged (the stream).
    disable_nagle_algorithm = True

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

    def _hub(self, method, path, query="", payload=None):
        """Passes one order request to the order hub. Routes that are not the hub's order routes are refused."""
        if not hub_route_allowed(path):
            return self._json(404, {"error": "Not found."})
        code, body = forward_to_hub(method, path + (f"?{query}" if query else ""), payload)
        return self._send(code, body, "application/json")

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "Not allowed."})
        parsed = urlparse(self.path)
        if parsed.path.startswith("/hub/"):
            return self._hub("GET", parsed.path[len("/hub"):], parsed.query)
        if parsed.path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if parsed.path == "/stream":
            return self._stream()
        if parsed.path == "/api/week":
            return self._week(parsed.query)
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
            if self.path.startswith("/hub/"):
                return self._json(404, {"error": "The chart does not place orders. Use GoldOrderApp.exe."})
            if self.path == "/api/styles":
                saved = save_styles(payload)
                log_to_hub("styles", {"names": sorted(payload)[:20]}, "saved")
                return self._json(200, saved)
            if self.path == "/api/symbol":
                if not isinstance(payload, dict):
                    raise ValueError("Bad request.")
                self.feed.set_symbol(payload.get("symbol"))
                log_to_hub("symbol", {"symbol": self.feed.symbol}, "ok")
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

    if not mt5_attach(mt5):
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Is Live Lab already open in another window?") from None
    # The first gold symbol this MetaTrader terminal has: XAUUSDm, or XAUUSDz on a broker that uses that name.
    Handler.feed = LiveFeed(mt5, next((s for s in SYMBOLS if mt5.symbol_info(s) is not None), SYMBOLS[0]))
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    if os.environ.get("ORDER_SOURCE", "block") == "hub" or Bridge4 is None:
        orders = OrderFeed(Handler.feed)
        threading.Thread(target=orders.run, daemon=True).start()
        print(f"Orders: reading {orders.url}", flush=True)
    else:
        blockfeed = BlockFeed(Handler.feed)
        threading.Thread(target=blockfeed.run, daemon=True).start()
        print(f"Orders: reading the shared block {ORDER_BLOCK_NAME} (no files)", flush=True)
    log_to_hub("chart", {"port": PORT}, "started")
    print(f"Loading the last {HISTORY_DAYS} days of {Handler.feed.symbol} ticks, then following live.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
