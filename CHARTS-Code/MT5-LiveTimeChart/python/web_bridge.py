r"""Web bridge: the display channel of the live MT5 feed, for the browser chart.

    python web_bridge.py                 # Local\MT5LIVE_XAUUSDm_M1 at http://127.0.0.1:8765/
    python web_bridge.py --port 8800     # another port

The feed has two channels, and both carry the same data:
  - the calculation channel is the shared-memory block itself (Local\MT5LIVE_XAUUSDm_M1). Programs on this
    PC read it directly (live_feed.LiveFeed). Nothing in this file is on that path;
  - the display channel is this program. It reads the same block, once per write, the way any reader does,
    and sends each new state to the chart page over Server-Sent Events.

A browser cannot open Windows shared memory, which is why the display channel needs this program. It never
writes to the block. The chart is the page in web/ (index.html, chart.js, chart_math.js), and all of its
arithmetic runs in the browser. The state it sends is the whole feed: every closed bar the feeder holds and
every stored tick, with a schema number (SCHEMA) so readers can tell the format.

The server listens on 127.0.0.1 only, and it refuses a request whose Host header is not that address, so a
web page from another site cannot read the feed through it.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import sys
import threading
import time
import urllib.parse
from typing import Callable, Sequence

from live_feed import Bar, FeedError, FeedNotRunning, LiveFeed, Snapshot, Tick, TickSnapshot
from read_live import STALE_AFTER_S, TF_NAMES

DEFAULT_NAME = r"Local\MT5LIVE_XAUUSDm_M1"
HOST = "127.0.0.1"
PORT = 8765
SCHEMA = 1              # version of the JSON message (INTERFACE.md); the block has its own version (2)
IDLE_MS = 250           # the bridge sleeps at most this long between checks of the feed
RECONNECT_S = 0.5       # pause between attempts to open the feed while the feeder is away
WRITE_GRACE_S = 1.0     # the writer's timestamp counts whole seconds, so allow this much more
HEARTBEAT_S = 15.0      # an idle stream sends a comment this often, so a closed page is noticed
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/chart.js": ("chart.js", "text/javascript; charset=utf-8"),
    "/chart_math.js": ("chart_math.js", "text/javascript; charset=utf-8"),
    "/tests.html": ("tests.html", "text/html; charset=utf-8"),
}


def is_fresh(snap: Snapshot, now_s: float) -> bool:
    """True when the feeder wrote recently enough. Its heartbeat keeps this true while it runs."""
    return now_s - snap.published_utc <= STALE_AFTER_S + WRITE_GRACE_S


def status_of(snap: Snapshot | None, connected: bool, now_s: float) -> str:
    """The word the page shows, with the same words the other readers use: waiting, STOPPED, STALE, live."""
    if snap is None:
        return "waiting"
    if not snap.running:
        return "STOPPED"
    if not connected or not is_fresh(snap, now_s):
        return "STALE"
    return "live"


def bar_json(b: Bar) -> dict:
    return {"t": b.time, "o": b.open, "h": b.high, "l": b.low, "c": b.close, "v": b.tick_volume}


def tick_json(t: Tick) -> dict:
    return {"seq": t.seq, "msc": t.time_msc, "bid": t.bid, "ask": t.ask, "vol": t.volume}


def feed_message(status: str, note: str, snap: Snapshot | None, ticks: TickSnapshot | None,
                 feeder_to_bridge_ms: float | None, sent_ms: float) -> dict:
    """Everything the page draws, as one JSON-ready dict. Without a snapshot only status and note are set.

    The whole feed goes in: every closed bar the feeder holds (oldest first, the last one is the newest) and
    every stored tick (oldest first), so the display shows the same data a direct reader gets.
    """
    message = {
        "schema": SCHEMA,
        "status": status,
        "note": note,
        "sent_ms": sent_ms,
        "feeder_to_bridge_ms": feeder_to_bridge_ms if status == "live" else None,
        "symbol": None,
        "timeframe": None,
        "digits": 0,
        "point": 0.0,
        "publishes": 0,
        "published_utc": 0,
        "newest_seq": 0,
        "quote": None,
        "forming": None,
        "bars": [],
        "ticks": [],
    }
    if snap is None:
        return message
    q = snap.quote
    message.update({
        "symbol": snap.symbol,
        "timeframe": TF_NAMES.get(snap.timeframe, str(snap.timeframe)),
        "digits": snap.digits,
        "point": snap.point,
        "publishes": snap.publishes,
        "published_utc": snap.published_utc,
        "newest_seq": ticks.newest_seq if ticks else 0,
        "quote": {"bid": q.bid, "ask": q.ask, "spread_points": q.spread_points, "time_msc": q.time_msc},
        "forming": bar_json(snap.forming),
        "bars": [bar_json(b) for b in snap.closed],
        "ticks": [tick_json(t) for t in (ticks.rows if ticks else [])],
    })
    return message


class FeedBridge:
    """Holds one read-only connection to the feed and publishes each new state to the chart pages.

    A background thread sleeps on the feeder's wake-up signal, reads the block once per write, and
    publishes the result: a version number and its JSON. A page waits for a version newer than the one
    it has, so each write reaches every open page once and nothing is polled.
    """

    def __init__(self, name: str,
                 open_feed: Callable[[str], LiveFeed] = LiveFeed,
                 wall: Callable[[], float] = time.time) -> None:
        self.name = name
        self._open_feed = open_feed
        self._wall = wall
        self._feed: LiveFeed | None = None
        self._wake = None
        self._snap: Snapshot | None = None      # the last data read; kept while the feeder is away
        self._ticks: TickSnapshot | None = None
        self._delay_ms: float | None = None     # feeder write to this bridge's read, on this PC
        self._reads = 0
        self._note = f"waiting for the feeder ({name})"
        self._published_key: tuple | None = None
        self._cond = threading.Condition()
        self._version = 0
        self._body = b""
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="feed-bridge", daemon=True)

    # --- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        self._publish()
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        with self._cond:
            self._cond.notify_all()

    @property
    def stopping(self) -> bool:
        return self._stopping.is_set()

    # --- what the pages read -----------------------------------------------

    def latest(self) -> tuple[int, bytes]:
        with self._cond:
            return self._version, self._body

    def wait_for_change(self, version: int, timeout_s: float) -> tuple[int, bytes]:
        """Wait until the state is newer than `version`, the timeout passes, or the bridge stops."""
        with self._cond:
            self._cond.wait_for(lambda: self._version != version or self._stopping.is_set(), timeout_s)
            return self._version, self._body

    # --- the feed -----------------------------------------------------------

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                if self._feed is None:
                    self._connect()
                    self._publish()
                    if self._feed is None:
                        self._stopping.wait(RECONNECT_S)
                else:
                    self._follow()
            except Exception as exc:                # keep the pages informed, and keep trying
                self._note = f"bridge error: {exc}"
                self._close_feed()
                self._publish()
                self._stopping.wait(RECONNECT_S)
        self._close_feed()

    def _connect(self) -> None:
        try:
            feed = self._open_feed(self.name)
        except FeedNotRunning:
            self._note = f"waiting for the feeder ({self.name})"
            return
        except (FeedError, OSError) as exc:
            self._note = str(exc)
            return
        try:
            wake = feed.open_wake()
        except (FeedError, OSError) as exc:
            feed.close()
            self._note = str(exc)
            return
        self._feed, self._wake = feed, wake
        self._note = ""
        self._pull()

    def _follow(self) -> None:
        """Sleep until the feeder writes (at most IDLE_MS), then read it. Let go of a feeder that went silent."""
        if self._wake.wait(IDLE_MS):
            self._pull()
        elif self._snap is not None and not is_fresh(self._snap, self._wall()):
            self._note = f"no write from the feeder for {STALE_AFTER_S:.0f} s"
            self._close_feed()
        self._publish()

    def _pull(self) -> None:
        try:
            snap, ticks = self._feed.read_all()     # quote, bars and ticks from one consistent copy
        except FeedError as exc:
            self._note = str(exc)
            return
        self._snap, self._ticks = snap, ticks
        self._delay_ms = (time.perf_counter_ns() - ticks.publish_ns) / 1e6 if ticks.publish_ns else None
        self._reads += 1
        self._note = ""
        if not snap.running:                        # the feeder stopped cleanly: keep the picture, let go
            self._note = "the feeder stopped; waiting for a new one"
            self._close_feed()

    def _close_feed(self) -> None:
        if self._wake is not None:
            self._wake.close()
            self._wake = None
        if self._feed is not None:
            self._feed.close()
            self._feed = None

    # --- publishing ---------------------------------------------------------

    def _status(self) -> str:
        return status_of(self._snap, self._feed is not None, self._wall())

    def _publish(self) -> None:
        """Publish a new state only when something changed: a new read, a new status or a new note."""
        status = self._status()
        key = (status, self._note, self._reads)
        if key == self._published_key:
            return
        self._published_key = key
        message = feed_message(status, "" if status == "live" else self._note, self._snap, self._ticks,
                               self._delay_ms, self._wall() * 1000.0)
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        with self._cond:
            self._version += 1
            self._body = body
            self._cond.notify_all()


def host_allowed(host: str | None, port: int) -> bool:
    """Only this server's own names, 127.0.0.1 or localhost with this port. Anything else is refused."""
    return host is not None and host.lower() in {f"127.0.0.1:{port}", f"localhost:{port}"}


