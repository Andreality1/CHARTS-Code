"""Live Lab: every XAUUSD tick MT5 recorded this week, from Monday 00:00 UTC until now, drawn as a chart.

It attaches to the signed-in MT5 terminal and loads the window from Monday 00:00 UTC
to the end of Friday 13 November. The window is kept in memory only; nothing is saved
except styles.json (your shape styles).
Orders: it places a market order only when you press Send to MT5 on a ticket (a BUY or SELL with
an optional stop loss and take profit). Only demo accounts can trade unless LIVE_TRADING_ALLOWED
is set to True in this file.
"""

import json
import os
import queue
import re
import secrets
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
# The MT5 terminal the chart reads. Two terminals can run at once, on different accounts with different symbol
# names, and without a path the app attaches to whichever one answers. Set this to the terminal you watch.
MT5_TERMINAL = r"C:\AppsMyInstall\terminal64.exe"
HOST_NAME = "live-lab.localhost"
# The gold symbols are read from the MT5 login that is signed in, because their names change with the account
# (XAUUSDm, XAUUSDz and so on). The pattern also picks out the 24-hour XAUUSD247 symbols.
SYMBOL_NAME = re.compile(r"^XAUUSD(247)?[a-zA-Z]*$")


def xau_symbols(mt5):
    """The gold symbols this MT5 login offers, the 24-hour ones last."""
    names = [s.name for s in (mt5.symbols_get() or ()) if SYMBOL_NAME.match(s.name)]
    return sorted(names, key=lambda name: (name.startswith("XAUUSD247"), name))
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


# The week the chart shows. None means the current week: Monday 00:00 UTC until now, and it moves on each Monday.
# Set it to a Monday, such as datetime(2026, 11, 9, tzinfo=timezone.utc), to show that week instead.
PINNED_WEEK_START = None


def week_start(now):
    """Monday 00:00 UTC of the week that holds `now`, unless PINNED_WEEK_START is set."""
    if PINNED_WEEK_START is not None:
        return PINNED_WEEK_START
    monday = now.date() - timedelta(days=now.weekday())
    return datetime(monday.year, monday.month, monday.day, tzinfo=timezone.utc)


