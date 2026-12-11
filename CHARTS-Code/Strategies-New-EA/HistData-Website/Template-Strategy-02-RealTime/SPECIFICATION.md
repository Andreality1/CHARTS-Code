# Specification: how each algorithm is represented, validated and compared

This is the reference for every algorithm tested in this template. It describes what the code does now. Nothing in the code was changed to write it. The decisions in section 12 need your confirmation before they become the standard.

## 1. Purpose

Test algorithms implemented in this template on the older HistData bars. Every algorithm gets the same data, costs, periods, checks and chart, so their results can be compared fairly.

## 2. Data

| Item | Value |
|---|---|
| Source | HistData one-minute XAU/USD bars: 16 zip files, 15 Nov 2021 to 13 Nov 2026. They stay in the project; the template does not read them. |
| Bars in the template | `cache\bars.bin` and `cache\index.json`: M5 345,808 bars, M15 115,278, H1 28,838, D1 1,540 |
| Time | UTC. HistData times are Eastern without daylight saving, so 5 hours are added. |
| Prices | Bid prices: open, high, low, close |
| Out-of-order rows | Some one-minute rows (from June 2026 on) are out of order. They are sorted before the bars are built. |
| Forming bar | The newest bar of each series is left out of every run. |

## 3. Costs and fills

| Item | Value |
|---|---|
| One point | $0.001 |
| Spread | 200 points = $0.20 on every bar. This is the median spread in the saved Exness bars. |
| Buy | Enters at the next bar's open plus the spread (the ask). Its stop and target are checked on bid prices. |
| Sell | Enters at the next bar's open (the bid). Its stop and target are checked on ask prices, which are bid plus the spread. |
| Signal timing | A signal on a bar's close enters at the next bar's open. |
| Gap past a level | If a bar opens past the stop or the target, the trade fills at that open. |
| Stop and target in one bar | The stop is taken first. The bar is counted as "ambiguous". |
| Not modelled | Commission, slippage, swaps, and spread spikes (up to about $2 near the daily break, seen in earlier checks). |

Today each algorithm applies these fills in its own `run()`. See decision 1 in section 12.

## 4. The algorithm contract (`strategy.py`)

One folder per algorithm, containing one `strategy.py`.

| Name | Read by | Meaning |
|---|---|---|
| `NAME` | chart, validation | Name shown on the page and in the reports |
| `RULES` | chart | Short text of the rules |
| `PARAMS` | validation | Default values, as a dictionary |
| `PARAM_INFO` | chart | The values the chart shows: key, label, min, max, step |
| `run(data, params=None, full_lines=False, start_ms=None)` | chart, validation | The rules. Returns the dictionary described below. |
| `NEARBY` | validation (optional) | Two parameters with three values each, for the nearby-settings check |
| `OWN_CHART` | chart (optional) | True shows the history page with the Days and hours tab |
| `FORWARD_TEST` | chart (optional) | True starts a forward test (section 8.4) |
| `LINE_BARS` | not read by the chart | Used only by the example's `run()`, to limit the lines it returns |

**Inputs to `run()`:** `data["h1"]` holds the bars of the timeframe being tested: `time` (milliseconds), `open`, `high`, `low`, `close`, and `spread` (points). `data["point"]` is the price of one point. The newest bar is already removed.

**Outputs of `run()`:** a dictionary with:
- `trades`: closed trades, each `[entry_ms, entry, initial stop, exit_ms, exit, reason, side]`. `side` is 1 for a buy and -1 for a sell. `reason` is, for example, `stop` or `target`.
- `open_list`: open trades, each with side, entry time, entry price, stop, initial stop, and whether the stop was moved.
- `open`: the last open trade, or None.
- `lines`: indicator lines for the chart (name, style, times, values).
- `marks`: optional markers.
- `status`: a short text, for example "Flat".
- `paths`: the stop path of each trade.
- `position`: 1, -1 or 0 for each bar.
- `pending`: an order waiting for the next open, or None.
- `ambiguous`: how many bars touched both the stop and the target.

An algorithm may hold more than one trade at a time; `open_list` is a list. The example holds one.

## 5. Result definitions

- **Trade value** = side × (exit − entry), in dollars per ounce (a one-ounce position).
- **1 R** = the distance from the entry to the initial stop, the stop the trade opened with. A moved stop does not change 1 R.
- **R of a trade** = trade value ÷ 1 R.
- **Win** = a trade whose value is above zero. A zero result is not a win.
- **Win %** = wins ÷ trades × 100.
- **PF (profit factor)** = total of winning values ÷ total of losing values. Shown as "no losses" when there are no losing trades.
- **Net $** = sum of trade values. **Net R** = sum of R. **Avg R** = Net R ÷ trades.
- **Open trade value:** valued at the last bar. A buy is valued at that bar's close; a sell at its close plus the spread.
- **Largest drop:** the largest fall of the running total of R from its highest point. Trades are taken in exit order, with open trades included. It is shown in R and as a percentage of the balance at 1% risk per trade, with no compounding, so 1 R = 1% of the balance.

