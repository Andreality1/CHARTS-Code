"""Validation for Trend Pullback.

Runs strategy.py on the MT5 history of XAUUSDm (read only), prints the results and writes them to
validation-results.txt next to this file. No orders are sent and no tick data is saved.

An open trade at the newest bar is valued at that bar's close and counted as "open at last price".
The largest drop counts the open trade bar by bar.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import strategy  # noqa: E402
import MetaTrader5 as mt5  # noqa: E402

SYMBOL = "XAUUSDm"
H1_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # the same trading window as the other validations
SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
GRID_FAST = (40, 50, 60)
GRID_SLOW = (150, 200, 250)
GRID_STOP = (1.5, 2.0, 2.5)
PASS_MIN_OOS_TRADES = 100
PASS_NEARBY_SHARE = 2 / 3


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def fetch():
    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    mt5.symbol_select(SYMBOL, True)
    point = mt5.symbol_info(SYMBOL).point
    h1 = mt5.copy_rates_range(SYMBOL, mt5.TIMEFRAME_H1, H1_FROM, datetime.now(timezone.utc))
    mt5.shutdown()
    if h1 is None or len(h1) < 800:
        raise SystemExit("MT5 returned too little history for " + SYMBOL)
    h1 = h1[:-1]  # the newest hourly bar is still forming
    return {
        "point": point,
        "h1": {"time": [int(v) * 1000 for v in h1["time"].tolist()], "open": h1["open"].tolist(),
               "high": h1["high"].tolist(), "low": h1["low"].tolist(), "close": h1["close"].tolist(),
               "spread": h1["spread"].tolist()},
    }


def with_open(trades, data, open_trade):
    """The closed trades, plus the open trade valued at the newest closed bar's close."""
    if not open_trade:
        return list(trades)
    last_ms = data["h1"]["time"][-1]
    last_close = data["h1"]["close"][-1]
    return list(trades) + [[open_trade["entry_ms"], open_trade["entry"], open_trade["stop"], last_ms,
                            last_close, "open at last price", open_trade["side"]]]


def stats(trades):
    pnl = [t[6] * (t[4] - t[1]) for t in trades]  # side x (exit - entry), in price points
    wins = sum(1 for p in pnl if p > 0)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p <= 0)
    count = len(trades)
    return {
        "trades": count,
        "win": 100.0 * wins / count if count else 0.0,
        "pf": gross_win / gross_loss if gross_loss else float("inf"),
        "net": sum(pnl),
        "avg": sum(pnl) / count if count else 0.0,
    }


def floating_drop(data, trades, open_trade):
    """The largest fall of the account from a peak, with the open trade valued at every bar's close."""
    t, c = data["h1"]["time"], data["h1"]["close"]
    spans = [[tr[0], tr[3], tr[1], tr[6], tr[6] * (tr[4] - tr[1])] for tr in trades]
    if open_trade:
        spans.append([open_trade["entry_ms"], None, open_trade["entry"], open_trade["side"], 0.0])
    realized = worst = 0.0
    peak = None
    idx = 0
    for k in range(len(t)):
        while idx < len(spans) and spans[idx][1] is not None and spans[idx][1] <= t[k]:
            realized += spans[idx][4]
            idx += 1
        floating = 0.0
        if idx < len(spans) and spans[idx][0] <= t[k]:
            floating = spans[idx][3] * (c[k] - spans[idx][2])
        equity = realized + floating
        if peak is None or equity > peak:
            peak = equity
        worst = min(worst, equity - peak)
    return worst


def pf_text(value):
    return "no losses" if value == float("inf") else f"{value:.2f}"


def table_row(label, s):
    return (f"{label:<26}{s['trades']:>7}{s['win']:>8.1f}{pf_text(s['pf']):>10}"
            f"{s['net']:>+11.1f}{s['avg']:>+10.2f}")


def main():
    data = fetch()
    out = []

    def say(text=""):
        print(text)
        out.append(text)

    say(f"Validation: {strategy.NAME} on {SYMBOL}, hourly bars")
    say(f"Hourly bars from {utc(data['h1']['time'][0])} to {utc(data['h1']['time'][-1])} (UTC)")
    say("Results are in price points (dollars per ounce).")
    say()

    base = strategy.run(data)
    closed = base["trades"]
    full = with_open(closed, data, base["open"])
    in_closed = [t for t in closed if t[0] < SPLIT_MS]
    oos_closed = [t for t in closed if t[0] >= SPLIT_MS]
    oos_full = [t for t in full if t[0] >= SPLIT_MS]
    say(f"{'Period':<26}{'Trades':>7}{'Win %':>8}{'PF':>10}{'Net':>11}{'Avg/trade':>10}")
    say(table_row("All, closed only", stats(closed)))
    say(table_row("All, open at last price", stats(full)))
    say(table_row("In-sample", stats(in_closed)))
    say(table_row("Out-of-sample, closed", stats(oos_closed)))
    say(table_row("Out-of-sample, with open", stats(oos_full)))
    say()
    if base["open"]:
        o = base["open"]
        side = "long" if o["side"] > 0 else "short"
        say(f"Open trade: {side} from {utc(o['entry_ms'])} at {o['entry']:.3f}, stop {o['stop']:.3f}, "
            f"valued at {data['h1']['close'][-1]:.3f}")
    drop = floating_drop(data, closed, base["open"])
    say(f"Largest drop from a peak, open trade included bar by bar: {drop:.1f} points")
    say()

    say("Nearby settings: out-of-sample profit factor, open trade at last price")
    grid = []
    for fast in GRID_FAST:
        say(f"Fast average {fast} hours")
        say("  slow average  " + "".join(f"{'stop ' + str(m) + 'x':>11}" for m in GRID_STOP))
        for slow in GRID_SLOW:
            cells = []
            for m in GRID_STOP:
                res = strategy.run(data, {"fast": fast, "slow": slow, "stop_atr": m})
                s_out = stats([t for t in with_open(res["trades"], data, res["open"]) if t[0] >= SPLIT_MS])
                grid.append(s_out)
                cells.append(f"{pf_text(s_out['pf']):>11}")
            say(f"  {slow:<14}" + "".join(cells))
    say()

    oos = stats(oos_full)
    profitable = sum(1 for s in grid if s["pf"] > 1)
    checks = [
        ("Out-of-sample profit factor above 1.0", oos["pf"] > 1),
        (f"At least {PASS_MIN_OOS_TRADES} out-of-sample trades ({oos['trades']} so far, "
         f"{len(oos_closed)} closed)", oos["trades"] >= PASS_MIN_OOS_TRADES),
        (f"At least two thirds of the nearby settings profitable out-of-sample ({profitable} of {len(grid)})",
         profitable >= PASS_NEARBY_SHARE * len(grid)),
    ]
    say("Pass rules")
    for label, ok in checks:
        say(f"  {'PASS' if ok else 'FAIL'}  {label}")
    say(f"Overall: {'PASS' if all(ok for _, ok in checks) else 'FAIL'}")

    target = HERE / "validation-results.txt"
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Saved to {target}")


if __name__ == "__main__":
    main()
