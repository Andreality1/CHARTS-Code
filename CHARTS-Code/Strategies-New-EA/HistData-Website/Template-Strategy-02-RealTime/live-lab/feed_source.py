"""The ticks and the feed status the Live Lab chart reads, under the names app.py asks MetaTrader 5 for.

start_chart.py puts this module in place of the MetaTrader5 package. The chart follows the feed brief
(MT5-LiveTimeChart\\MT5_FEED_BRIEF.md) with its two sources, in the brief's order:

  1. The week: data\\XAUUSDm_M1_history.csv in the feed project, read with feed_spec.load_history(). It holds the closed
     one-minute bars of the last days (7 now; the week writer makes 30 once it is changed). Each bar becomes four bid
     ticks: its open, its two extremes and its close. A rising bar is taken to fall to its low first and a falling bar to
     rise to its high first, because the bar does not say which came first. Each ask is the bid plus the bar's spread.
  2. The live feed: the MT5 feed in shared memory, read with the feed project's live_feed reader. Every new tick is taken
     with its bid and ask. The closed minutes after the week's last bar come from the feed's closed bars, joined as
     feed_spec.joined_bars() does, so no bar appears twice.

The status words are the brief's: live, STALE and STOPPED. The bars for the strategy's own tests and for its warm-up come
from histdata_mt5 (the HistData bars). Read only: nothing is written to the feed and no order is sent.
"""

import bisect
import datetime as dt
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent              # the live-lab folder
PROGRAM = HERE.parent                               # the template folder
for _folder in (HERE, PROGRAM):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

import histdata_mt5 as hd  # noqa: E402  the HistData bars, symbol details and the warm-up ticks

SYMBOL = "XAUUSDm"
SPREAD = hd.SPREAD_POINTS * hd.POINT                # 0.200: used only for a bar that carries no spread of its own
TICK_OFFSETS_S = (0, 20, 40, 59)                    # the four ticks inside one minute
FEED_FOLDER = Path(os.environ.get("MT5_FEED_FOLDER", r"C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\python"))
FEED_NAME = os.environ.get("MT5_FEED_NAME", r"Local\MT5LIVE_XAUUSDm_M1")
WEEK_FILE = FEED_FOLDER / "data" / "XAUUSDm_M1_history.csv"   # source A of the brief: the week, written by history_backfill.py
RETRY_SECONDS = 1.0                                 # wait before opening the feed again
REOPEN_SECONDS = 10.0                               # a feed that has not been live this long is opened again (a restarted feeder maps a new block)

# The names app.py asks the MetaTrader5 package for. Bars and symbol details come from the HistData bars.
COPY_TICKS_ALL = hd.COPY_TICKS_ALL
TIMEFRAME_M5 = hd.TIMEFRAME_M5
TIMEFRAME_M15 = hd.TIMEFRAME_M15
TIMEFRAME_H1 = hd.TIMEFRAME_H1
TIMEFRAME_D1 = hd.TIMEFRAME_D1
copy_rates_range = hd.copy_rates_range
replay_ticks = hd.replay_ticks
symbol_info = hd.symbol_info


class FeedInfo:
    """What terminal_info() returns: the status in the brief's words (live, STALE, STOPPED), its detail, and the feed's
    quote and forming bar, so the page can show the forming bar apart from the closed bars."""

    def __init__(self, state, detail, age_s, quote=None, forming=None):
        self.connected = state == "live"
        self.feed_status = state
        self.feed_detail = detail
        self.ping_last = int(max(age_s, 0.0) * 1_000_000)   # microseconds since the last write, in the old field's unit
        self.name = "MT5 feed in shared memory"
        self.quote = quote                  # (bid, ask, time_msc) of the newest tick, or None
        self.forming = forming              # (time_ms, open, high, low, close) of the bar still forming, or None


def _ms(value):
    """A datetime (UTC when it has no zone) or a number of seconds, as milliseconds."""
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return int(value.timestamp() * 1000)
    return int(value)


