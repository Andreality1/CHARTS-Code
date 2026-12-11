"""Backtest: 9/21 EMA crossover on XAUUSD 1-hour bars, long only (PineForge rules).

Rules
- Entry: the 9 EMA crosses above the 21 EMA on a closed bar. Buy at the next bar's
  open, plus the spread.
- Stop: 2 x ATR(14) below the entry, using the ATR of the signal bar.
- Exit: the 9 EMA crosses back below the 21 EMA on a closed bar. Sell at the next
  bar's open, minus nothing (the bid is the bar price).
- The stop is checked on every bar's low. It fills at the stop, or at the open if
  the bar opens below it.
- No take-profit, no shorts.

Run: python ema_crossover_backtest.py
Reads history from the MT5 terminal that is open and signed in. Writes
ema_crossover_trades.csv next to this file.
"""

import csv
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

HERE = Path(__file__).resolve().parent
SYMBOL = "XAUUSDm"
TIMEFRAME = mt5.TIMEFRAME_H1
HISTORY_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # about five years back
FAST, SLOW, ATR_LEN, STOP_ATR = 9, 21, 14, 2.0
WARMUP = 50  # bars before the first possible signal, so every indicator has settled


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


def backtest(times, opens, highs, lows, closes, spreads, point):
    fast, slow = ema(closes, FAST), ema(closes, SLOW)
    atr = atr_wilder(highs, lows, closes, ATR_LEN)
    trades = []
    in_position = False
    pending_entry = pending_exit = False
    signal_atr = 0.0
    entry = stop = entry_time = None

    def close(exit_time, exit_price, reason):
        trades.append({
            "entry_time": entry_time, "entry": entry, "stop": stop, "exit_time": exit_time,
            "exit": exit_price, "pnl": exit_price - entry, "reason": reason,
        })

    for i in range(WARMUP, len(closes)):
        # 1. Orders from the previous bar's close fill at this bar's open.
        if pending_exit and in_position:
            close(times[i], opens[i], "EMA cross down")
            in_position = pending_exit = False
        if pending_entry and not in_position:
            entry = opens[i] + spreads[i] * point  # buy at the ask
            entry_time = times[i]
            stop = entry - STOP_ATR * signal_atr
            in_position = True
            pending_entry = False
        # 2. Stop, checked on the bar's low.
        if in_position and lows[i] <= stop:
            close(times[i], min(stop, opens[i]), "stop")
            in_position = pending_exit = False
        # 3. Signals on this bar's close, acted on at the next bar's open.
        crossed_up = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        crossed_down = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
        if in_position and crossed_down:
            pending_exit = True
        if not in_position and crossed_up:
            pending_entry = True
            signal_atr = atr[i]

    if in_position:
        close(times[-1], closes[-1], "end of data")
    return trades, fast, slow, atr


def fetch_bars(mt5, symbol):
    """Completed 1-hour bars from HISTORY_FROM to now, from an MT5 terminal that is already open."""
    mt5.symbol_select(symbol, True)
    point = mt5.symbol_info(symbol).point
    rates = mt5.copy_rates_range(symbol, TIMEFRAME, HISTORY_FROM, datetime.now(timezone.utc))
    if rates is None or len(rates) < WARMUP + 2:
        raise SystemExit("MT5 returned no usable history for " + symbol)
    rates = rates[:-1]  # the newest bar is still forming
    columns = {name: rates[name].tolist() for name in ("time", "open", "high", "low", "close", "spread")}
    times = [datetime.fromtimestamp(t, timezone.utc) for t in columns["time"]]
    return times, columns["open"], columns["high"], columns["low"], columns["close"], columns["spread"], point


def stats(trades):
    pnl = [t["pnl"] for t in trades]
    wins = [p for p in pnl if p > 0]
    gross_win, gross_loss = sum(wins), -sum(p for p in pnl if p <= 0)
    equity, peak, worst = 1.0, 1.0, 0.0
    for t in trades:  # all of the account in every trade, compounded
        equity *= t["exit"] / t["entry"]
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1)
    return {
        "trades": len(trades),
        "win_rate": 100 * len(wins) / len(trades) if trades else 0.0,
        "profit_factor": gross_win / gross_loss if gross_loss else float("inf"),
        "net_points": sum(pnl),
        "return_pct": 100 * (equity - 1),
        "max_drawdown_pct": 100 * worst,
    }


def main():
    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    times, opens, highs, lows, closes, spreads, point = fetch_bars(mt5, SYMBOL)
    mt5.shutdown()
    trades, _, _, _ = backtest(times, opens, highs, lows, closes, spreads, point)

    overall = stats(trades)
    print(f"{SYMBOL} H1, {times[0]:%Y-%m-%d} to {times[-1]:%Y-%m-%d}, {len(times)} bars, point {point}")
    print(f"Trades {overall['trades']}  win rate {overall['win_rate']:.1f}%  profit factor {overall['profit_factor']:.2f}")
    print(f"Net {overall['net_points']:+.2f} price units  return {overall['return_pct']:+.1f}%  "
          f"max drawdown {overall['max_drawdown_pct']:.1f}%")
    print()
    print(f"{'Year':<6}{'Trades':>8}{'Win %':>8}{'PF':>7}{'Return %':>10}")
    by_year = {}
    for t in trades:
        by_year.setdefault(t["exit_time"].year, []).append(t)
    for year in sorted(by_year):
        s = stats(by_year[year])
        print(f"{year:<6}{s['trades']:>8}{s['win_rate']:>8.1f}{s['profit_factor']:>7.2f}{s['return_pct']:>+10.1f}")

    out = HERE / "ema_crossover_trades.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["entry_time_utc", "entry", "exit_time_utc", "exit", "pnl", "reason"])
        for t in trades:
            writer.writerow([t["entry_time"].isoformat(), round(t["entry"], 3), t["exit_time"].isoformat(),
                             round(t["exit"], 3), round(t["pnl"], 3), t["reason"]])
    print(f"\nWrote {len(trades)} trades to {out}")


if __name__ == "__main__":
    main()
