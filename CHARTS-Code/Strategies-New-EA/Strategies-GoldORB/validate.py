"""Validation for GOLD ORB (port).

Runs strategy.py on the MT5 history of XAUUSDm (read only), prints the results and writes them to
the results file next to this file. No orders are sent and no tick data is saved.

Run: python -B validate.py [H1 | M15 | M5]. H1 is the default. Each name is a full run of its own, with the
same rules and inputs, on bars of that size: H1 writes validation-results.txt, M15 writes
validation-results-M15.txt and M5 writes validation-results-M5.txt.

Main test: the author's inputs in dollars (stop $4.00, target $12.00, trailing from $7.00 at $1.00),
which is 400/1200/700/100 points on a 2-digit gold symbol.
Also shown: the same numbers typed as points on this 3-digit symbol (stop $0.40 etc.), and the
trailing stop switched off.

Results: dollars per ounce, and R, where 1 R is the stop distance of the trade. The drawdown is shown
in percent for a fixed 1% risk per trade (no compounding), and is compared with the author's 10% halt.
An open trade at the newest bar is valued at that bar's close.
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
HISTORY_FROM = datetime(2021, 11, 15, tzinfo=timezone.utc)  # the same window as the other validations
RUNS = {  # MT5 timeframe, words used in the report, words used in the verdict, results file
    "H1": {"timeframe": mt5.TIMEFRAME_H1, "bars": "hourly", "inside": "hour", "finer": "minute",
           "file": "validation-results.txt"},
    "M15": {"timeframe": mt5.TIMEFRAME_M15, "bars": "15-minute", "inside": "15-minute bar", "finer": "one-minute",
            "file": "validation-results-M15.txt"},
    "M5": {"timeframe": mt5.TIMEFRAME_M5, "bars": "5-minute", "inside": "5-minute bar", "finer": "one-minute",
           "file": "validation-results-M5.txt"},
}
SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
DAY_MS = 86400000
RISK_PERCENT = 1.0          # the author's sizing: 1% of balance per trade
EQUITY_HALT_PERCENT = 10.0  # the author's equity drawdown halt
GRID_STOP = (3.0, 4.0, 5.0)
GRID_TARGET = (9.0, 12.0, 15.0)
LITERAL = {"stop": 0.40, "target": 1.20, "trail_start": 0.70, "trail": 0.10}  # 400/1200/700/100 points, 3-digit gold
PASS_MIN_OOS_TRADES = 100
PASS_NEARBY_SHARE = 2 / 3


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


def fetch(run):
    if not mt5.initialize():
        raise SystemExit(f"Could not attach to MT5. Open it and sign in. {mt5.last_error()}")
    mt5.symbol_select(SYMBOL, True)
    point = mt5.symbol_info(SYMBOL).point
    now = datetime.now(timezone.utc)
    h1 = mt5.copy_rates_range(SYMBOL, run["timeframe"], HISTORY_FROM, now)
    mt5.shutdown()
    if h1 is None or len(h1) < 500:
        raise SystemExit("MT5 returned too little history for " + SYMBOL)
    h1 = h1[:-1]  # the newest bar is still forming
    return {
        "point": point,
        "h1": {"time": [int(v) * 1000 for v in h1["time"].tolist()], "open": h1["open"].tolist(),
               "high": h1["high"].tolist(), "low": h1["low"].tolist(), "close": h1["close"].tolist(),
               "spread": h1["spread"].tolist()},
    }


def risk_of(trade):
    """The distance from the entry to the stop the trade started with (1 R)."""
    return abs(trade[1] - trade[2])


def with_open(trades, data, open_list):
    """The closed trades, plus each open trade valued at the newest closed bar."""
    last_ms = data["h1"]["time"][-1]
    last_close = data["h1"]["close"][-1]
    last_spread = data["h1"]["spread"][-1] * data["point"]
    out = list(trades)
    for pos in open_list:
        price = last_close if pos["side"] > 0 else last_close + last_spread  # sells close at the ask
        out.append([pos["entry_ms"], pos["entry"], pos["initial"], last_ms, price, "open at last price", pos["side"]])
    return out


def stats(trades):
    pnl = [t[6] * (t[4] - t[1]) for t in trades]  # side x (exit - entry), in dollars per ounce
    r = [p / risk_of(t) for p, t in zip(pnl, trades)]
    wins = sum(1 for p in pnl if p > 0)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p <= 0)
    count = len(trades)
    return {
        "trades": count,
        "win": 100.0 * wins / count if count else 0.0,
        "pf": gross_win / gross_loss if gross_loss else float("inf"),
        "net": sum(pnl),
        "net_r": sum(r),
        "avg_r": sum(r) / count if count else 0.0,
    }


def drawdown_r(trades):
    """The largest fall of the running total of R, with the trades in the order they closed."""
    running = peak = worst = 0.0
    for tr in sorted(trades, key=lambda x: x[3]):
        running += tr[6] * (tr[4] - tr[1]) / risk_of(tr)
        peak = max(peak, running)
        worst = min(worst, running - peak)
    return worst


def pf_text(value):
    return "no losses" if value == float("inf") else f"{value:.2f}"


def table_row(label, s):
    return (f"{label:<26}{s['trades']:>7}{s['win']:>8.1f}{pf_text(s['pf']):>10}"
            f"{s['net']:>+11.2f}{s['net_r']:>+9.1f}{s['avg_r']:>+9.3f}")


def main(name):
    run = RUNS[name]
    data = fetch(run)
    out = []

    def say(text=""):
        print(text)
        out.append(text)

    point = data["point"]
    say(f"Validation: {strategy.NAME} on {run.get('symbol', SYMBOL)}, {run['bars']} bars")
    say(f"{run['bars'].capitalize()} bars from {utc(data['h1']['time'][0])} to {utc(data['h1']['time'][-1])} "
        f"({run.get('clock', 'MT5 server time')})")
    say(f"On this symbol 1 point = {point} dollars. Main test: stop $4.00, target $12.00, "
        f"trailing from $7.00 at $1.00 behind.")
    say(run.get("spread_text", "Spread: the MT5 spread recorded on each bar.")
        + " Results: dollars per ounce, and R (1 R = stop distance).")
    say()

    base = strategy.run(data)
    closed = base["trades"]
    full = with_open(closed, data, base["open_list"])
    in_closed = [t for t in closed if t[0] < SPLIT_MS]
    oos_closed = [t for t in closed if t[0] >= SPLIT_MS]
    oos_full = [t for t in full if t[0] >= SPLIT_MS]

    say(f"{'Period':<26}{'Trades':>7}{'Win %':>8}{'PF':>10}{'Net $':>11}{'Net R':>9}{'Avg R':>9}")
    say(table_row("All, closed only", stats(closed)))
    say(table_row("All, open at last price", stats(full)))
    say(table_row("In-sample", stats(in_closed)))
    say(table_row("Out-of-sample, closed", stats(oos_closed)))
    say(table_row("Out-of-sample, with open", stats(oos_full)))
    say()

    reasons = {}
    for tr in closed:
        reasons[tr[5]] = reasons.get(tr[5], 0) + 1
    say("Closed trades by exit: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())))
    for side, name in ((1, "Buys"), (-1, "Sells")):
        s = stats([t for t in closed if t[6] == side])
        say(f"{name} (closed): {s['trades']} trades, win {s['win']:.1f}%, PF {pf_text(s['pf'])}, "
            f"net {s['net_r']:+.1f} R")
    days = {tr[0] // DAY_MS for tr in closed}
    say(f"Trading days with a closed trade: {len(days)}, trades per such day: "
        f"{len(closed) / len(days):.2f}" if days else "No trades.")
    say(f"Bars that touched both the stop and the target (stop taken first): {base['ambiguous']}")
    for pos in base["open_list"]:
        side = "buy" if pos["side"] > 0 else "sell"
        say(f"Open {side} from {utc(pos['entry_ms'])} at {pos['entry']:.3f}, stop {pos['stop']:.3f}")
    worst = drawdown_r(full)
    worst_pct = worst * RISK_PERCENT
    say(f"Largest drop from a peak (open trades included): {worst:.1f} R = {worst_pct:.1f}% of the balance "
        f"at {RISK_PERCENT:g}% risk per trade. The author's halt is {EQUITY_HALT_PERCENT:g}%: "
        f"{'would have been hit' if worst_pct <= -EQUITY_HALT_PERCENT else 'not reached'}.")
    say()

    say("Same numbers typed as points on this symbol (stop $0.40, target $1.20, trailing $0.70 / $0.10):")
    literal = strategy.run(data, LITERAL)
    lit_full = with_open(literal["trades"], data, literal["open_list"])
    say(table_row("Literal, all with open", stats(lit_full)))
    say(table_row("Literal, out-of-sample", stats([t for t in lit_full if t[0] >= SPLIT_MS])))
    say()

    say("Trailing stop switched off:")
    notrail = strategy.run(data, {"trailing": False})
    nt_full = with_open(notrail["trades"], data, notrail["open_list"])
    say(table_row("No trailing, all with open", stats(nt_full)))
    say(table_row("No trailing, out-of-sample", stats([t for t in nt_full if t[0] >= SPLIT_MS])))
    say()

    say("Optimistic bound: on bars that touch both levels, the best price comes first (trailing moves first too):")
    optimistic = strategy.run(data, {"optimistic": True})
    opt_full = with_open(optimistic["trades"], data, optimistic["open_list"])
    opt_oos = [t for t in opt_full if t[0] >= SPLIT_MS]
    say(table_row("Optimistic, all with open", stats(opt_full)))
    say(table_row("Optimistic, out-of-sample", stats(opt_oos)))
    say()

    say("Nearby settings: out-of-sample profit factor, open trades at last price")
    say("  target \\ stop  " + "".join(f"{'stop $' + format(sl, '.1f'):>11}" for sl in GRID_STOP))
    grid = []
    for tp in GRID_TARGET:
        cells = []
        for sl in GRID_STOP:
            res = strategy.run(data, {"stop": sl, "target": tp})
            s_out = stats([t for t in with_open(res["trades"], data, res["open_list"]) if t[0] >= SPLIT_MS])
            grid.append(s_out)
            cells.append(f"{pf_text(s_out['pf']):>11}")
        say(f"  target ${tp:<6.1f}" + "".join(cells))
    say()

    oos = stats(oos_full)
    profitable = sum(1 for s in grid if s["pf"] > 1)
    checks = [
        ("Out-of-sample profit factor above 1.0", oos["pf"] > 1),
        (f"At least {PASS_MIN_OOS_TRADES} out-of-sample trades ({oos['trades']} so far, "
         f"{sum(1 for t in oos_closed)} closed)", oos["trades"] >= PASS_MIN_OOS_TRADES),
        (f"At least two thirds of the nearby settings profitable out-of-sample ({profitable} of {len(grid)})",
         profitable >= PASS_NEARBY_SHARE * len(grid)),
    ]
    say("Pass rules")
    for label, ok in checks:
        say(f"  {'PASS' if ok else 'FAIL'}  {label}")
    say(f"Overall: {'PASS' if all(ok for _, ok in checks) else 'FAIL'}")
    say()

    opt_pf = stats(opt_oos)["pf"]
    if oos["pf"] <= 1 and opt_pf <= 1:
        verdict = "Both bounds lose money out-of-sample: the rules do not make a profit on this data."
    elif oos["pf"] <= 1 < opt_pf:
        verdict = (f"The result depends on the order of moves inside each {run['inside']}: it needs "
                   f"{run['finer']} data to decide. Not proven either way.")
    else:
        verdict = "Profitable out-of-sample even with the pessimistic order."
    say("Verdict: " + verdict)

    target = HERE / run["file"]
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Saved to {target}")


if __name__ == "__main__":
    name = sys.argv[1].upper() if len(sys.argv) > 1 else "H1"
    if name not in RUNS:
        raise SystemExit(f"Unknown run {name}. Use one of: {', '.join(RUNS)}")
    main(name)