## 6. Periods

- **In-sample:** trades entered before 1 Jan 2024, 00:00 UTC. About 2.1 years, from 15 Nov 2021.
- **Out-of-sample:** trades entered from 1 Jan 2024, 00:00 UTC, to the end of the data (13 Nov 2026). About 2.9 years.
- A trade belongs to the period of its entry time.

The split date is decision 2 in section 12.

## 7. The validation (the same for every algorithm)

Each algorithm gets three full runs with the same parameter values: H1 (hourly bars), M15 (15-minute bars) and M5 (5-minute bars). Each run writes a report into the algorithm's folder: `validation-results-HISTDATA-H1.txt`, `-M15.txt` and `-M5.txt`.

### 7.1 The results table

Five rows, with the same names in the report, the chart and the compare table.

| Row | Trades counted |
|---|---|
| All, closed only | closed trades |
| All, open at last price | closed trades and the open trade |
| In-sample | closed trades entered before the split |
| Out-of-sample, closed | closed trades entered from the split |
| Out-of-sample, with open | closed trades and the open trade, entered from the split |

Each row shows: trades, Win %, PF, Net $, Net R, Avg R.

### 7.2 The rest of each report

- Closed trades by exit reason.
- Buys and sells (closed): trades, Win %, PF, Net R.
- Trading days with a closed trade, and trades per such day. Days are UTC days of entry.
- Bars that touched both the stop and the target (the stop is taken first).
- Open trades: side, entry time and price, and stop.
- Largest drop (section 5).
- Nearby settings grid (section 7.3).
- Pass rules and overall result (section 7.4).
- A verdict line.

### 7.3 The nearby settings grid

It takes the two parameters in `NEARBY`, with three values each. The grid is 3 × 3. Each cell is the out-of-sample PF with open trades valued at the last price. The two parameters take that cell's values, and every other parameter stays at its value in `PARAMS`.

### 7.4 Pass rules

All three rules use the row "Out-of-sample, with open".

| Rule | Test |
|---|---|
| P1 | PF above 1.0 |
| P2 | At least 100 trades |
| P3 | At least 6 of the 9 nearby cells have PF above 1.0 (two thirds) |

**Overall result:** FAIL if any rule fails. INCOMPLETE if the algorithm has no `NEARBY`, so P3 is not tested. PASS otherwise.

**Verdict line:** "Profitable out-of-sample on this data" when PF is above 1.0. Otherwise it says the rules "do not make a profit on this data".

The thresholds are decision 3 and the rows used are decision 4 in section 12. Where the nearby values come from is decision 5.

## 8. The chart (how results are presented)

### 8.1 Test page (`/chart`), for an algorithm without `OWN_CHART`

- Title: "Test chart: full history of this strategy".
- Buttons: "Run the test" and "Back to defaults".
- Its validation note still names "validation-results.txt" (see 8.5).

### 8.2 History page, for `OWN_CHART = True`

The tab is "Days and hours: the strategy history". It appears only when `OWN_CHART` is True.

- **Candles:** Days (the starting setting), Hours, 15 min, 5 min. Days and Hours show the hourly run, which is the H1 report. 15 min uses the M15 run, and 5 min uses the M5 run. Each run uses its own bars.
- **Period:** 1 month, 3 months, 1 year, 3 years (the starting setting), All history.
- **Markers:**
  - A green arrow up is a buy, and a red arrow down is a sell short. Each arrow sits in the column of its entry candle, under the candles, and never touches a candle.
  - A blue square is a trade closed in profit, and a yellow square one closed at a loss (a close at the entry price counts as a loss). Each square sits in the column of its exit candle, under the candles.
  - The line between an arrow and its square is always horizontal, at the height of the square, under the candles it spans. It starts 12 px under the lowest candle of its span. If it would touch another trade's line or marker, it moves down a row (14 px) until it does not.
  - An open trade shows only its arrow. No stop lines are drawn.
  - Other lines come from the algorithm's `lines`.
