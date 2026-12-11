"""The HistData bars, answering the questions the chart app asks of MetaTrader 5.

app.py asks MetaTrader5 for bars of the 5-minute, 15-minute, hourly and daily timeframes, for the symbol details, and for
the warm-up ticks of the strategy. The bars come from the saved bars in the cache folder of this template
(see histdata_cache.py next to live-lab). They were built from the one-minute zip files by the HistData program.
Nothing is sent to MetaTrader 5 or to a broker. The bars are in UTC, use bid prices, and carry a spread of 200 points
on every bar (the median spread in the saved Exness data). HistData has no ticks: replay_ticks() turns the saved
five-minute bars into four ticks each, for the strategy's warm-up only. The chart's own ticks come from feed_source.py.
"""
import bisect
import datetime as dt
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent                     # this template's live-lab folder
PROGRAM = HERE.parent                                      # the template folder, where histdata_cache.py is
if str(PROGRAM) not in sys.path:
    sys.path.insert(0, str(PROGRAM))
import histdata_cache  # noqa: E402  the saved bars, built from the zip files when they change

DATA_FOLDER = histdata_cache.DATA_FOLDER                   # the cache folder of this template
SYMBOL = "XAUUSDm"
POINT = 0.001
SPREAD_POINTS = 200                  # 200 points = $0.20, the median spread in the saved Exness bars

# The same numbers MetaTrader 5 uses for these timeframes.
TIMEFRAME_M5 = 5
TIMEFRAME_M15 = 15
TIMEFRAME_H1 = 16385
TIMEFRAME_D1 = 16408
COPY_TICKS_ALL = 1
NAME_TO_TIMEFRAME = {"M5": TIMEFRAME_M5, "M15": TIMEFRAME_M15, "H1": TIMEFRAME_H1, "D1": TIMEFRAME_D1}
PRICES = ("open", "high", "low", "close")

_bars = {}     # timeframe -> {"time": UTC seconds, "open": ..., "high": ..., "low": ..., "close": ...}, oldest first
_last_error = (1, "Success")
bars_source = ""   # where the bars of the last load() came from: "saved file" or "zip files"


class Column:
    """One column of rates, with tolist() like the array MetaTrader 5 returns."""

    def __init__(self, values):
        self._values = values

    def tolist(self):
        return list(self._values)

    def __len__(self):
        return len(self._values)

    def __getitem__(self, index):
        return self._values[index]


class Rates:
    """Named columns of bars. It can be sliced like the array MetaTrader 5 returns, for example rates[:-1]."""

    def __init__(self, columns):
        self._columns = columns

    def __len__(self):
        return len(self._columns["time"])

    def __getitem__(self, key):
        if isinstance(key, str):
            return Column(self._columns[key])
        return Rates({name: values[key] for name, values in self._columns.items()})


class SymbolInfo:
    def __init__(self, name):
        self.name = name
        self.point = POINT
        self.digits = 3
        self.spread = SPREAD_POINTS


class TerminalInfo:
    """No broker is connected: the chart shows the HistData bars only."""
    connected = False
    ping_last = 0
    name = "HistData (no broker connection)"


def load():
    """Loads the bars of every timeframe: from the saved bars when the zip files have not changed, otherwise from the
    zip files (the saved bars are then built again). Returns the number of bars of each timeframe."""
    global bars_source
    bars, bars_source = histdata_cache.load()
    for name, timeframe in NAME_TO_TIMEFRAME.items():
        _bars[timeframe] = bars[name]
    return {timeframe: len(_bars[timeframe]["time"]) for timeframe in NAME_TO_TIMEFRAME.values()}


def _seconds(value):
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return int(value.timestamp())
    return int(value)


def initialize(*args, **kwargs):
    return bool(_bars)


def last_error():
    return _last_error


def shutdown():
    return None


def terminal_info():
    return TerminalInfo()


def symbol_select(symbol, enable=True):
    return symbol == SYMBOL


def symbol_info(symbol):
    return SymbolInfo(symbol) if symbol == SYMBOL else None


# ---------------------------------------------------------------------------
# The four ticks of one saved five-minute bar (see replay_ticks below).
# ---------------------------------------------------------------------------
TICK_OFFSETS_MS = (0, 100_000, 200_000, 299_000)     # the four ticks inside a five-minute bar


class Ticks:
    """Ticks shaped like the array MetaTrader 5 returns: columns time_msc, bid and ask, each with tolist()."""

    def __init__(self, time_msc, bid, ask):
        self._columns = {"time_msc": time_msc, "bid": bid, "ask": ask}

    def __len__(self):
        return len(self._columns["time_msc"])

    def __getitem__(self, key):
        return Column(self._columns[key])


def _bar_ticks(index):
    """The four ticks of one saved five-minute bar, as (time in ms, bid, ask)."""
    series = _bars[TIMEFRAME_M5]
    start = int(series["time"][index]) * 1000
    o, high, low, c = series["open"][index], series["high"][index], series["low"][index], series["close"][index]
    first, second = (low, high) if c >= o else (high, low)
    spread = SPREAD_POINTS * POINT
    return [(start + offset, round(price, 3), round(price + spread, 3))
            for offset, price in zip(TICK_OFFSETS_MS, (o, first, second, c))]


def replay_ticks(start_ms, end_ms):
    """Every replayed tick with start_ms <= time < end_ms, in time order. app.py uses it to warm up the strategy."""
    times = _bars[TIMEFRAME_M5]["time"]
    first = max(0, bisect.bisect_left(times, start_ms // 1000 - 300))
    last = bisect.bisect_left(times, end_ms // 1000 + 1)
    for index in range(first, last):
        for t, bid, ask in _bar_ticks(index):
            if start_ms <= t < end_ms:
                yield t, bid, ask


def copy_rates_range(symbol, timeframe, date_from, date_to):
    """The bars from date_from to date_to, both included, like MetaTrader 5's copy_rates_range."""
    if symbol != SYMBOL or timeframe not in _bars:
        return None
    start, end = _seconds(date_from), _seconds(date_to)
    series = _bars[timeframe]
    i0 = bisect.bisect_left(series["time"], start)
    i1 = bisect.bisect_right(series["time"], end)
    if i1 <= i0:
        return None
    count = i1 - i0
    columns = {name: series[name][i0:i1] for name in ("time",) + PRICES}
    columns["tick_volume"] = [0] * count
    columns["spread"] = [SPREAD_POINTS] * count
    columns["real_volume"] = [0] * count
    return Rates(columns)
