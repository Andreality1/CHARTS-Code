"""Backtest of short-timeframe XAUUSD strategies, long only, with spread on every trade.

Each strategy is a set of rules on closed bars:
- Entry: the signal is read on a closed bar; the buy fills at the next bar's open, plus the spread.
- Stop: entry minus stop_mult x ATR(14) of the signal bar. Checked on every bar's low.
- Target (optional): entry plus target_r x the risk. Checked on every bar's high.
- Exit: a signal exit fills at the next bar's open; a time stop fills at the bar's close.

Results are reported two ways:
- Points: price move per trade, after the spread.
- R: each trade's result divided by its risk (entry minus stop). The equity curve risks
  1% of the account per trade, compounded, so drawdown is realistic.

The data is split in time: the first 70% of bars is "in sample" and the last 30% is
"out of sample". A rule that only works in sample is not a finding.

Run: python scalp_backtest.py
"""

from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5

SYMBOL = "XAUUSDm"
RISK_PER_TRADE = 0.01


def ema(values, length):
    alpha = 2 / (length + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(out[-1] + alpha * (value - out[-1]))
    return out


def rsi_wilder(closes, length):
    out = [50.0] * len(closes)
    gains = losses = 0.0
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        gain, loss = max(change, 0.0), max(-change, 0.0)
        if i <= length:
            gains += gain / length
            losses += loss / length
            if i == length:
                out[i] = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
        else:
            gains = (gains * (length - 1) + gain) / length
            losses = (losses * (length - 1) + loss) / length
            out[i] = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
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


def fetch(timeframe, days):
    """Completed bars for the last `days` days from the MT5 terminal that is open."""
    now = datetime.now(timezone.utc)
    mt5.symbol_select(SYMBOL, True)
    point = mt5.symbol_info(SYMBOL).point
    rates = mt5.copy_rates_range(SYMBOL, timeframe, now - timedelta(days=days), now)
    if rates is None or len(rates) < 300:
        raise SystemExit(f"MT5 returned too little history for {SYMBOL}: {mt5.last_error()}")
    rates = rates[:-1]  # the newest bar is still forming
    cols = {name: rates[name].tolist() for name in ("time", "open", "high", "low", "close", "spread")}
    cols["times"] = [datetime.fromtimestamp(t, timezone.utc) for t in cols["time"]]
    cols["point"] = point
    return cols


def simulate(bars, entry_signal, exit_signal, atr, stop_mult, target_r, max_hold, warmup):
    times, opens, highs, lows, closes = bars["times"], bars["open"], bars["high"], bars["low"], bars["close"]
    spreads, point = bars["spread"], bars["point"]
    trades = []
    pos = None
    pend_entry = pend_exit = False
    signal_atr = 0.0

    def finish(i, price, reason):
        trades.append({
            "entry_time": pos["time"], "entry": pos["entry"], "stop": pos["stop"],
            "exit_time": times[i], "exit": price, "reason": reason,
            "risk": pos["entry"] - pos["stop"],
            "pnl": price - pos["entry"],
            "R": (price - pos["entry"]) / (pos["entry"] - pos["stop"]),
        })

    for i in range(warmup, len(closes)):
        if pos is not None and pend_exit:
            finish(i, opens[i], "signal exit")
            pos = None
            pend_exit = False
        if pend_entry and pos is None:
            entry = opens[i] + spreads[i] * point
            stop = entry - stop_mult * signal_atr
            target = entry + target_r * (entry - stop) if target_r else None
            pos = {"time": times[i], "entry": entry, "stop": stop, "target": target, "bars": 0}
            pend_entry = False
        if pos is not None:
            pos["bars"] += 1
            if lows[i] <= pos["stop"]:
                finish(i, min(pos["stop"], opens[i]), "stop")
                pos = None
                pend_exit = False
            elif pos["target"] is not None and highs[i] >= pos["target"]:
                finish(i, max(pos["target"], opens[i]), "target")
                pos = None
                pend_exit = False
            elif pos["bars"] >= max_hold:
                finish(i, closes[i], "time stop")
                pos = None
                pend_exit = False
        if pos is None and entry_signal[i]:
            pend_entry = True
            signal_atr = atr[i]
        if pos is not None and exit_signal is not None and exit_signal[i]:
            pend_exit = True
    if pos is not None:
        finish(len(closes) - 1, closes[-1], "end of data")
    return trades


def summarize(trades, days):
    if not trades:
        return {"trades": 0}
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in losses)
    equity, peak, worst = 1.0, 1.0, 0.0
    for t in trades:
        equity *= 1 + RISK_PER_TRADE * t["R"]
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1)
    return {
        "trades": len(trades),
        "per_day": len(trades) / days,
        "win_rate": 100 * len(wins) / len(trades),
        "profit_factor": gross_win / gross_loss if gross_loss else float("inf"),
        "avg_points": sum(t["pnl"] for t in trades) / len(trades),
        "avg_R": sum(t["R"] for t in trades) / len(trades),
        "return_pct": 100 * (equity - 1),
        "max_drawdown_pct": 100 * worst,
    }