def _utc(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _load_feed_spec():
    """feed_spec.py from the feed project, loaded by path, with that folder on the import path (as its docstring says)."""
    path = FEED_FOLDER / "feed_spec.py"
    if not path.exists():
        raise FileNotFoundError(f"no feed_spec.py in {FEED_FOLDER}")
    if str(FEED_FOLDER) not in sys.path:
        sys.path.insert(0, str(FEED_FOLDER))
    spec = importlib.util.spec_from_file_location("feed_spec", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["feed_spec"] = module              # needed: the dataclasses in feed_spec look the module up here
    spec.loader.exec_module(module)
    return module


def _week_ticks(bars):
    """Four bid ticks per closed bar, with the ask at the bar's own spread (points), oldest first."""
    times, bids, asks = [], [], []
    for bar in bars:
        spread = bar["spread"] * hd.POINT if bar["spread"] > 0 else SPREAD
        first_price, second_price = (bar["low"], bar["high"]) if bar["close"] >= bar["open"] else (bar["high"], bar["low"])
        for offset, price in zip(TICK_OFFSETS_S, (bar["open"], first_price, second_price, bar["close"])):
            times.append(bar["time"] * 1000 + offset * 1000)
            bids.append(round(price, 3))
            asks.append(round(price + spread, 3))
    return times, bids, asks


def _read_week(spec):
    """The week file, read with feed_spec.load_history() as the brief says.

    Returns ((times, bids, asks), first minute, newest minute, minutes, text). The minutes are seconds. The text says what
    the chart shows, and names any check of the file's own that fails (feed_spec.continuity_rows).
    """
    empty = ([], [], [])
    try:
        bars, meta = spec.load_history(WEEK_FILE)
    except FileNotFoundError:
        return empty, None, None, 0, f"no week file at {WEEK_FILE}: start the week writer (live_feed.bat, menu 2)"
    if not bars:
        return empty, None, None, 0, "the week file has no bars"
    failed = [name for name, passed, _ in spec.continuity_rows(bars, meta) if not passed]
    text = f"week {_utc(bars[0]['time'])} to {_utc(bars[-1]['time'] + 60)} UTC, {len(bars)} bars"
    if failed:
        text += "; the week file fails its own checks: " + ", ".join(failed)
    return _week_ticks(bars), bars[0]["time"], bars[-1]["time"], len(bars), text


def _describe(state, age_s):
    if state == "live":
        return f"live, last write {age_s:.1f} s ago"
    if state == "STALE":
        return f"STALE: last write {age_s:.0f} s ago (the feeder has stopped, or MT5 is closed)"
    return "STOPPED: the feeder has stopped"


class Live:
    """Reads the feed in a thread. Takes every new tick, and fills in the closed minutes the reader did not see forming."""

    def __init__(self, lf, newest_week_s, problem):
        self.lf = lf                                    # the feed project's live_feed module, or None when it cannot be loaded
        self.problem = problem
        self.lock = threading.Lock()
        self.times, self.bids, self.asks = [], [], []   # the live ticks in ms, oldest first
        self.synth_s = -1 if newest_week_s is None else newest_week_s   # newest minute already in the list
        self.real_s = None                              # minute of the newest tick taken from the feed
        self.last_seq = 0                               # newest tick sequence number taken from the feed
        self.missed = 0                                 # ticks the feed overwrote before this reader took them
        self.quote = None                               # (bid, ask, time_msc) of the newest tick the feed holds
        self.forming = None                             # (time_ms, open, high, low, close) of the bar still forming
        self.state, self.detail, self.age_s = "STOPPED", "the feeder has not been read yet", 0.0
        self.feed = None
        self.wake = None
        self.bad_since = None

    def run(self):
        if self.lf is None:
            self._stopped(self.problem)
            return
        while True:
            try:
                if self.feed is None:
                    self.feed = self.lf.LiveFeed(FEED_NAME)
                    self.wake = self._open_wake()
                snap, ticks = self.feed.read_all()
            except self.lf.FeedNotRunning:
                self._close()
                self._stopped("no feeder: the block is not there; start the feeder (live_feed.bat, menu 1)")
                time.sleep(RETRY_SECONDS)
                continue
            except (self.lf.FeedError, OSError) as error:
                self._close()
                self._stopped(f"the feed cannot be read yet ({error})")
                time.sleep(RETRY_SECONDS)
                continue
            self._take(snap, ticks)
            if self.state == "live":
                self.bad_since = None
            else:
                now = time.time()
                if self.bad_since is None:
                    self.bad_since = now
                elif now - self.bad_since > REOPEN_SECONDS:
                    self._close()                       # open the block again: the feeder may have started a new one
                    self.bad_since = None
            if self.wake is not None:
                self.wake.wait(500)                     # the feeder rings after each write; 500 ms at most
            else:
                time.sleep(0.05)

    def _open_wake(self):
        try:
            return self.feed.open_wake()
        except (self.lf.FeedError, OSError):
            return None

    def _close(self):
        if self.wake is not None:
            try:
                self.wake.close()
            except OSError:
                pass
        if self.feed is not None:
            try:
                self.feed.close()
            except OSError:
                pass
        self.feed = None
        self.wake = None

    def _stopped(self, detail):
        with self.lock:
            self.state, self.detail, self.age_s = "STOPPED", detail, 0.0

    def _take(self, snap, ticks):
        """Takes what one copy of the feed holds that the list does not have yet."""
        now = time.time()
        age = max(now - snap.published_utc, 0.0)
        state = _feed_spec.status_of(snap, now)     # live, STALE or STOPPED, by the feed project's rule
        with self.lock:
            self.state, self.age_s = state, age
            self.detail = _describe(state, age)
            if self.missed:
                self.detail += f"; {self.missed} ticks were overwritten before they were read"
            if snap.symbol != SYMBOL:
                self.state, self.detail = "STOPPED", f"the feed holds {snap.symbol}, not {SYMBOL}"
                return
            if snap.quote.bid > 0 and snap.quote.ask > 0:
                self.quote = (snap.quote.bid, snap.quote.ask, snap.quote.time_msc)
            if snap.forming.time:
                f = snap.forming
                self.forming = (f.time * 1000, f.open, f.high, f.low, f.close)
            if ticks.newest_seq < self.last_seq:        # the feeder started again and numbers its ticks from 1
                self.last_seq = 0
            covered = max(self.synth_s, self.real_s if self.real_s is not None else -1)
            for bar in snap.closed:                     # oldest first; only minutes the list does not have yet
                if bar.time > covered:
                    self._add_bar(bar)
                    covered = bar.time
            for tick in ticks.rows:                     # oldest first
                if tick.seq <= self.last_seq:
                    continue
                if self.last_seq and tick.seq > self.last_seq + 1:
                    self.missed += tick.seq - self.last_seq - 1
                self.last_seq = tick.seq
                minute = tick.time_msc // 60000 * 60
                if tick.bid <= 0 or tick.ask <= 0 or minute <= self.synth_s:
                    continue                            # no quote, or a minute the closed bars already cover
                self._add(tick.time_msc, round(tick.bid, 3), round(tick.ask, 3))
                self.real_s = minute

    def _add_bar(self, bar):
        spread = bar.spread * hd.POINT if bar.spread > 0 else SPREAD
        first_price, second_price = (bar.low, bar.high) if bar.close >= bar.open else (bar.high, bar.low)
        for offset, price in zip(TICK_OFFSETS_S, (bar.open, first_price, second_price, bar.close)):
            self._add(bar.time * 1000 + offset * 1000, round(price, 3), round(price + spread, 3))
        self.synth_s = bar.time

    def _add(self, msc, bid, ask):
        if self.times and msc < self.times[-1]:
            msc = self.times[-1]                        # the list is in time order; the chart draws it in that order
        self.times.append(msc)
        self.bids.append(bid)
        self.asks.append(ask)


_feed_spec = None
_history = ([], [], [])                                 # the week's ticks: times in ms, bids, asks
_history_start_ms = None                                # the week's first tick, or None when there is no week
_history_text = ""
_live = None


def initialize(*args, **kwargs):
    """Reads the week file and starts reading the feed. app.py calls it once, as it called MetaTrader5.initialize()."""
    global _feed_spec, _history, _history_start_ms, _history_text, _live
    if _live is not None:
        return True
    problem = ""
    lf = None
    try:
        _feed_spec = _load_feed_spec()
        lf = _feed_spec.lf
    except Exception as error:                          # the chart shows what it can, and says what is missing
        problem = f"the feed project cannot be loaded ({error})"
    if _feed_spec is not None:
        ticks, first, newest, count, text = _read_week(_feed_spec)
    else:
        ticks, first, newest, count, text = ([], [], []), None, None, 0, f"no week: {problem}"
    _history = ticks
    _history_start_ms = ticks[0][0] if ticks[0] else None
    _history_text = text
    _live = Live(lf, newest, problem)
    threading.Thread(target=_live.run, name="live-feed", daemon=True).start()
    return True


def history_start_ms():
    """The week's first tick in ms, or None when there is no week. app.py starts the engine's warm-up here."""
    return _history_start_ms


def last_error():
    return (1, "Success")


def shutdown():
    return None


def symbol_select(symbol, enable=True):
    return symbol == SYMBOL


def terminal_info():
    """The feed status for the page's status line: live, STALE or STOPPED, with the week it joins to."""
    if _live is None:
        return FeedInfo("STOPPED", "the chart has not started its feed", 0.0)
    with _live.lock:
        state, detail, age = _live.state, _live.detail, _live.age_s
        quote, forming = _live.quote, _live.forming
    return FeedInfo(state, f"{detail}. {_history_text}" if _history_text else detail, age, quote, forming)


def _between(start, stop, count):
    """The ticks from start (ms) before stop (ms; None = no end), at most count: the week first, then the live ticks."""
    times, bids, asks = [], [], []
    h_times, h_bids, h_asks = _history
    i = bisect.bisect_left(h_times, start)
    j = len(h_times) if stop is None else bisect.bisect_left(h_times, stop)
    if count is not None:
        j = min(j, i + count)
    times += h_times[i:j]
    bids += h_bids[i:j]
    asks += h_asks[i:j]
    if _live is not None and (count is None or len(times) < count):
        with _live.lock:
            l_times, l_bids, l_asks = _live.times, _live.bids, _live.asks
            i = bisect.bisect_left(l_times, start)
            j = len(l_times) if stop is None else bisect.bisect_left(l_times, stop)
            if count is not None:
                j = min(j, i + count - len(times))
            times += l_times[i:j]
            bids += l_bids[i:j]
            asks += l_asks[i:j]
    return hd.Ticks(times, bids, asks)


def copy_ticks_range(symbol, date_from, date_to, flags):
    """The ticks from date_from to date_to, not including date_to."""
    if symbol != SYMBOL:
        return None
    return _between(_ms(date_from), _ms(date_to), None)


def copy_ticks_from(symbol, date_from, count, flags):
    """Up to count ticks from date_from on, oldest first."""
    if symbol != SYMBOL:
        return None
    return _between(_ms(date_from), None, count)
