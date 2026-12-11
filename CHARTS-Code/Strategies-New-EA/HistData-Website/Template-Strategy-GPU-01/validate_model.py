"""The standard validation for one model. Its strategy.py is run on the saved HistData bars in the cache folder of this
template (see histdata_cache.py), and the results are written into the model's own folder as three reports:
validation-results-HISTDATA-H1.txt, -M15.txt and -M5.txt. The Live Lab reads those reports, so its numbers can be
checked against them.

The checks are the same for every model: the table of results, the pass rules, and the nearby settings when the
model defines them (NEARBY in its strategy.py). The extra checks of the GOLD ORB validation in the HistData program
(the literal-points run, trailing switched off and the optimistic bound) are not part of this standard. No orders are sent.

Run from this folder:   python -B validate_model.py example-moving-average
A model is a folder in this folder with a strategy.py. To start one, copy the example folder.
"""
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent                    # the template folder
sys.path.insert(0, str(HERE))
import histdata_cache  # noqa: E402  the saved bars

SYMBOL = "XAUUSD (HistData)"
POINT = 0.001
SPREAD_POINTS = 200                                       # the same assumption as the GOLD ORB validation
SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)   # in-sample before, out-of-sample after
DAY_MS = 86400000
PASS_MIN_OOS_TRADES = 100
PASS_NEARBY_SHARE = 2 / 3
REPORTS = (("H1", "hourly"), ("M15", "15-minute"), ("M5", "5-minute"))   # bars name, wording in the report