class WeekFeed:
    """The ticks MT5 recorded for one symbol this week, kept in memory, with the live ticks after them."""

    def __init__(self, mt5, symbol):
        self.mt5 = mt5
        self.symbol = symbol
        self.available = [symbol]  # the gold symbols on the signed-in login
        self.login = None  # the MT5 login the week was loaded from
        self.week = None  # the Monday the loaded week starts on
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
        if symbol not in self.available:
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
        """Read every tick of this week from MT5, one day at a time, up to now."""
        with self.lock:
            symbol = self.symbol
        now = datetime.now(timezone.utc)
        start = week_start(now)
        end = min(start + timedelta(days=7), now)
        times, bids = array("d"), array("d")
        day = start
        while day < end:
            stop = min(day + timedelta(days=1), end)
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
            self.week = start
            self.loaded.set()
            self._publish({"type": "snapshot", "symbol": symbol, "count": len(times)})

    def week_bytes(self, symbol):
        """The week as: 8 bytes tick count, then every time (float64), then every bid (float64)."""
        with self.lock:
            if symbol != self.symbol or not self.loaded.is_set():
                return None
            return struct.pack("<Q", len(self.times)) + self.times.tobytes() + self.bids.tobytes()

    def switch_account(self, login):
        """The MT5 login changed, or a new week began. The gold symbols and the week are read again."""
        with self.lock:
            self.login = login
            names = xau_symbols(self.mt5)
            if names:  # MT5 may be down right now, which gives no names: keep the list it had
                self.available = names
                if self.symbol not in names:
                    self.symbol = names[0]
            self.loaded.clear()
            self.times, self.bids = array("d"), array("d")
            self.needs_load = True
            self._publish({"type": "reset", "symbol": self.symbol})

    def status(self):
        info = self.mt5.terminal_info()
        if info is None:
            self.mt5.initialize(MT5_TERMINAL)
            info = self.mt5.terminal_info()
        self.connected = bool(info and info.connected)
        account = self.mt5.account_info()
        if account is not None and account.login != self.login:
            self.switch_account(account.login)
        elif self.loaded.is_set() and self.week != week_start(datetime.now(timezone.utc)):
            self.switch_account(self.login)  # a new week began: read it again
        with self.lock:
            self._publish({
                "type": "status", "symbol": self.symbol, "connected": self.connected,
                "ping_ms": round(info.ping_last / 1000, 1) if info else None,
                "loaded": self.loaded.is_set(), "count": len(self.times),
            })

    def poll_live(self):
        """Adds the ticks MT5 recorded since the last one, and sends them to the page."""
        with self.lock:
            if not self.loaded.is_set():
                return
            symbol = self.symbol
            # An empty week (MT5 had no ticks when it was read, e.g. right at Monday 00:00) is caught up from its first moment.
            last = int(self.times[-1]) if len(self.times) else int(self.week.timestamp() * 1000) - 1
        now = datetime.now(timezone.utc)
        start = datetime.fromtimestamp(last / 1000, timezone.utc)
        # Read at most the last hour of ticks in one go. A longer gap, such as MT5 being shut for a day, is skipped:
        # sending it in one burst overflows the page's queue and stops the updates.
        start = max(start, now - timedelta(hours=1))
        if now <= start:
            return
        found = self.mt5.copy_ticks_range(symbol, start, now, self.mt5.COPY_TICKS_ALL)
        if found is None or not len(found):
            return
        fresh = [
            (msc, round(float(bid), 5))
            for msc, bid, ask in zip(found["time_msc"].tolist(), found["bid"].tolist(), found["ask"].tolist())
            if msc > last and bid > 0 and ask > 0
        ]
        if not fresh:
            return
        with self.lock:
            if symbol != self.symbol:
                return  # the symbol changed while reading; the next poll reads the new one
            for msc, bid in fresh:
                self.times.append(msc)
                self.bids.append(bid)
            for index in range(0, len(fresh), 1000):  # smaller messages for the page
                batch = fresh[index:index + 1000]
                self._publish({"type": "ticks", "symbol": symbol, "ticks": [[msc, bid] for msc, bid in batch]})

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
                try:
                    self.poll_live()  # a brief MT5 hiccup here must not reload the whole week
                except Exception as error:
                    print(f"Live tick problem: {error}", flush=True)
                time.sleep(0.5)
            except Exception as error:  # keep trying through a brief MT5 problem
                print(f"Reader problem: {error}", flush=True)
                self.needs_load = True
                time.sleep(1)


# ---------------------------------------------------------------------------
# Trading. A ticket is checked by MT5 first, and nothing is sent. Send places its order, once.
# ---------------------------------------------------------------------------
# Orders go to the account the MT5 terminal is signed in to. Only demo accounts can trade unless
# LIVE_TRADING_ALLOWED is set to True here, because a real order can lose real money.
LIVE_TRADING_ALLOWED = False
DEMO_MODE = 0            # MT5's trade mode for a demo account
TRADE_MAGIC = 117001     # tags every order this app sends
TRADE_COMMENT = "Live Lab"
TRADE_DEVIATION = 50     # the most price slippage allowed on a market order, in points
TICKET_SECONDS = 60      # a checked ticket can be sent for this long
TICKET_MAX_MOVE = 1.0    # dollars the price may move between a ticket and its send
SYMBOL_FILL_FOK = 1      # bits of a symbol's filling_mode: 1 = fill or kill, 2 = immediate or cancel
SYMBOL_FILL_IOC = 2
# Automatic orders: the page sends one when the line being drawn reaches the threshold.
AUTO_COMMENT = "Live Lab auto"
AUTO_MAGIC = 117002      # tags automatic orders, so their open trades can be counted
AUTO_MAX_OPEN = 1        # no new automatic order while this many automatic trades are still open
AUTO_MIN_GAP = 10        # seconds between two automatic orders, at least
ORDERS_DAYS = 7          # the orders table lists closed trades from this many days back
ORDERS_MAX = 100         # and at most this many rows


class TradeError(ValueError):
    """An order that MT5 or the rules here refuse. The message is shown on the page."""


def ticket_side(payload):
    if payload.get("side") not in ("buy", "sell"):
        raise ValueError("Choose BUY or SELL.")
    return payload["side"]


def ticket_volume(value):
    if not number(value, 0, 100000) or value <= 0:
        raise ValueError("Enter the volume in lots.")
    return float(value)


