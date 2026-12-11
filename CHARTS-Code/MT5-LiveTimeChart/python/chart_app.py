r"""Chart window for the live MT5 feed: candles, the forming bar, bid and ask, and the last ticks.

    python chart_app.py                                    # Local\MT5LIVE_XAUUSDm_M1, 120 candles
    python chart_app.py --bars 200                         # more candles
    python chart_app.py --name "Local\MT5LIVE_XAUUSDm_M5"  # another feed (start its feeder first)

The window only reads the shared memory that feeder.py writes; it never writes to it. It sleeps on the
feeder's wake-up signal (live_feed.Wake) and redraws as soon as a write lands. Window events are handled
in between. If the feeder is not running, the window waits and connects when the feeder starts.
"""

from __future__ import annotations

import argparse
import math
import time
import tkinter as tk
from typing import NamedTuple, Sequence

from live_feed import Bar, FeedError, FeedNotRunning, LiveFeed, Snapshot, Tick, TickSnapshot
from read_live import STALE_AFTER_S, TF_NAMES

IDLE_MS = 250           # longest the window sleeps with no write; the status is refreshed at this rate
HEADER_H = 84           # pixels for the header lines
TIME_AXIS_H = 24        # pixels for the time labels under the candles
PRICE_AXIS_W = 96       # pixels for the price labels right of the candles
TICK_PANEL_W = 372      # pixels for the tick table on the far right
PRICE_LINES = 5         # horizontal grid lines
LABEL_PX = 84           # about one time label per this many pixels
MIN_SPAN_POINTS = 10    # the price scale is never narrower than this many points
TICK_ROW_PX = 18
LABEL_GAP_PX = 14       # the bid and ask labels are pushed apart to at least this many pixels

BG = "#12161c"
GRID = "#262c36"
TEXT = "#d7dde6"
MUTED = "#7d8794"
UP = "#26a69a"
DOWN = "#ef5350"
FORMING = "#f5b041"
BID = "#4fc3f7"
ASK = "#ff8a65"
STATUS_COLOR = {"live": UP, "STALE": "#ffb74d", "STOPPED": DOWN, "waiting": MUTED}

SANS = ("Segoe UI", 9)
SANS_BOLD = ("Segoe UI", 10, "bold")
MONO = ("Consolas", 9)
MONO_BOLD = ("Consolas", 9, "bold")
TICK_HEADING = f"{'seq':>6} {'time':<12} {'bid':>11} {'ask':>11} {'vol':>5}"


class Box(NamedTuple):
    """A rectangle on the canvas, in pixels: left, top, right, bottom."""
    left: float
    top: float
    right: float
    bottom: float


class Candle(NamedTuple):
    x: float             # centre
    half: float          # half the body width
    body_top: float
    body_bottom: float
    wick_top: float      # the high
    wick_bottom: float   # the low
    up: bool             # close >= open


def price_range(prices: Sequence[float], min_span: float) -> tuple[float, float]:
    """The price scale: every price inside it with a margin, and never narrower than min_span."""
    lo, hi = min(prices), max(prices)
    if hi - lo < min_span:
        mid = (lo + hi) / 2
        lo, hi = mid - min_span / 2, mid + min_span / 2
    margin = (hi - lo) * 0.06
    return lo - margin, hi + margin


def y_of(price: float, lo: float, hi: float, box: Box) -> float:
    """Screen y of a price: hi sits on the top edge of the box, lo on the bottom edge."""
    return box.bottom - (price - lo) * (box.bottom - box.top) / (hi - lo)


def apart(y_a: float, y_b: float, gap: float) -> tuple[float, float]:
    """Two label positions, pushed apart to at least gap pixels if they would overlap; the order is kept."""
    if abs(y_a - y_b) >= gap:
        return y_a, y_b
    mid = (y_a + y_b) / 2
    return (mid - gap / 2, mid + gap / 2) if y_a <= y_b else (mid + gap / 2, mid - gap / 2)