class BridgeServer(http.server.ThreadingHTTPServer):
    """Serves the chart pages and the state stream on 127.0.0.1. Each open page holds one thread."""

    daemon_threads = True
    allow_reuse_address = False      # on Windows, address reuse would let a second bridge share the port

    def __init__(self, address: tuple[str, int], bridge: FeedBridge) -> None:
        self.bridge = bridge
        super().__init__(address, BridgeHandler)


class BridgeHandler(http.server.BaseHTTPRequestHandler):
    server_version = "MT5WebBridge/1.0"

    def log_message(self, format: str, *args: object) -> None:      # keep the console window quiet
        return

    def do_GET(self) -> None:
        port = self.server.server_address[1]
        if not host_allowed(self.headers.get("Host"), port):
            self._send(403, "text/plain; charset=utf-8", f"forbidden: open http://127.0.0.1:{port}/".encode())
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/stream":
            self._stream()
        elif path == "/api/state":
            _, body = self.server.bridge.latest()
            self._send(200, "application/json; charset=utf-8", body)
        elif path in PAGES:
            name, content_type = PAGES[path]
            with open(os.path.join(WEB_DIR, name), "rb") as page:
                self._send(200, content_type, page.read())
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _stream(self) -> None:
        bridge = self.server.bridge
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        version = -1
        try:
            self.wfile.write(b"retry: 1000\n\n")
            while not bridge.stopping:
                newer, body = bridge.wait_for_change(version, HEARTBEAT_S)
                if newer != version:
                    version = newer
                    self.wfile.write(b"data: " + body + b"\n\n")
                else:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return                                  # the page was closed or reloaded


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the live MT5 feed to the chart page in the browser.")
    parser.add_argument("--name", default=DEFAULT_NAME, help="shared-memory name (default: %(default)s)")
    parser.add_argument("--port", type=int, default=PORT,
                        help="port on 127.0.0.1 (default: %(default)s)")
    args = parser.parse_args(argv)
    bridge = FeedBridge(args.name)
    try:
        server = BridgeServer((HOST, args.port), bridge)
    except OSError as exc:
        print(f"error: cannot listen on {HOST}:{args.port} ({exc}). Another web bridge may be running: "
              "close it, or start this one with --port.", file=sys.stderr)
        return 3
    bridge.start()
    print(f"MT5 web chart: http://{HOST}:{args.port}/   (close this window or press Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