def dollars_or_none(value, name):
    """A stop loss or take profit, as dollars. Blank means none, returned as 0.0."""
    if value is None or value == "":
        return 0.0
    if not number(value, 0, 100000):
        raise ValueError(f"The {name} must be a number of dollars, or left empty.")
    return float(value)


def entry_price(side, tick, digits):
    """A buy is filled at the ask, a sell at the bid."""
    return round(tick.ask if side == "buy" else tick.bid, digits)


def stop_reference(side, tick, digits):
    """The chart price that a stop loss and take profit are measured from: the bid for a BUY and the ask for a
    SELL, the prices MT5 checks them against. So a $1 stop or take is a $1 move on the chart, and the spread is
    added to a loss and taken from a win."""
    return round(tick.bid if side == "buy" else tick.ask, digits)


def price_move(money, volume, info):
    """How far the price must move for a lot size to win or lose `money` dollars. The dollars do not
    depend on the price level: each dollar of price move is worth volume times the ounces per lot.
    At 0.01 lots on a symbol with 100 ounces per lot, a $1 move is $1."""
    return money / (volume * info.trade_contract_size)


def check_volume(info, volume):
    if volume < info.volume_min - 1e-9 or volume > info.volume_max + 1e-9:
        raise TradeError(f"The volume must be between {info.volume_min:g} and {info.volume_max:g} lots.")
    steps = volume / info.volume_step
    if abs(steps - round(steps)) > 1e-6:
        raise TradeError(f"The volume must be a multiple of {info.volume_step:g} lots.")


def check_levels(info, side, entry, sl, tp, ref=None):
    """The stop loss must be on the losing side of the chart price, and the take profit on the winning side of
    the fill price (so a take smaller than the spread is refused). Each level must be at least the broker's
    minimum distance from the chart price. A value of 0 means none. `ref` is the chart price the levels are
    measured from; it defaults to the fill price."""
    ref = entry if ref is None else ref
    least = info.trade_stops_level * info.point
    sign = 1 if side == "buy" else -1
    if sl:
        if (sl - ref) * sign >= 0:
            raise TradeError("The stop loss is on the wrong side of the price. It must be bigger than the spread.")
        if abs(sl - ref) < least - 1e-9:
            raise TradeError(f"The stop loss is too close to the price. The broker needs at least {least:.{info.digits}f} dollars.")
    if tp:
        if (tp - entry) * sign <= 0:
            raise TradeError("The take profit is smaller than the spread, so it would lose money. Make it bigger than the spread.")
        if abs(tp - ref) < least - 1e-9:
            raise TradeError(f"The take profit is too close to the price. The broker needs at least {least:.{info.digits}f} dollars.")