def run(name, bars, days, entry_signal, exit_signal, atr, stop_mult, target_r, max_hold, warmup=250):
    trades = simulate(bars, entry_signal, exit_signal, atr, stop_mult, target_r, max_hold, warmup)
    cut = bars["times"][int(len(bars["times"]) * 0.7)]
    in_sample = [t for t in trades if t["entry_time"] < cut]
    out_sample = [t for t in trades if t["entry_time"] >= cut]
    span_in = (cut - bars["times"][0]).days or 1
    span_out = (bars["times"][-1] - cut).days or 1
    return {
        "name": name,
        "all": summarize(trades, days),
        "in": summarize(in_sample, span_in),
        "out": summarize(out_sample, span_out),
        "trades": trades,
    }


def strategies(bars):
    closes, highs, lows, opens = bars["close"], bars["high"], bars["low"], bars["open"]
    atr = atr_wilder(highs, lows, closes, 14)
    rsi2 = rsi_wilder(closes, 2)
    ema5, ema21 = ema(closes, 5), ema(closes, 21)
    ema50, ema200 = ema(closes, 50), ema(closes, 200)
    n = len(closes)

    # 1. RSI(2) pullback in an uptrend. Buy when price is above the 200 EMA and RSI(2) drops below 10.
    #    Sell on the first close above the 5 EMA, or after 48 bars (4 hours). Stop: 2 ATR.
    rsi_entry = [closes[i] > ema200[i] and rsi2[i] < 10 for i in range(n)]
    rsi_exit = [closes[i] > ema5[i] for i in range(n)]
    yield run("RSI(2) pullback, 200 EMA trend", bars, bars["days"], rsi_entry, rsi_exit, atr, 2.0, None, 48)

    # 2. EMA pullback. Uptrend when the 50 EMA is above the 200 EMA. Buy when a bar dips to the 21 EMA
    #    and closes back above it on a bullish candle. Stop: 1.5 ATR. Target: 1.5 times the risk.
    pull_entry = [
        ema50[i] > ema200[i] and lows[i] <= ema21[i] and closes[i] > ema21[i] and closes[i] > opens[i]
        for i in range(n)
    ]
    yield run("EMA pullback 21, 1.5R target", bars, bars["days"], pull_entry, None, atr, 1.5, 1.5, 60)


def rsi2_rules(bars):
    """The RSI(2) pullback, as the backtest and the chart panel both use it."""
    closes, highs, lows = bars["close"], bars["high"], bars["low"]
    atr = atr_wilder(highs, lows, closes, 14)
    rsi2 = rsi_wilder(closes, 2)
    ema5, ema200 = ema(closes, 5), ema(closes, 200)
    n = len(closes)
    return {
        "entry": [closes[i] > ema200[i] and rsi2[i] < 10 for i in range(n)],
        "exit": [closes[i] > ema5[i] for i in range(n)],
        "atr": atr, "stop_mult": 2.0, "target_r": None, "max_hold": 48,
        "lines": {"trend": ema200, "exit": ema5},
        "rsi2": rsi2, "ema5": ema5, "ema200": ema200, "closes": closes,
    }


def main():
    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    for label, timeframe, days in (("M5", mt5.TIMEFRAME_M5, 180), ("M1", mt5.TIMEFRAME_M1, 30)):
        bars = fetch(timeframe, days)
        bars["days"] = days
        print(f"\n== {SYMBOL} {label}: {len(bars['times'])} bars, {bars['times'][0]:%Y-%m-%d} to {bars['times'][-1]:%Y-%m-%d}")
        print(f"{'Strategy':<34}{'Part':<5}{'Trades':>7}{'/day':>7}{'Win %':>7}{'PF':>6}{'Avg R':>8}{'Ret %':>8}{'MaxDD %':>9}")
        for result in strategies(bars):
            for part in ("all", "in", "out"):
                s = result[part]
                if not s.get("trades"):
                    print(f"{result['name']:<34}{part:<5}{0:>7}")
                    continue
                pf = f"{s['profit_factor']:.2f}" if s["profit_factor"] != float("inf") else "inf"
                print(f"{result['name']:<34}{part:<5}{s['trades']:>7}{s['per_day']:>7.1f}{s['win_rate']:>7.1f}"
                      f"{pf:>6}{s['avg_R']:>+8.3f}{s['return_pct']:>+8.1f}{s['max_drawdown_pct']:>9.1f}")
    mt5.shutdown()


if __name__ == "__main__":
    main()