def load_model(folder):
    """The model's strategy.py, loaded from its folder. It must define NAME, RULES, PARAMS and run."""
    path = folder / "strategy.py"
    if not path.exists():
        raise SystemExit(f"There is no strategy.py in {folder}")
    spec = importlib.util.spec_from_file_location("model_strategy", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("NAME", "RULES", "PARAMS", "run"):
        if not hasattr(module, name):
            raise SystemExit(f"{path} does not define {name}")
    return module


def payload(columns):
    """The bars in the shape a model reads: times in milliseconds, prices, spread in points. The newest bar is left
    out, because it is still forming."""
    count = len(columns["time"]) - 1
    return {"point": POINT, "h1": {
        "time": [int(t) * 1000 for t in columns["time"][:count]],
        "open": list(columns["open"][:count]),
        "high": list(columns["high"][:count]),
        "low": list(columns["low"][:count]),
        "close": list(columns["close"][:count]),
        "spread": [SPREAD_POINTS] * count}}


def utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")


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


def cell_pf(s):
    """The profit factor of a row, or 'no trades' when the row has none (its PF would otherwise read 'no losses')."""
    return "no trades" if s["trades"] == 0 else pf_text(s["pf"])


def table_row(label, s):
    return (f"{label:<26}{s['trades']:>7}{s['win']:>8.1f}{cell_pf(s):>10}"
            f"{s['net']:>+11.2f}{s['net_r']:>+9.1f}{s['avg_r']:>+9.3f}")


def report(model, data, wording):
    """The lines of one report. The numbers are computed the same way as in the GOLD ORB validation."""
    out = []

    def say(text=""):
        out.append(text)

    say(f"Validation: {model.NAME} on {SYMBOL}, {wording} bars")
    say(f"{wording.capitalize()} bars from {utc(data['h1']['time'][0])} to {utc(data['h1']['time'][-1])} (UTC)")
    values = ", ".join(f"{key} {value}" for key, value in model.PARAMS.items())
    say(f"On this symbol 1 point = {POINT} dollars. Values in strategy.py: {values}.")
    say("Spread: 200 points ($0.20) on every bar, a typical Exness spread. HistData has bid prices only, so the "
        "spread is an assumption. Results: dollars per ounce, and R (1 R = stop distance).")
    say()

    base = model.run(data)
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
    for side, label in ((1, "Buys"), (-1, "Sells")):
        s = stats([t for t in closed if t[6] == side])
        say(f"{label} (closed): {s['trades']} trades, win {s['win']:.1f}%, PF {cell_pf(s)}, "
            f"net {s['net_r']:+.1f} R")
    days = {tr[0] // DAY_MS for tr in closed}
    say(f"Trading days with a closed trade: {len(days)}, trades per such day: {len(closed) / len(days):.2f}"
        if days else "No trades.")
    say(f"Bars that touched both the stop and the target (stop taken first): {base.get('ambiguous', 0)}")
    for pos in base["open_list"]:
        side = "buy" if pos["side"] > 0 else "sell"
        say(f"Open {side} from {utc(pos['entry_ms'])} at {pos['entry']:.3f}, stop {pos['stop']:.3f}")
    worst = drawdown_r(full)
    say(f"Largest drop from a peak (open trades included): {worst:.1f} R = {worst:.1f}% of the balance "
        f"at 1% risk per trade.")
    say()

    grid = []
    nearby = getattr(model, "NEARBY", None) or {}
    if len(nearby) == 2:
        (name_c, values_c), (name_r, values_r) = list(nearby.items())
        say("Nearby settings: out-of-sample profit factor, open trades at last price")
        say(f"  {name_r} \\ {name_c}  " + "".join(f"{name_c} {v:<8.1f}" for v in values_c))
        for r in values_r:
            cells = []
            for c in values_c:
                res = model.run(data, {name_c: c, name_r: r})
                s_out = stats([t for t in with_open(res["trades"], data, res["open_list"]) if t[0] >= SPLIT_MS])
                grid.append(s_out)
                cells.append(f"{cell_pf(s_out):>12}")
            say(f"  {name_r} {r:<8.1f}" + "".join(cells))
        say()

    oos = stats(oos_full)
    checks = [
        ("Out-of-sample profit factor above 1.0", oos["trades"] > 0 and oos["pf"] > 1),
        (f"At least {PASS_MIN_OOS_TRADES} out-of-sample trades ({oos['trades']} so far, {len(oos_closed)} closed)",
         oos["trades"] >= PASS_MIN_OOS_TRADES),
    ]
    if grid:
        profitable = sum(1 for s in grid if s["trades"] > 0 and s["pf"] > 1)
        checks.append((f"At least two thirds of the nearby settings profitable out-of-sample "
                       f"({profitable} of {len(grid)})", profitable >= PASS_NEARBY_SHARE * len(grid)))
    else:
        checks.append(("Nearby settings: not tested, the model defines no NEARBY", None))
    say("Pass rules")
    for label, ok in checks:
        state = "NOT TESTED" if ok is None else ("PASS" if ok else "FAIL")
        say(f"  {state}  {label}")
    if any(ok is False for _, ok in checks):
        overall = "FAIL"
    elif any(ok is None for _, ok in checks):
        overall = "INCOMPLETE: the nearby settings were not tested"
    else:
        overall = "PASS"
    say(f"Overall: {overall}")
    say()
    if oos["trades"] == 0:
        verdict = "No trades out-of-sample: the rules are not tested on this data."
    elif oos["pf"] <= 1:
        verdict = "Out-of-sample profit factor is at or below 1: the rules do not make a profit on this data."
    else:
        verdict = "Profitable out-of-sample on this data."
    say("Verdict: " + verdict)
    return "\n".join(out) + "\n"


def main(folder):
    if folder.name.startswith("_"):
        raise SystemExit(f"{folder.name} is the template. Copy it to a new folder and validate the copy.")
    model = load_model(folder)
    bars, source = histdata_cache.load()
    print(f"Model: {model.NAME}. Bars from the {source}.", flush=True)
    for key, wording in REPORTS:
        text = report(model, payload(bars[key]), wording)
        print(text, end="", flush=True)
        target = folder / f"validation-results-HISTDATA-{key}.txt"
        target.write_text(text, encoding="utf-8")
        print(f"Saved to {target}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Give one model folder, for example: validate_model.py example-moving-average")
    model_folder = Path(sys.argv[1])
    main(model_folder if model_folder.is_absolute() else HERE / model_folder)