class Trader:
    """Market orders for the chart's symbol, with an optional stop loss and take profit.

    Check: MT5 checks the order (margin, stops, price) without sending it, and the page gets a ticket
    with the exact prices. Send: the ticket goes out once, only if the price has not moved much and
    MT5 still accepts it.
    """

    def __init__(self, mt5, feed):
        self.mt5 = mt5
        self.feed = feed
        self.lock = threading.Lock()  # one order at a time
        self.tickets = {}
        self.auto_lines = set()  # the lines that already had their automatic order (one try each)
        self.last_auto = 0.0
        self.levels = {}  # stop loss and take profit of closed orders, read once from MT5's history

    def _blocked(self, info, terminal):
        """Why orders are refused right now, or None when they are allowed."""
        if info is None or terminal is None:
            return "MT5 is not connected. Open MT5 and sign in."
        if not terminal.trade_allowed:
            return "Algo trading is off in MT5. Turn on the Algo Trading button, then try again."
        if not info.trade_allowed:
            return "This account is not allowed to trade."
        if info.trade_mode != DEMO_MODE and not LIVE_TRADING_ALLOWED:
            return "This is not a demo account, so orders are blocked. Real orders need LIVE_TRADING_ALLOWED = True in app.py."
        return None

    def account(self):
        info, terminal = self.mt5.account_info(), self.mt5.terminal_info()
        blocked = self._blocked(info, terminal)
        if info is None:
            return {"connected": False, "symbol": self.feed.symbol, "blocked": blocked}
        return {
            "connected": True, "symbol": self.feed.symbol, "login": info.login, "server": info.server,
            "currency": info.currency, "balance": info.balance, "demo": info.trade_mode == DEMO_MODE,
            "blocked": blocked, "auto_open": self._auto_open(self.feed.symbol), "auto_max_open": AUTO_MAX_OPEN,
        }

    def _auto_open(self, symbol):
        """How many trades this app opened automatically are still open on the symbol."""
        positions = self.mt5.positions_get(symbol=symbol)
        return sum(1 for p in positions or () if p.magic == AUTO_MAGIC)

    def _refuse_if_blocked(self):
        reason = self._blocked(self.mt5.account_info(), self.mt5.terminal_info())
        if reason:
            raise TradeError(reason)

    def _market(self):
        symbol = self.feed.symbol
        info = self.mt5.symbol_info(symbol)
        tick = self.mt5.symbol_info_tick(symbol)
        if info is None or tick is None or tick.bid <= 0 or tick.ask <= 0:
            raise TradeError(f"MT5 gives no price for {symbol} right now.")
        return symbol, info, tick

    def _request(self, info, symbol, side, volume, entry, sl, tp, auto=False):
        mt5 = self.mt5
        if info.filling_mode & SYMBOL_FILL_FOK:
            filling = mt5.ORDER_FILLING_FOK
        elif info.filling_mode & SYMBOL_FILL_IOC:
            filling = mt5.ORDER_FILLING_IOC
        else:
            filling = mt5.ORDER_FILLING_RETURN
        return {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": volume,
            "type": mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL,
            "price": entry, "sl": sl, "tp": tp, "deviation": TRADE_DEVIATION,
            "magic": AUTO_MAGIC if auto else TRADE_MAGIC, "comment": AUTO_COMMENT if auto else TRADE_COMMENT,
            "type_time": mt5.ORDER_TIME_GTC, "type_filling": filling,
        }

    def _mt5_check(self, request):
        result = self.mt5.order_check(request)
        if result is None:
            raise TradeError(f"MT5 could not check the order. {self.mt5.last_error()}")
        if result.retcode not in (0, self.mt5.TRADE_RETCODE_DONE):
            raise TradeError(f"MT5 would refuse this order: {result.comment} (code {result.retcode}).")
        return result

    def _forget_old_tickets(self):
        now = time.time()
        for key in [key for key, ticket in self.tickets.items() if now - ticket["made"] > TICKET_SECONDS]:
            del self.tickets[key]

    def check(self, payload):
        """Works out the prices for a ticket and has MT5 check it. Nothing is sent."""
        if not isinstance(payload, dict):
            raise ValueError("Bad request.")
        side = ticket_side(payload)
        volume = ticket_volume(payload.get("volume"))
        stop = dollars_or_none(payload.get("stop"), "stop loss")
        take = dollars_or_none(payload.get("take"), "take profit")
        with self.lock:
            self._refuse_if_blocked()
            symbol, info, tick = self._market()
            check_volume(info, volume)
            entry = entry_price(side, tick, info.digits)
            ref = stop_reference(side, tick, info.digits)
            sign = 1 if side == "buy" else -1
            sl = round(entry - sign * price_move(stop, volume, info), info.digits) if stop else 0.0
            tp = round(ref + sign * price_move(take, volume, info), info.digits) if take else 0.0
            check_levels(info, side, entry, sl, tp, ref)
            result = self._mt5_check(self._request(info, symbol, side, volume, entry, sl, tp))
            currency = self.mt5.account_info().currency
            ticket_id = secrets.token_hex(8)
            self._forget_old_tickets()
            self.tickets[ticket_id] = {
                "symbol": symbol, "side": side, "volume": volume, "entry": entry,
                "sl": sl, "tp": tp, "made": time.time(),
            }
        return {
            "ticket_id": ticket_id, "symbol": symbol, "side": side, "volume": volume, "digits": info.digits,
            "entry": entry, "sl": sl, "tp": tp, "currency": currency, "expires_in": TICKET_SECONDS,
            "loss_at_stop": round(abs(entry - sl) * info.trade_contract_size * volume, 2) if sl else None,
            "profit_at_take": round(abs(tp - entry) * info.trade_contract_size * volume, 2) if tp else None,
            "margin": round(result.margin or 0.0, 2),
        }

    def send(self, payload):
        """Sends a checked ticket's order to MT5. A ticket can be sent once."""
        if not isinstance(payload, dict):
            raise ValueError("Bad request.")
        ticket_id = payload.get("ticket_id")
        with self.lock:
            ticket = self.tickets.pop(ticket_id, None) if isinstance(ticket_id, str) else None
            if ticket is None or time.time() - ticket["made"] > TICKET_SECONDS:
                raise TradeError("This ticket has expired or was already sent. Press BUY or SELL to make a new one.")
            self._refuse_if_blocked()
            symbol, info, tick = self._market()
            if symbol != ticket["symbol"]:
                raise TradeError("The chart is on another symbol now. Make a new ticket.")
            entry = entry_price(ticket["side"], tick, info.digits)
            if abs(entry - ticket["entry"]) > TICKET_MAX_MOVE:
                raise TradeError(
                    f"The price moved from {ticket['entry']:.{info.digits}f} to {entry:.{info.digits}f}. Make a new ticket."
                )
            check_volume(info, ticket["volume"])
            check_levels(info, ticket["side"], entry, ticket["sl"], ticket["tp"], stop_reference(ticket["side"], tick, info.digits))
            request = self._request(info, symbol, ticket["side"], ticket["volume"], entry, ticket["sl"], ticket["tp"])
            self._mt5_check(request)
            result = self._order_send(request)
        return self._placed("Order placed", symbol, info, ticket["side"], ticket["volume"], ticket["sl"], ticket["tp"], result)

    def _order_send(self, request):
        try:
            result = self.mt5.order_send(request)
        except Exception as error:
            raise TradeError(f"MT5 stopped answering while sending ({error}). Check the Trade tab in MT5 before you send again.") from None
        if result is None:
            raise TradeError(f"MT5 gave no answer, so the order may or may not have gone through. Check the Trade tab in MT5. {self.mt5.last_error()}")
        if result.retcode != self.mt5.TRADE_RETCODE_DONE:
            raise TradeError(f"MT5 did not place the order: {result.comment} (code {result.retcode}).")
        return result

    @staticmethod
    def _placed(title, symbol, info, side, volume, sl, tp, result):
        print(f"{title}: {side} {volume} lots {symbol} at {result.price}, order {result.order}, stop {sl}, take {tp}", flush=True)
        return {
            "ok": True, "ticket": result.order, "symbol": symbol, "side": side, "volume": volume,
            "price": result.price, "digits": info.digits, "sl": sl, "tp": tp, "comment": result.comment,
        }

    def auto(self, payload):
        """Places an automatic order right away, with no ticket: the page sends it when the line being
        drawn reaches the threshold. Each line gets one try, automatic orders are at least AUTO_MIN_GAP
        seconds apart, and none is placed while AUTO_MAX_OPEN automatic trades are still open."""
        if not isinstance(payload, dict):
            raise ValueError("Bad request.")
        side = ticket_side(payload)
        volume = ticket_volume(payload.get("volume"))
        stop = dollars_or_none(payload.get("stop"), "stop loss")
        take = dollars_or_none(payload.get("take"), "take profit")
        line_id = payload.get("line_id")
        if not isinstance(line_id, str) or not 0 < len(line_id) <= 80:
            raise ValueError("Bad request.")
        length = payload.get("line_length")
        with self.lock:
            if line_id in self.auto_lines:
                raise TradeError("This line already had its automatic order.")
            self.auto_lines.add(line_id)  # one try per line, whatever happens next
            wait = AUTO_MIN_GAP - (time.time() - self.last_auto)
            if wait > 0:
                raise TradeError(f"Skipped: the last automatic order was less than {AUTO_MIN_GAP} seconds ago.")
            self._refuse_if_blocked()
            symbol, info, tick = self._market()
            open_now = self._auto_open(symbol)
            if open_now >= AUTO_MAX_OPEN:
                raise TradeError(f"Skipped: {open_now} automatic trade(s) still open on {symbol} (the most is {AUTO_MAX_OPEN}).")
            check_volume(info, volume)
            entry = entry_price(side, tick, info.digits)
            ref = stop_reference(side, tick, info.digits)
            sign = 1 if side == "buy" else -1
            sl = round(entry - sign * price_move(stop, volume, info), info.digits) if stop else 0.0
            tp = round(ref + sign * price_move(take, volume, info), info.digits) if take else 0.0
            check_levels(info, side, entry, sl, tp, ref)
            request = self._request(info, symbol, side, volume, entry, sl, tp, auto=True)
            self._mt5_check(request)
            self.last_auto = time.time()
            result = self._order_send(request)
        title = f"Automatic order placed (line {length})" if number(length, 0, 100000) else "Automatic order placed"
        return self._placed(title, symbol, info, side, volume, sl, tp, result)

    def close(self, payload):
        """Closes one open trade this app placed, at the market price: a BUY is closed by a SELL at the
        bid, a SELL by a BUY at the ask. Trades opened elsewhere are refused."""
        if not isinstance(payload, dict) or not isinstance(payload.get("ticket"), int):
            raise ValueError("Bad request.")
        ticket = payload["ticket"]
        mt5 = self.mt5
        with self.lock:
            self._refuse_if_blocked()
            found = [p for p in mt5.positions_get() or () if p.ticket == ticket]
            if not found:
                raise TradeError("This order is not open any more. It may have closed at its stop loss or take profit.")
            p = found[0]
            if p.magic not in (TRADE_MAGIC, AUTO_MAGIC):
                raise TradeError("This trade was not placed from this page, so it is not closed here.")
            info = mt5.symbol_info(p.symbol)
            tick = mt5.symbol_info_tick(p.symbol)
            if info is None or tick is None or tick.bid <= 0 or tick.ask <= 0:
                raise TradeError(f"MT5 gives no price for {p.symbol} right now.")
            side = "sell" if p.type == mt5.POSITION_TYPE_BUY else "buy"  # the opposite deal closes it
            price = entry_price(side, tick, info.digits)
            request = self._request(info, p.symbol, side, p.volume, price, 0.0, 0.0, auto=p.magic == AUTO_MAGIC)
            del request["sl"], request["tp"]
            request["position"] = ticket
            self._mt5_check(request)
            result = self._order_send(request)
        print(f"Order closed: {ticket} {p.volume} lots {p.symbol} at {result.price}", flush=True)
        return {"ok": True, "ticket": ticket, "price": result.price, "digits": info.digits}

    def _digits(self, symbol):
        symbol_info = self.mt5.symbol_info(symbol)
        return symbol_info.digits if symbol_info else 2

    def _levels(self, position_id):
        """The stop loss and take profit an order was placed with (0 means none). A closed order's levels
        are read from MT5's history once and kept."""
        if position_id not in self.levels:
            placed = [o for o in self.mt5.history_orders_get(position=position_id) or () if o.position_id == position_id]
            self.levels[position_id] = (placed[0].sl, placed[0].tp) if placed else (0.0, 0.0)
        return self.levels[position_id]

    def positions(self):
        """The trades this app placed (BUY/SELL tickets and automatic orders), newest first. Open ones
        show the price now and what they win or lose now; closed ones (from the last ORDERS_DAYS days)
        show when and at what price they closed, and what they won or lost."""
        mt5 = self.mt5
        info = mt5.account_info()
        rows = []
        for p in mt5.positions_get() or ():
            if p.magic not in (TRADE_MAGIC, AUTO_MAGIC):
                continue  # opened somewhere else, not by this app
            rows.append({
                "ticket": p.ticket, "symbol": p.symbol, "auto": p.magic == AUTO_MAGIC, "open": True,
                "side": "buy" if p.type == mt5.POSITION_TYPE_BUY else "sell", "volume": p.volume,
                "time": getattr(p, "time_msc", 0) or p.time * 1000,  # same clock as the chart's ticks
                "price_open": p.price_open, "price_current": p.price_current, "time_close": None,
                "sl": p.sl, "tp": p.tp, "profit": round(p.profit, 2), "digits": self._digits(p.symbol),
            })
        # Closed trades: the deal that opened each one carries this app's magic number; the deal
        # that closed it (by its stop loss, take profit or by hand) has the same position id.
        now = datetime.now()
        deals = mt5.history_deals_get(now - timedelta(days=ORDERS_DAYS), now + timedelta(days=1)) or ()
        opened, closed = {}, {}
        for d in deals:
            if d.entry == mt5.DEAL_ENTRY_IN and d.magic in (TRADE_MAGIC, AUTO_MAGIC):
                opened[d.position_id] = d
            elif d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY):
                closed.setdefault(d.position_id, []).append(d)
        for position_id, d_in in opened.items():
            outs = closed.get(position_id)
            if not outs:
                continue  # still open, listed above
            last = max(outs, key=lambda d: d.time_msc)
            sl, tp = self._levels(position_id)
            rows.append({
                "ticket": position_id, "symbol": d_in.symbol, "auto": d_in.magic == AUTO_MAGIC, "open": False,
                "side": "buy" if d_in.type == mt5.DEAL_TYPE_BUY else "sell", "volume": d_in.volume,
                "time": d_in.time_msc or d_in.time * 1000, "price_open": d_in.price,
                "time_close": last.time_msc or last.time * 1000, "price_current": last.price,
                "sl": sl, "tp": tp, "profit": round(sum(d.profit for d in outs), 2),
                "digits": self._digits(d_in.symbol),
            })
        # Newest event first: an open order by when it was placed, a closed one by when it closed.
        rows.sort(key=lambda row: row["time_close"] or row["time"], reverse=True)
        # The money made or lost: closed trades are final, open ones are what they would give if closed now.
        def total(chosen):
            return round(sum(row["profit"] for row in chosen), 2)
        totals = {
            "all": total(rows),
            "closed": total(r for r in rows if not r["open"]), "open": total(r for r in rows if r["open"]),
            "auto": total(r for r in rows if r["auto"]), "ticket": total(r for r in rows if not r["auto"]),
            "count": len(rows), "count_open": sum(1 for r in rows if r["open"]),
        }
        # The spread in dollars per lot, for the readout under the stop loss and take profit boxes.
        tick = mt5.symbol_info_tick(self.feed.symbol)
        symbol_info = mt5.symbol_info(self.feed.symbol)
        spread_per_lot = None  # None when MT5 gives no price
        if tick and symbol_info and tick.ask >= tick.bid:
            spread_per_lot = round((tick.ask - tick.bid) * symbol_info.trade_contract_size, 2)
        return {"connected": info is not None, "currency": info.currency if info else "",
                "days": ORDERS_DAYS, "totals": totals, "positions": rows[:ORDERS_MAX],
                "spread_per_lot": spread_per_lot}


