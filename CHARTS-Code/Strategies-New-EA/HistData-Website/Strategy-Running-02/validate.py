"""Validation for EMA 9/21 crossover (buys only), on the HistData zip files inside this folder.

It runs strategy.py on the hourly bars from downloaded_bars.py, prints the results and writes them to
validation-results.txt next to this file, together with the facts about the data it used. It reads nothing
outside this folder, uses no trading platform, contacts no broker and sends no orders.

The procedure:
- the bars run from 15 Nov 2021 00:00 UTC to the newest full hour in the zip files (the newest hour is left out);
- in-sample is before 1 Jan 2024, out-of-sample is on or after it;
- a trade still open at the newest bar is valued at that bar's close ("open at last price");
- the largest drop from a peak counts the open trade bar by bar;
- the pass rules are checked on the out-of-sample results of the nearby settings (stop and fast average below).
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import downloaded_bars  # noqa: E402  the only source of bars: the zip files and the cache, both in this folder
import strategy  # noqa: E402

SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after
GRID_STOP = (1.5, 2.0, 2.5)  # stop = ATR x (the strategy's value is 2.0)
GRID_FAST = (8, 9, 10)       # fast average in hours (the strategy's value is 9; the slow average stays 21)
PASS_MIN_OOS_TRADES = 100
PASS_NEARBY_SHARE = 2 / 3


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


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
    realized = peak = worst = 0.0
    idx = 0
    for k in range(len(t)):
        while idx < len(spans) and spans[idx][1] is not None and spans[idx][1] <= t[k]:
            realized += spans[idx][4]
            idx += 1
        floating = 0.0
        if idx < len(spans) and spans[idx][0] <= t[k]:
            floating = spans[idx][3] * (c[k] - spans[idx][2])
        equity = realized + floating
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def pf_text(value):
    return "no losses" if value == float("inf") else f"{value:.2f}"


def table_row(label, s):
    return (f"{label:<24}{s['trades']:>7}{s['win']:>8.1f}{pf_text(s['pf']):>10}"
            f"{s['net']:>+11.1f}{s['avg']:>+10.2f}")


def data_lines(info):
    """The facts about the data, printed before the results so they can be checked against them."""
    report = info["zip_report"]
    return [
        "Data used (all of it inside this folder)",
        f"  Zip files: {len(info['files'])} in {info['folder']}, {info['file_bytes'] / 1_000_000:.1f} MB",
        f"  One-minute rows read: {sum(r['minutes_read'] for r in report)}. Skipped: "
        f"{sum(r['repeated_skipped'] for r in report)} repeated, "
        f"{sum(r['before_start_skipped'] for r in report)} before 15 Nov 2021. "
        f"Out of order in the files, then sorted: {sum(r['out_of_order'] for r in report)}",
        f"  Cache: {info['cache']} ({info['bars_source']}; built {info['built_utc']} UTC)",
        f"  Hourly bars used: {info['count']}. The newest hour, {info['left_out_utc']} UTC, is left out "
        f"because it can still be forming",
        f"  Period: {utc(info['first_ms'])} to {utc(info['last_ms'])} (UTC)",
        f"  Bars whose high or low does not contain the open and close: {info['ohlc_violations']}",
        "  Hourly bars per year: " + ", ".join(f"{y} {n}" for y, n in sorted(info["bars_per_year"].items())),
        f"  Prices: bid, dollars per ounce. Spread: {info['spread_text']} on every bar, "
        f"a fixed assumption (the data has no spread)",
    ]


def definition_lines():
    return [
        "Definitions",
        "  Trade: entered at the open of the bar after the signal, plus the spread. Closed by its stop, or at the next bar's open after the fast average crosses back below the slow one (EMA cross down).",
        "  Points: side x (exit price - entry price), in dollars per ounce. Side is +1 for a long trade.",
        "  Win: a closed trade with more than 0 points. Win %: wins divided by trades.",
        "  PF (profit factor): gross profit divided by gross loss. Net: the points of all trades added up. Avg/trade: Net divided by trades.",
        "  Open at last price: a trade still open at the newest bar, valued at that bar's close.",
        "  Largest drop: the largest fall of equity from a peak, checked bar by bar. Equity is the closed trades' points plus the open trade's points at each bar's close.",
        "  In-sample: trades entered before 1 Jan 2024. Out-of-sample: trades entered on or after 1 Jan 2024.",
        "  Nearby settings: stop 1.5, 2.0 and 2.5 x ATR, each with a fast average of 8, 9 and 10 hours (slow average 21 hours): 9 settings; out-of-sample PF.",
        "  Pass rules: out-of-sample PF above 1.0; at least 100 out-of-sample trades; at least two thirds of the nearby settings (6 of 9) with PF above 1.0.",
    ]


def main():
    data, info = downloaded_bars.load_data()
    out = []

    def say(text=""):
        print(text)
        out.append(text)

    say(f"Validation: {strategy.NAME} on {info['symbol']}, hourly bars from the zip files in this folder")
    say()
    for line in data_lines(info):
        say(line)
    say()
    say("Results are in price points (dollars per ounce).")
    say()

    base = strategy.run(data)
    closed = base["trades"]
    full = with_open(closed, data, base["open"])
    in_closed = [t for t in closed if t[0] < SPLIT_MS]
    oos_closed = [t for t in closed if t[0] >= SPLIT_MS]
    oos_full = [t for t in full if t[0] >= SPLIT_MS]
    say(f"{'Period':<24}{'Trades':>7}{'Win %':>8}{'PF':>10}{'Net':>11}{'Avg/trade':>10}")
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
    if base["open"]:
        o = base["open"]
        say(f"Open trade: long from {utc(o['entry_ms'])} at {o['entry']:.3f}, stop {o['stop']:.3f}, "
            f"valued at {data['h1']['close'][-1]:.3f}")
    drop = floating_drop(data, closed, base["open"])
    say(f"Largest drop from a peak, open trade included bar by bar: {drop:.1f} points")
    say()

    say("Nearby settings: out-of-sample profit factor, open trade at last price")
    grid = []
    say("  fast \\ stop " + "".join(f"{'stop ' + str(sl) + 'x':>11}" for sl in GRID_STOP))
    for fast in GRID_FAST:
        cells = []
        for sl in GRID_STOP:
            res = strategy.run(data, {"stop_atr": sl, "fast": fast})
            s_out = stats([t for t in with_open(res["trades"], data, res["open"]) if t[0] >= SPLIT_MS])
            grid.append(s_out)
            cells.append(f"{pf_text(s_out['pf']):>11}")
        say(f"  fast {fast:<7}" + "".join(cells))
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
    say()
    for line in definition_lines():
        say(line)

    target = HERE / "validation-results.txt"
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Saved to {target.relative_to(HERE)}")


if __name__ == "__main__":
    main()