def candles(bars: Sequence[Bar], lo: float, hi: float, box: Box) -> list[Candle]:
    """One candle per bar, spaced evenly from left to right; the last bar is the newest."""
    if not bars:
        return []
    slot = (box.right - box.left) / len(bars)
    half = max(0.5, slot * 0.35)
    out = []
    for i, b in enumerate(bars):
        top = y_of(max(b.open, b.close), lo, hi, box)
        bottom = y_of(min(b.open, b.close), lo, hi, box)
        if bottom - top < 1.0:                    # a flat bar still gets a 1-pixel body
            bottom = top + 1.0
        out.append(Candle(box.left + slot * (i + 0.5), half, top, bottom,
                          y_of(b.high, lo, hi, box), y_of(b.low, lo, hi, box), b.close >= b.open))
    return out


def server_hm(seconds: int) -> str:
    """Bar times are the broker's server time, so they are shown as they are."""
    return time.strftime("%H:%M", time.gmtime(seconds))


def msc_clock(msc: int) -> str:
    return time.strftime("%H:%M:%S", time.gmtime(msc // 1000)) + f".{msc % 1000:03d}"


def tick_line(t: Tick, digits: int) -> str:
    return (f"{t.seq:>6} {msc_clock(t.time_msc):<12} {t.bid:>11.{digits}f} "
            f"{t.ask:>11.{digits}f} {t.volume:>5}")


def header_lines(snap: Snapshot, newest_seq: int, delay_ms: float | None) -> list[str]:
    """Four lines of text above the chart: the quote, the forming bar, the last closed bar, the feed."""
    d = snap.digits
    q, f = snap.quote, snap.forming
    tf = TF_NAMES.get(snap.timeframe, str(snap.timeframe))
    if snap.closed:
        c = snap.closed[-1]
        last = (f"last closed  {server_hm(c.time)}   O {c.open:.{d}f}   H {c.high:.{d}f}   "
                f"L {c.low:.{d}f}   C {c.close:.{d}f}   V {c.tick_volume}")
    else:
        last = "last closed  none yet"
    delay = f"{delay_ms:.2f} ms" if delay_ms is not None else "-"
    return [
        f"{snap.symbol}  {tf}     bid {q.bid:.{d}f}     ask {q.ask:.{d}f}     spread {q.spread_points} pts",
        f"forming      {server_hm(f.time)}   O {f.open:.{d}f}   H {f.high:.{d}f}   "
        f"L {f.low:.{d}f}   C {f.close:.{d}f}   V {f.tick_volume}",
        last,
        f"newest tick #{newest_seq}     publishes {snap.publishes}     feeder to chart {delay}     "
        "times are broker server time",
    ]


class ChartView:
    """Paints one feed on a canvas. It keeps no data of its own: each draw() paints what it is given."""

    def __init__(self, canvas: tk.Canvas, bars_shown: int = 120) -> None:
        self.canvas = canvas
        self.bars_shown = max(1, bars_shown)

    def draw(self, snap: Snapshot | None, ticks: TickSnapshot | None, status: str, note: str,
             delay_ms: float | None, width: float | None = None, height: float | None = None) -> None:
        c = self.canvas
        c.delete("all")
        w = float(width or c.winfo_width())
        h = float(height or c.winfo_height())
        if snap is None:
            c.create_text(w / 2, h / 2, text=note or "waiting for the feeder", fill=MUTED, font=SANS_BOLD)
            return
        label = f"{status}: {note}" if note else status
        lines = header_lines(snap, ticks.newest_seq if ticks else 0, delay_ms)
        c.create_text(12, 8, text=lines[0], fill=TEXT, font=SANS_BOLD, anchor="nw", tags="header")
        c.create_text(w - 12, 8, text=label, fill=STATUS_COLOR.get(status, TEXT), font=SANS_BOLD,
                      anchor="ne", tags=("header", "status"))
        for i, text in enumerate(lines[1:]):
            c.create_text(12, 30 + i * 18, text=text, fill=TEXT if i == 0 else MUTED, font=SANS,
                          anchor="nw", tags="header")
        box = Box(12.0, HEADER_H, w - TICK_PANEL_W - PRICE_AXIS_W, h - TIME_AXIS_H)
        visible = snap.closed[-self.bars_shown:]
        if not visible and snap.forming.time == 0:
            c.create_text((box.left + box.right) / 2, (box.top + box.bottom) / 2, text="no bars yet",
                          fill=MUTED, font=SANS_BOLD, tags="message")
        else:
            self._candles(snap, visible + [snap.forming], box)
        self._tick_table(snap.digits, ticks, w, h)

    def _candles(self, snap: Snapshot, bars: list[Bar], box: Box) -> None:
        c, d, q = self.canvas, snap.digits, snap.quote
        prices = [p for b in bars for p in (b.low, b.high)] + [q.bid, q.ask]
        lo, hi = price_range(prices, max(MIN_SPAN_POINTS * snap.point, 1e-9))
        for i in range(PRICE_LINES + 1):
            price = lo + (hi - lo) * i / PRICE_LINES
            y = y_of(price, lo, hi, box)
            c.create_line(box.left, y, box.right, y, fill=GRID, tags="grid")
            c.create_text(box.right + 8, y, text=f"{price:.{d}f}", fill=MUTED, font=MONO, anchor="w",
                          tags="axis")
        cs = candles(bars, lo, hi, box)
        slot = (box.right - box.left) / len(bars)
        step = max(1, math.ceil(LABEL_PX / slot))
        for i, (bar, cand) in enumerate(zip(bars, cs)):
            forming = i == len(bars) - 1
            color = UP if cand.up else DOWN
            c.create_line(cand.x, cand.wick_top, cand.x, cand.wick_bottom, fill=color, tags="wick")
            c.create_rectangle(cand.x - cand.half, cand.body_top, cand.x + cand.half, cand.body_bottom,
                               fill=color, outline=FORMING if forming else color,
                               tags=("candle", "forming") if forming else ("candle",))
            if i % step == 0:
                c.create_text(cand.x, box.bottom + 4, text=server_hm(bar.time), fill=MUTED, font=MONO,
                              anchor="n", tags="time")
        y_bid, y_ask = y_of(q.bid, lo, hi, box), y_of(q.ask, lo, hi, box)
        label_ask, label_bid = apart(y_ask, y_bid, LABEL_GAP_PX)
        for name, price, y, label_y, color in (("bid", q.bid, y_bid, label_bid, BID),
                                               ("ask", q.ask, y_ask, label_ask, ASK)):
            dash = {"dash": (4, 3)} if name == "ask" else {}
            c.create_line(box.left, y, box.right, y, fill=color, tags=name, **dash)
            c.create_text(box.right + 8, label_y, text=f"{name} {price:.{d}f}", fill=color, font=MONO_BOLD,
                          anchor="w", tags=name)

    def _tick_table(self, digits: int, ticks: TickSnapshot | None, w: float, h: float) -> None:
        c = self.canvas
        x = w - TICK_PANEL_W + 12
        c.create_line(w - TICK_PANEL_W, HEADER_H, w - TICK_PANEL_W, h, fill=GRID, tags="panel")
        c.create_text(x, HEADER_H + 4, text="last ticks, newest first", fill=TEXT, font=SANS_BOLD,
                      anchor="nw", tags="panel")
        c.create_text(x, HEADER_H + 26, text=TICK_HEADING, fill=MUTED, font=MONO, anchor="nw", tags="panel")
        rows = list(reversed(ticks.rows)) if ticks else []
        if not rows:
            c.create_text(x, HEADER_H + 48, text="no ticks yet", fill=MUTED, font=MONO, anchor="nw",
                          tags="panel")
        room = max(0, int((h - HEADER_H - 48) // TICK_ROW_PX))
        for i, t in enumerate(rows[:room]):
            c.create_text(x, HEADER_H + 48 + i * TICK_ROW_PX, text=tick_line(t, digits), fill=TEXT,
                          font=MONO_BOLD if i == 0 else MONO, anchor="nw", tags="tick_row")


class ChartApp:
    """The window. It connects to the feed, sleeps until the feeder publishes, and draws what it reads."""

    def __init__(self, name: str, bars_shown: int) -> None:
        self.name = name
        self.root = tk.Tk()
        self.root.title("MT5 chart - waiting for the feeder")
        self.root.geometry("1180x720")
        self.root.minsize(820, 480)
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.view = ChartView(self.canvas, bars_shown)
        self.feed: LiveFeed | None = None
        self.wake = None
        self.snap: Snapshot | None = None      # the last data read; kept while the feeder is away
        self.ticks: TickSnapshot | None = None
        self.delay_ms: float | None = None     # feeder write to this window's read, on this PC
        self.last_signal = 0.0                 # monotonic time of the last successful read
        self.note = ""
        self.closing = False
        self.root.protocol("WM_DELETE_WINDOW", self._request_close)
        self.canvas.bind("<Configure>", lambda _event: self._draw())

    def run(self, seconds: float = 0.0) -> None:
        end = time.monotonic() + seconds if seconds > 0 else float("inf")
        try:
            while not self.closing and time.monotonic() < end:
                if self.feed is None:
                    self._connect()
                    if self.feed is None:              # the feeder is not running: wait, then try again
                        self._draw()
                        self._pause(0.5)
                        continue
                if self.wake.wait(IDLE_MS):            # sleeps until the feeder publishes
                    self._pull()
                elif time.monotonic() - self.last_signal > STALE_AFTER_S:
                    self._close_feed()                 # silent for too long: let go and reconnect
                self._draw()
                self.root.update()
        finally:
            self._close_feed()
            self.root.destroy()

    def _connect(self) -> None:
        try:
            feed = LiveFeed(self.name)
        except FeedNotRunning:
            self.note = f"waiting for the feeder ({self.name})"
            return
        except (FeedError, OSError) as exc:
            self.note = str(exc)
            return
        try:
            wake = feed.open_wake()
        except (FeedError, OSError) as exc:
            feed.close()
            self.note = str(exc)
            return
        self.feed, self.wake = feed, wake
        self.note = ""
        self.last_signal = time.monotonic()
        self._pull()

    def _pull(self) -> None:
        try:
            snap, ticks = self.feed.read_all()     # quote, bars and ticks from one consistent copy
        except FeedError as exc:
            self.note = str(exc)
            return
        self.snap, self.ticks = snap, ticks
        self.delay_ms = (time.perf_counter_ns() - ticks.publish_ns) / 1e6 if ticks.publish_ns else None
        self.last_signal = time.monotonic()
        self.note = ""
        if not snap.running:                       # the feeder stopped cleanly: keep the picture, wait for a new one
            self._close_feed()

    def _close_feed(self) -> None:
        if self.wake is not None:
            self.wake.close()
            self.wake = None
        if self.feed is not None:
            self.feed.close()
            self.feed = None

    def _status(self) -> str:
        if self.snap is None:
            return "waiting"
        if not self.snap.running:
            return "STOPPED"
        if self.feed is None or time.monotonic() - self.last_signal > STALE_AFTER_S:
            return "STALE"
        return "live"

    def _draw(self) -> None:
        if self.snap is not None:
            tf = TF_NAMES.get(self.snap.timeframe, str(self.snap.timeframe))
            self.root.title(f"MT5 chart - {self.snap.symbol} {tf}")
        status = self._status()
        note = "" if status == "live" else self.note
        self.view.draw(self.snap, self.ticks, status, note, self.delay_ms)

    def _pause(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.closing:
            self.root.update()
            time.sleep(0.02)

    def _request_close(self) -> None:
        self.closing = True


def main() -> int:
    parser = argparse.ArgumentParser(description="Chart window for the live MT5 feed (reads feeder.py's shared memory).")
    parser.add_argument("--name", default=r"Local\MT5LIVE_XAUUSDm_M1",
                        help="shared-memory name (default: %(default)s)")
    parser.add_argument("--bars", type=int, default=120, help="closed bars drawn as candles (default: %(default)s)")
    parser.add_argument("--seconds", type=float, default=0.0,
                        help="close the window after this many seconds (default: 0 = until it is closed)")
    args = parser.parse_args()
    try:
        ChartApp(args.name, args.bars).run(args.seconds)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