class Handler(BaseHTTPRequestHandler):
    feed = None
    trader = None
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
        if parsed.path == "/api/symbols":
            week = week_start(datetime.now(timezone.utc))
            return self._json(200, {"symbols": self.feed.available, "symbol": self.feed.symbol,
                                    "week_start_ms": int(week.timestamp() * 1000)})
        if parsed.path == "/api/styles":
            return self._json(200, load_styles())
        if parsed.path == "/api/account":
            return self._json(200, self.trader.account())
        if parsed.path == "/api/positions":
            return self._json(200, self.trader.positions())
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
            if self.path == "/api/order/check":
                return self._json(200, self.trader.check(payload))
            if self.path == "/api/order/send":
                return self._json(200, self.trader.send(payload))
            if self.path == "/api/order/close":
                return self._json(200, self.trader.close(payload))
            if self.path == "/api/order/auto":
                return self._json(200, self.trader.auto(payload))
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

    if not mt5.initialize(MT5_TERMINAL):
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Is Live Lab already open in another window?") from None
    gold = xau_symbols(mt5)
    if not gold:
        raise SystemExit("MT5 has no XAUUSD symbol on this login. Sign in to the account that has one.")
    account = mt5.account_info()
    Handler.feed = WeekFeed(mt5, gold[0])
    Handler.feed.available = gold
    Handler.feed.login = account.login if account else None
    Handler.trader = Trader(mt5, Handler.feed)
    print("Gold symbols on this login: " + ", ".join(gold), flush=True)
    threading.Thread(target=Handler.feed.run, daemon=True).start()
    print(f"Loading the week from {week_start(datetime.now(timezone.utc)):%Y-%m-%d %H:%M} UTC until now for {Handler.feed.symbol}.", flush=True)
    print(f"Open http://{HOST_NAME}:{PORT}  (close this window to stop)", flush=True)
    print("Trading: " + ("LIVE orders allowed" if LIVE_TRADING_ALLOWED else "demo accounts only"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
