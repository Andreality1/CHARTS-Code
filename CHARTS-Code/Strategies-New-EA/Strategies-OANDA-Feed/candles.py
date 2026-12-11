"""Build OHLC candles from a stream of mid-price ticks.

Pure Python, no network. Each tick is (unix_seconds, price).
Bars are aligned to UTC boundaries: M1 at :00, M5 at :00/:05, H1 at the hour.
"""
from dataclasses import dataclass

TIMEFRAMES = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600}


@dataclass
class Bar:
    time: int      # bar open, unix seconds
    open: float
    high: float
    low: float
    close: float
    ticks: int = 0

    def add(self, price):
        if price > self.high:
            self.high = price
        if price < self.low:
            self.low = price
        self.close = price
        self.ticks += 1


class CandleBuilder:
    """Keeps the forming bar and the closed bars for one timeframe."""

    def __init__(self, seconds, keep=10000):
        self.seconds = seconds
        self.keep = keep
        self.closed = []      # list of Bar, oldest first
        self.forming = None   # Bar or None

    def on_tick(self, ts, price):
        """Feed one tick. Returns the bar that just closed, or None.

        Ticks must arrive in non-decreasing time order. Older ticks are
        dropped (returns None) so a late tick cannot rewrite a closed bar.
        """
        start = ts - (ts % self.seconds)
        if self.forming is None:
            self.forming = Bar(start, price, price, price, price, 1)
            return None
        if start < self.forming.time:
            return None  # late tick for an already closed bar
        if start == self.forming.time:
            self.forming.add(price)
            return None
        done = self.forming
        self._store(done)
        self.forming = Bar(start, price, price, price, price, 1)
        return done

    def _store(self, bar):
        self.closed.append(bar)
        if len(self.closed) > self.keep:
            del self.closed[: len(self.closed) - self.keep]

    def seed(self, bars):
        """Load closed history (e.g. from the REST candle call), oldest first."""
        self.closed = list(bars)[-self.keep:]
        self.forming = None


class FeedCandles:
    """One CandleBuilder per timeframe, all fed from the same tick."""

    def __init__(self, keep=10000):
        self.builders = {name: CandleBuilder(sec, keep) for name, sec in TIMEFRAMES.items()}

    def on_tick(self, ts, price):
        closed = {}
        for name, builder in self.builders.items():
            bar = builder.on_tick(ts, price)
            if bar is not None:
                closed[name] = bar
        return closed

    def snapshot(self, name):
        """Closed bars plus the forming bar, as plain dicts for the chart."""
        b = self.builders[name]
        rows = [bar for bar in b.closed]
        if b.forming is not None:
            rows.append(b.forming)
        return [
            {"time": r.time, "open": r.open, "high": r.high,
             "low": r.low, "close": r.close, "ticks": r.ticks}
            for r in rows
        ]