- **Trades entered in this period:** a table and a count. Below it, the win rate and profit factor of the closed trades in the period.
- **Values you set:** the boxes come from `PARAM_INFO`. "Run with these values" reruns the three timeframes in memory. "Back to defaults" restores `PARAMS`. Nothing is written to `strategy.py`.
- **Compare with the file:** the five rows of 7.1, showing the chart's numbers, the report's numbers, and "same" or "different". Rounding differences are allowed. The comparison only means something at the default values. At other values the page says the file does not apply.
- **Drawing checks:** the page checks each drawn level (entry, stop, target, stop path, exit bar, exit reason, and which level was hit first) against the trade record, to within $0.002.
- **Ticks:** the chart's ticks are the week file's closed one-minute bars (four ticks per minute, the feed brief's source A), then the live closed bars and ticks from the MT5 feed in shared memory (see `live-lab/feed_source.py`).

### 8.3 Launch and refresh

The launcher uses ports 8789 to 8799 and picks the first free one. The status refreshes every second.

### 8.4 Forward test (optional, not used yet)

With `FORWARD_TEST = True`, the first run writes `forward_test.json` into the algorithm's folder. It holds the time of the first hourly bar not yet closed. Later runs read that time. The saved bars end on 13 Nov 2026, so the forward test cannot move forward until new bars are added. The note written inside that file still says "live MT5 bars", which is out of date (see 8.5).

### 8.5 Wording to fix (no decision needed)

- The history panel says "In-sample, before 2024". The report and the compare table say "In-sample".
- The test page's validation note (`chart.html`) says "validation-results.txt". The reports are one file per timeframe.
- The history legend mentions "session high and low", which is a GOLD ORB line. The legend should come from the algorithm.
- The forward test note says "live MT5 bars".

## 9. Parameters

### 9.1 Algorithm parameters

The example's values, as an illustration:

| Key | Label | Default | Min | Max | Step | Nearby values |
|---|---|---|---|---|---|---|
| fast | Fast average (bars) | 20 | 2 | 100 | 1 | not varied |
| slow | Slow average (bars) | 50 | 5 | 300 | 1 | not varied |
| stop | Stop ($ from entry) | 4.0 | 0.5 | 15.0 | 0.1 | 3.0, 4.0, 5.0 |
| target | Target ($ from entry) | 12.0 | 1.0 | 40.0 | 0.1 | 9.0, 12.0, 15.0 |

For each new algorithm, fill in the same table: the source's own name for each input, what it means, its unit, its default, its range, its step, and its nearby values. If the source gives a default, record it. If a value was changed when the algorithm was implemented, say so and say why.

### 9.2 Fixed values (the same for every algorithm)

| Name | Value | Used for |
|---|---|---|
| POINT | 0.001 dollars | price of one point |
| SPREAD_POINTS | 200 | spread on every bar |
| SPLIT | 1 Jan 2024, 00:00 UTC | in-sample and out-of-sample |
| PASS_MIN_OOS_TRADES | 100 | rule P2 |
| PASS_NEARBY_SHARE | 2/3 | rule P3 (6 of 9) |
| Drop display | 1% per trade, no compounding | largest drop |
| Runs | H1, M15, M5 | the three reports |

## 10. Procedure for each algorithm

1. Create the algorithm's folder with a `strategy.py` and a `SOURCE.md`. `SOURCE.md` records where the algorithm came from, its rules in words, and what changed when it was implemented.
2. Map its inputs to `PARAMS` and `PARAM_INFO`, set `NEARBY`, and write `run()` to the contract in section 4.
3. From `Template-Strategy-01`, run the validation: `python -B validate_model.py <folder>`.
4. Start the chart: `live-lab\start_chart.bat <folder>`. Check that the compare table shows "same" for H1, M15 and M5.
5. Record the result in `SOURCE.md`: the overall result for each timeframe and the five table rows.

## 11. Limits

- One symbol (XAU/USD), one source (HistData, bid prices), no ticks.
- A fixed spread of 200 points. No commission or slippage.
- One period, from November 2021 to November 2026. The out-of-sample part is about 2.9 years.
- The pass rules are a filter, not proof. A pass with a profit factor just above 1.0 is weak evidence.
- The results are for learning and comparison. They are not a recommendation.

## 12. Decisions to confirm

| No. | Decision | Today | Proposed |
|---|---|---|---|
| 1 | Who applies costs and fills | each algorithm, in its own `run()` | the template, for every algorithm |
| 2 | Split date | 1 Jan 2024 | keep |
| 3 | Pass thresholds | PF above 1.0; 100 trades; 6 of 9 nearby cells | keep |
| 4 | Rows used by the pass rules | "Out-of-sample, with open" | keep, or closed trades only |
| 5 | Nearby values | each algorithm chooses its own | one common rule, for example each parameter ±25% of its default, rounded to its step |
| 6 | Spread | 200 points | keep, and add a 400-point run as a sensitivity row |
| 7 | Values for H1, M15 and M5 | the same values for all three | keep |
| 8 | Drop display | 1% per trade, no compounding | keep |

Wording fixes in 8.5 can be made as soon as you confirm this list.
