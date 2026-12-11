"""Data hub: reads the MT4 exporter file and serves candles on localhost (read-only).

Run:  python hub.py [config.json]
- On start: loads closed bars from the database, then the MT4 history export (if present).
- While running: reads new ticks from the MT4 exporter, builds candles, and saves each closed bar.
- Keeps a rolling window (history_days) and prunes older bars.
Clients: GET /api/status, GET /api/candles?tf=M1|M5|M15|M30|H1[&limit=N].
The hub never writes to the MT4 files and never sends orders.
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from candles import Bar, FeedCandles, TIMEFRAMES
from store import CandleStore

REQUIRED = ["symbol", "timeframes", "mt4_export_file", "mt4_history_file", "history_days", "hub"]
HERE = os.path.dirname(os.path.abspath(__file__))
PRUNE_EVERY = 60  # seconds


def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    missing = [k for k in REQUIRED if k not in cfg]
    if missing:
        raise SystemExit(f"config missing fields: {missing}")
    if "<id>" in cfg["mt4_export_file"]:
        raise SystemExit("set mt4_export_file to the real MT4 path in config.json")
    bad = [tf for tf in cfg["timeframes"] if tf not in TIMEFRAMES]
    if bad:
        raise SystemExit(f"unknown timeframes in config: {bad}")
    return cfg


class FileTail:
    """Reads only complete new lines; survives the file being truncated or missing."""

    def __init__(self, path):
        self.path = path
        self.offset = 0

    def read_new(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []  # exporter not running yet
        if size < self.offset:
            self.offset = 0  # file was reset
        if size == self.offset:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            data = f.read()
        end = data.rfind(b"\n")
        if end < 0:
            return []  # no complete line yet
        self.offset += end + 1
        rows = []
        for raw in data[: end + 1].decode("ascii", errors="ignore").splitlines():
            parts = raw.split(",")
            if len(parts) != 3 or not parts[0].isdigit():
                continue  # header or malformed line
            try:
                rows.append((int(parts[0]), float(parts[1]), float(parts[2])))
            except ValueError:
                continue
        return rows


class SnapshotReader:
    """Reads the exporter's rolling live file, which is rewritten in full each cycle.

    Returns only rows that were not seen before. A row is 'seen' once it has
    been returned; the last seen row is the bookmark for the next read.
    Partial last lines (file mid-write) are ignored until complete.
    """

    def __init__(self, path):
        self.path = path
        self.last = None  # (ts, bid, ask) of the last row returned

    def _rows(self):
        try:
            with open(self.path, "rb") as f:
                data = f.read()
        except OSError:
            return []  # exporter not running yet
        if not data.endswith(b"\n"):
            cut = data.rfind(b"\n")
            if cut < 0:
                return []
            data = data[: cut + 1]
        rows = []
        for raw in data.decode("ascii", errors="ignore").splitlines():
            parts = raw.split(",")
            if len(parts) != 3 or not parts[0].isdigit():
                continue  # header or malformed
            try:
                rows.append((int(parts[0]), float(parts[1]), float(parts[2])))
            except ValueError:
                continue
        return rows

    def read_new(self):
        rows = self._rows()
        if not rows:
            return []
        if self.last is None:
            new = rows
        elif self.last in rows:
            new = rows[rows.index(self.last) + 1:]
        else:
            new = [r for r in rows if r[0] > self.last[0]]  # bookmark rolled out of the window
        if new:
            self.last = new[-1]
        return new


def load_history(path, tfs):
    """Parse the MT4 history export into {tf: [Bar, ...]} (oldest first)."""
    out = {tf: [] for tf in tfs}
    if not os.path.exists(path):
        return out
    with open(path, encoding="ascii", errors="ignore") as f:
        for line in f:
            parts = line.strip().split(",")
            if len(parts) != 7 or parts[0] not in out or not parts[1].isdigit():
                continue
            try:
                t, o, h, l, c, v = int(parts[1]), *map(float, parts[2:6]), int(float(parts[6]))
            except ValueError:
                continue
            out[parts[0]].append(Bar(t, o, h, l, c, v))
    for tf in out:
        out[tf].sort(key=lambda b: b.time)
    return out


class Hub:
    def __init__(self, cfg):
        self.cfg = cfg
        self.window = cfg["history_days"] * 86400
        self.tfs = cfg["timeframes"]
        self.tail = SnapshotReader(cfg["mt4_export_file"])
        self.candles = FeedCandles(keep=cfg["hub"]["max_bars_per_tf"])
        self.store = CandleStore(os.path.join(HERE, cfg["hub"].get("db_file", "candles.db")))
        self.lock = threading.Lock()
        self.ticks = 0
        self.last_tick_ts = None
        self.history_loaded = 0
        self.history_mtime = None
        self._load_startup()

    def _load_startup(self):
        self.refresh_history(force=True)
        self.prune()

    def refresh_history(self, force=False):
        """Merge the MT4 history file into the store and the in-memory bars.

        Runs at startup and whenever the file's timestamp changes. Saves are
        idempotent, so re-reading the same bars changes nothing.
        """
        path = self.cfg["mt4_history_file"]
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return  # exporter has not written history yet
        if not force and mtime == self.history_mtime:
            return
        self.history_mtime = mtime
        history = load_history(path, self.tfs)
        since = int(time.time()) - self.window
        with self.lock:
            for tf in self.tfs:
                if history[tf]:
                    self.store.save_many(tf, history[tf])
                    self.history_loaded += len(history[tf])
                # closed bars only; the forming bar stays as it is
                self.candles.builders[tf].closed = self.store.load(tf, since)

    def prune(self):
        cutoff = int(time.time()) - self.window
        for tf in self.tfs:
            self.store.prune(tf, cutoff)
            self.candles.builders[tf].closed = [
                b for b in self.candles.builders[tf].closed if b.time >= cutoff]

    def poll_once(self):
        rows = self.tail.read_new()
        with self.lock:
            for ts, bid, _ask in rows:
                closed = self.candles.on_tick(ts, bid)  # bid: MT4 charts are bid-based
                for tf, bar in closed.items():
                    if tf in self.tfs:
                        self.store.save(tf, bar)
            self.ticks += len(rows)
            if rows:
                self.last_tick_ts = rows[-1][0]

    def poll_forever(self):
        last_prune = time.time()
        while True:
            try:
                self.poll_once()
                if time.time() - last_prune >= PRUNE_EVERY:
                    self.refresh_history()
                    with self.lock:
                        self.prune()
                    last_prune = time.time()
            except Exception as exc:  # keep the hub alive on unexpected errors
                print(f"poll error: {exc!r}", flush=True)
            time.sleep(0.5)

    def status(self):
        with self.lock:
            return {
                "symbol": self.cfg["symbol"],
                "window_days": self.cfg["history_days"],
                "ticks_seen": self.ticks,
                "history_bars_loaded": self.history_loaded,
                "last_tick_utc": self.last_tick_ts,
                "bars": {tf: len(self.candles.snapshot(tf)) for tf in self.tfs},
            }

    def candles_for(self, tf, limit=1000):
        with self.lock:
            rows = self.candles.snapshot(tf)
        return rows[-limit:] if limit else rows


def make_handler(hub):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body):
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if url.path == "/api/status":
                return self._send(200, hub.status())
            if url.path == "/api/candles":
                q = parse_qs(url.query)
                tf = q.get("tf", ["M1"])[0]
                if tf not in hub.tfs:
                    return self._send(400, {"error": "unknown timeframe"})
                try:
                    limit = min(int(q.get("limit", ["1000"])[0]), 20000)
                except ValueError:
                    return self._send(400, {"error": "limit must be a number"})
                return self._send(200, {"tf": tf, "bars": hub.candles_for(tf, limit)})
            return self._send(404, {"error": "not found"})

        def do_POST(self):  # the hub is read-only
            return self._send(405, {"error": "read-only"})

        def log_message(self, fmt, *args):
            return  # keep the console quiet

    return Handler


def main():
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "config.json")
    cfg = load_config(cfg_path)
    hub = Hub(cfg)
    print(f"loaded {hub.history_loaded} history bars; window {cfg['history_days']} days", flush=True)
    threading.Thread(target=hub.poll_forever, daemon=True).start()
    server = ThreadingHTTPServer((cfg["hub"]["host"], cfg["hub"]["port"]), make_handler(hub))
    print(f"hub serving on http://{cfg['hub']['host']}:{cfg['hub']['port']}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
