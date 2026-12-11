r"""The Live Lab chart on the MT5 live feed.

The chart's values come from the feed that MT5-LiveTimeChart describes in MT5_FEED_BRIEF.md. The MetaTrader5 package
is not used here:

  the week   the closed M1 bars in python\data\XAUUSDm_M1_history.csv, read with feed_spec.load_history()
  the live   the shared-memory block Local\MT5LIVE_XAUUSDm_M1, read with live_feed.LiveFeed.read_all() and waited on
             with open_wake(), so the program wakes once per write

The program is read-only. It never sends orders and never writes to MT5 or to the shared memory. It serves the chart
page (index.html) to this PC only, on 127.0.0.1, and sends the feed to the page over Server-Sent Events.

Run chart_connection.bat, or:  python chart_connection.py
"""

import json
import queue
import re
import struct
import sys
import threading
import time
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
FEED_PYTHON = Path(r"C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\python")
sys.path.insert(0, str(FEED_PYTHON))
import feed_spec  # noqa: E402  the brief's specification: the week file and the status words
import live_feed as lf  # noqa: E402  the brief's reader: copies the block safely and decodes it

SYMBOL = "XAUUSDm"
TIMEFRAME = "M1"
FEED_NAME = feed_spec.DEFAULT_NAME  # Local\MT5LIVE_XAUUSDm_M1
PORTS = range(8796, 8806)           # the first free port of these is used
HOST_NAME = "live-lab.localhost"
WAIT_MS = 500                       # the longest wait for a write before the status is checked again
KEEP_TICKS = 200                    # the newest ticks kept here; the page keeps its own, longer list
STYLES_PATH = HERE / "styles.json"  # the same shape styles as app.py, so the two pages agree
STYLES_LOCK = threading.Lock()
STYLE_NAME = re.compile(r"^[a-z0-9-]{1,40}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_STYLES = 100
NOTES = {
    "live": "",
    "STALE": "The feeder has not written for more than 5 seconds. Check that live_feed.bat feeder is running and MT5 is open.",
    "STOPPED": "The feeder stopped cleanly. Start it again with live_feed.bat feeder.",
    "waiting": "Waiting for the feeder. Open MT5 and sign in, then start live_feed.bat feeder (menu 1).",
}


# ---------------------------------------------------------------------------
# Shape styles: the same rules as app.py, in the same styles.json file.
# ---------------------------------------------------------------------------
def number(value, low, high):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def clean_styles(data):
    """The styles if every one is valid, otherwise ValueError."""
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


# ---------------------------------------------------------------------------
# The week, for the page: one binary block, read by the page as Float64 columns.
# ---------------------------------------------------------------------------
def week_bytes(bars):
    """An 8-byte bar count, then six columns of float64, oldest bar first: time (seconds, broker clock), open, high,
    low, close and tick volume."""
    out = [struct.pack("<Q", len(bars))]
    for key in ("time", "open", "high", "low", "close", "tick_volume"):
        out.append(array("d", (float(bar[key]) for bar in bars)).tobytes())
    return b"".join(out)


def bar_dict(bar):
    return {"time": bar.time, "open": bar.open, "high": bar.high, "low": bar.low,
            "close": bar.close, "volume": bar.tick_volume}


def tick_dict(tick):
    return {"seq": tick.seq, "time_msc": tick.time_msc, "bid": tick.bid, "ask": tick.ask}


def quote_dict(quote):
    return {"bid": quote.bid, "ask": quote.ask, "spread_points": quote.spread_points, "time_msc": quote.time_msc}


def close_feed(feed, wake):
    """Lets go of the block and its wake-up signal. Returns (None, None) so the caller can clear both."""
    if wake is not None:
        wake.close()
    if feed is not None:
        feed.close()
    return None, None


class Feed:
    """The page's view of the feed: the status, the quote, the forming bar, the closed bars after the week, and the
    newest ticks. One watcher thread reads the block; each page listener is sent only what changed."""

    def __init__(self, week_last_time):
        self.lock = threading.Lock()
        self.listeners = set()
        self.last_bar_time = week_last_time  # seconds: the week's last bar; newer closed bars are sent
        self.bars = []                       # closed bars after the week, oldest first (time in seconds)
        self.ticks = []                      # the newest ticks, oldest first
        self.last_seq = 0                    # the newest tick sent
        self.status = "waiting"
        self.quote = None
        self.forming = None
        self.digits = 3
        self.published_utc = 0

    def message(self, reset, closed, ticks):
        """One message for the page. Call it with the lock held."""
        return {
            "type": "feed", "reset": reset, "status": self.status, "note": NOTES[self.status],
            "symbol": SYMBOL, "timeframe": TIMEFRAME, "digits": self.digits,
            "published_utc": self.published_utc, "sent_ms": int(time.time() * 1000),
            "quote": self.quote, "forming": self.forming, "closed": closed, "ticks": ticks,
        }

    def add_listener(self):
        """A new page is sent the whole state first (reset, with every bar and tick kept), then each change."""
        listener = queue.Queue(maxsize=500)
        with self.lock:
            listener.put(self.message(True, list(self.bars), list(self.ticks)))
            self.listeners.add(listener)
        return listener

    def remove_listener(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def change(self, status, quote, forming, published_utc, digits, reset=False, new_bars=(), new_ticks=()):
        """Stores the state, and sends one message when the page would show something new. Call with the lock held."""
        changed = (reset or bool(new_bars) or bool(new_ticks) or status != self.status
                   or quote != self.quote or forming != self.forming)
        if status != self.status:
            print(f"{time.strftime('%H:%M:%S')}  feed: {status}", flush=True)
        self.status, self.quote, self.forming = status, quote, forming
        self.published_utc, self.digits = published_utc, digits
        if not changed:
            return
        message = self.message(reset, list(new_bars), list(new_ticks))
        for listener in list(self.listeners):
            try:
                listener.put_nowait(message)
            except queue.Full:
                self.listeners.discard(listener)  # that page fell behind; it reconnects and gets the state again

    def apply(self, snap, tks):
        """Takes one consistent copy of the block (the quote, the bars and the ticks from that copy) and sends the
        changes: the closed bars after the week, the new ticks, the quote and the forming bar."""
        status = feed_spec.status_of(snap)  # live, STALE or STOPPED: the brief's words
        with self.lock:
            reset = False
            if tks.newest_seq < self.last_seq:  # the feeder started again, so its tick numbers start over
                self.last_seq = 0
                self.ticks = []
                reset = True
            new_bars = [bar_dict(bar) for bar in snap.closed if bar.time > self.last_bar_time]
            if new_bars:
                self.last_bar_time = new_bars[-1]["time"]
                self.bars.extend(new_bars)
            new_ticks = [tick_dict(tick) for tick in tks.rows if tick.seq > self.last_seq]
            if new_ticks:
                self.last_seq = new_ticks[-1]["seq"]
                self.ticks = (self.ticks + new_ticks)[-KEEP_TICKS:]
            quote = quote_dict(snap.quote) if snap.quote.bid > 0 else None
            forming = bar_dict(snap.forming) if snap.forming.time > 0 else None
            self.change(status, quote, forming, snap.published_utc, snap.digits, reset, new_bars, new_ticks)

    def waiting(self):
        """No feeder is writing: the page is told, and keeps the bars it has."""
        with self.lock:
            self.change("waiting", None, None, 0, self.digits)

    def watch(self):
        """Keeps the block open and waits for its writes. Runs in its own thread for as long as the program runs."""
        feed = wake = None
        while True:
            try:
                if feed is None:
                    feed = lf.LiveFeed(FEED_NAME)  # raises FeedNotRunning while no feeder is writing
                    wake = feed.open_wake()
                wake.wait(WAIT_MS)                 # returns at each write, or after WAIT_MS to check the status
                time.sleep(0.05)                   # a burst of writes is read once
                snap, tks = feed.read_all()
                self.apply(snap, tks)
            except lf.FeedNotRunning:
                feed, wake = close_feed(feed, wake)
                self.waiting()
                time.sleep(0.5)
            except Exception as error:             # a brief problem with the block must not stop the page's feed
                feed, wake = close_feed(feed, wake)
                print(f"Feed problem: {error}", flush=True)
                self.waiting()
                time.sleep(1)


# ---------------------------------------------------------------------------
# The web server: the page, the week, the live stream and the shape styles. Read-only apart from the styles file.
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    feed = None
    week = b""
    allowed_hosts = set()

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
            self.wfile.write(b"retry: 1000\n\n")
            while True:
                try:
                    message = listener.get(timeout=10)
                    self.wfile.write(f"data: {json.dumps(message)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionError, OSError):
            pass
        finally:
            self.feed.remove_listener(listener)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden: open the chart from its own address", "text/plain; charset=utf-8")
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/stream":
            return self._stream()
        if path == "/api/history":
            return self._send(200, self.week, "application/octet-stream")
        if path == "/api/styles":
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
        except ValueError as error:
            return self._json(400, {"error": str(error)})
        return self._json(404, {"error": "Not found."})


class OwnPortServer(ThreadingHTTPServer):
    # Refuse to share the port: on Windows the default lets two apps take one port without an error.
    allow_reuse_address = False
    daemon_threads = True


def main():
    if sys.byteorder != "little":
        raise SystemExit("The page reads little-endian numbers, and this PC is not little-endian.")
    try:
        bars, _meta = feed_spec.load_history()
    except FileNotFoundError:
        raise SystemExit("The week file is missing. Start the history first: live_feed.bat history (menu 2).") from None
    if not bars:
        raise SystemExit("The week file has no bars. Start the history first: live_feed.bat history (menu 2).")
    server = None
    for port in PORTS:
        try:
            server = OwnPortServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"Ports {PORTS[0]} to {PORTS[-1]} are all in use. Close the other chart window and try again.")
    Handler.allowed_hosts = {f"{HOST_NAME}:{port}", f"127.0.0.1:{port}", f"localhost:{port}"}
    Handler.feed = Feed(bars[-1]["time"])
    Handler.week = week_bytes(bars)
    threading.Thread(target=Handler.feed.watch, daemon=True).start()
    print(f"Week: {len(bars)} closed {TIMEFRAME} bars, {feed_spec.broker_time(bars[0]['time'])} to "
          f"{feed_spec.broker_time(bars[-1]['time'])} (broker time).", flush=True)
    print(f"Feed: {FEED_NAME}", flush=True)
    print(f"Open http://127.0.0.1:{port}/  (close this window to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
