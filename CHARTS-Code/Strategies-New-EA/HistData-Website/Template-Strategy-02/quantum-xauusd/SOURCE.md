# Quantum XAUUSD Silver Trader: source and port

This folder holds the template's current strategy. `strategy.py` is a port of the MQL5 expert named below. The expert was downloaded and read. It was not compiled or run.

## Source

| Item | Value |
|---|---|
| Expert | Quantum XAUUSD Silver Trader, XPro by Xander, version 1.1 (25 Oct 2026) |
| Author | Cristhian Gaibor (Xander), MQL5 Code Base item 73622 |
| Page | https://www.mql5.com/en/code/73622 |
| File | Quantum_XAUUSD_Silver_Trader.mq5, 57,857 bytes |
| SHA-256 | 58AAC58D1BA56AB25A48E7F2421A87B19B0FEE31638E656FAED5E815592D292D |
| Downloaded | 29 Nov 2026, from https://www.mql5.com/en/code/download/73622/Quantum_XAUUSD_Silver_Trader.mq5 |
| Copy kept | `source\Quantum_XAUUSD_Silver_Trader.mq5`, unchanged |
| Author's terms | "Open source. Use it as it is, adapt it, build your own version on top of it." The file header says "Provided as is, use at your own risk." |

## The rules in words

- **Score.** On each closed bar, four terms are added, each with its weight: the RSI distance from 50, the ADX strength, the gap between the 50 and 200 simple averages (in points), and a trend-consistency term.
- **Filter.** No entry while the consistency is below 0.35.
- **Entry.** A score above +0.65 buys, and below -0.65 sells, at the next bar's open (buys at the ask).
- **Exits.** The stop is 8 ATR from the entry. The target is 0.7 ATR from the entry, and never closer than 0.5 ATR.
- **Trailing.** Once a trade is 1 ATR in profit, its stop follows the best price at 1.5 to 4 ATR behind it, depending on the consistency.
- **Limits.** The code has no limit on open trades.

## Triggers in strategy.py

| Function | What it does | Parameters |
|---|---|---|
| rsi_trigger | RSI distance from 50 | rsi_period, rsi_weight |
| adx_trigger | ADX strength, measured from 20 | adx_period, adx_weight |
| average_gap_trigger | fast average minus slow average, in points | fast_ma, slow_ma, ma_weight |
| consistency_trigger | trend consistency | consistency_period, consistency_weight |
| consistency_filter | no entry while the consistency is below the floor | volatility_floor |
| decision | buy above +threshold, sell below -threshold, otherwise nothing | threshold |
| entry levels (in run) | stop and target in ATR multiples | atr_period, sl_atr, tp_atr, min_bars |
| trailing_distance and the trailing step (in _trail) | trailing distance and activation | trail_base, trail_max, trail_activation, trail_sensitivity |

To add a trigger: write one function that returns a value for each bar, add its keys to PARAMS and PARAM_INFO, add its term to the score in run(), and run the three validation runs again.

## Inputs ported

| Source input | Generic default | Used (gold) | Parameter | Min to max, step | Nearby |
|---|---|---|---|---|---|
| InpSignalThreshold | 0.65 | 0.65 | threshold | 0.1 to 2.0, 0.05 | |
| InpUseRSI, InpRSIWeight | on, 2.0 | 2.0 | rsi_weight | 0 to 4, 0.1 (0 = off) | |
| InpRSIPeriod | 14 | 14 | rsi_period | 5 to 30, 1 | |
| InpUseADX, InpADXWeight | on, 1.0 | 1.0 | adx_weight | 0 to 4, 0.1 (0 = off) | |
| InpADXPeriod | 14 | 14 | adx_period | 5 to 30, 1 | |
| InpUseMA, InpMAWeight | on, 1.0 | 1.0 | ma_weight | 0 to 4, 0.1 (0 = off) | |
| InpFastMAPeriod | 50 | 50 | fast_ma | 10 to 100, 1 | |
| InpSlowMAPeriod | 200 | 200 | slow_ma | 50 to 300, 1 | |
| InpUseChaosInSignal, InpChaosWeight | on, 1.0 | 1.0 | consistency_weight | 0 to 4, 0.1 (0 = off) | |
| InpChaosPeriod | 20 | 20 | consistency_period | 5 to 60, 1 | |
| InpUseChaosFilter, InpChaosThreshold | on, 0.35 | 0.35 | volatility_floor | 0 to 1, 0.01 | |
| InpATRPeriod | 14 | 14 | atr_period | 10 to 50, 1 | |
| InpATRMultSL | 4.0 | 8.0 (gold preset) | sl_atr | 1 to 15, 0.1 | 6, 8, 10 |
| InpTPtoSL | 0.7 | 0.7 (gold preset) | tp_atr | 0.5 to 5, 0.1 | 0.5, 0.7, 0.9 |
| InpMinBarsBetweenTrades | 3 | 1 (gold preset) | min_bars | 0 to 10, 1 | |
| InpUseTrailing | on | on | trailing (fixed in PARAMS) | | |
| InpBaseTrailATRMult | 1.5 | 1.5 (gold preset) | trail_base | 0.5 to 5, 0.1 | |
| InpMaxTrailATRMult | 4.0 | 4.0 | trail_max | 1 to 8, 0.1 | |
| InpTrailActivation | 1.0 | 1.0 | trail_activation | 0.1 to 5, 0.1 | |
| InpChaosSensitivity | 0.7 | 0.7 | trail_sensitivity | 0 to 2, 0.05 | |

The nearby values follow the proposed rule in decision 5 of `SPECIFICATION.md`: each value is 25% either side of the default, rounded to its step. That decision is not yet confirmed. For sl_atr (default 8) the values are 6, 8 and 10. For tp_atr (default 0.7) they are 0.5, 0.7 and 0.9.

## Left out

| Expert section | Inputs | Why |
|---|---|---|
| 1) Money management | risk per trade, position caps, risk up or down after wins and losses, micro mode, margin | Lot sizing. The template measures one ounce per trade. |
| 5) Capital protection | daily and total drawdown limits, daily loss limit, hard stop | They depend on the account size and the lot size. The "Largest drop" row shows the drawdown instead. |
| 7) Adaptive state engine | InpUseState, InpStateWeight, InpStateInfluence, InpStates, decay, update and memory | A random term. Replaced by its average (difference 1). |
| 2) Adaptive weights | six weights that learn from results | Replaced by the expert's starting value of 0.5 (difference 2). |
| 8) Optimization | random search in the Strategy Tester, saved parameter files | Not part of the rules. |
| 6) Silver presets | the XAGUSD values | The template holds gold only. |
| Broker checks | market-hours, stop-level and margin checks, price rounding | Broker-specific. The template's bars have no such data. |

## Where the port differs from the expert

1. **Random state replaced by its average.** The expert draws a random state on each bar (`MathRand`, seeded from the clock). The port uses 0 in the score and 0.25 in the trailing multiplier. Those are the averages.
2. **Adaptive weights fixed at 0.5.** The expert changes its six weights after every deal. The port keeps the starting value of 0.5 (see finding F).
3. **Trailing checked once per bar.** The expert checks it on every tick, at most every 30 seconds. The port uses the bar's best bid for buys and its best ask for sells.
4. **Closed bars only.** The expert reads the bar that has just opened (shift 0). The port takes the signal on the closed bar and enters at the next bar's open, the template's standard.
5. **Wilder smoothing** for RSI, ADX and ATR, the standard definitions. MetaTrader's exact values were not compared.
6. **Fills follow the template.** Buys enter at the ask and sells at the bid. Stops and targets are checked on bids for buys and asks for sells. On a bar that touches both, the stop is taken first. Gaps fill at the open.
7. **The three runs** use H1, M15 and M5 bars with the same bar counts (decision 7 of the specification).
8. **The expert's corrections are kept.** The slow average is at least the fast average plus 10. The ATR period is at least 10. The target is at least 0.5 ATR.
9. **No limit on open trades.** The expert has none in its code. In MetaTrader the free-margin check is the only limit.

## What the code reading showed

A. **The average gap decides nearly every signal.** The gap term is weight x 0.5 x (fast minus slow) / point (lines 630 to 632). With the template's point of $0.001, one dollar of gap gives 500 points of score. The threshold of 0.65 is passed by a gap of about a tenth of a cent. The RSI, ADX and consistency terms are each around one point at most. On a two-digit feed (point 0.01) the crossing is about a cent, which is still dominant. In effect the score is the sign of fast minus slow.

B. **The stop is far wider than the target.** The gold preset sets the stop at 8 ATR and the target at 0.7 ATR (lines 1119 to 1120 and 1213 to 1216). A trade breaks even at about 92 wins in 100, before costs. The trailing stop starts at 1 ATR of profit (line 1002), beyond the 0.7 ATR target. For most trades it never starts.

C. **Trades stack.** OnTick opens a trade on every bar with a signal, spaced by the minimum bars. It never checks the trades already open (lines 1169 to 1298). Buys and sells can be open together. In the port's closed trades, up to 26 were open at once on M15 and 28 on M5.

D. **The "volatility" filter is not a volatility measure.** The "chaos" value is |mean / standard deviation| of the last 20 log returns, a measure of trend consistency (lines 526 to 539). This port calls it consistency.

E. **Switching the state off does not make tests repeatable.** The author says switching it off gives repeatable backtests. It does not. The state is still drawn on every bar (line 620), and the trailing stop still uses it (lines 988, 1009 to 1010 and 1049). The random seed comes from the clock (line 1085).

F. **The learning step counts entries as failures.** OnTrade runs on every deal (lines 1317 to 1348). An entry deal has zero profit, so the learning records it as a failed trade (line 652). The risk counter treats it as a win (lines 1341 to 1344). The weights therefore do not measure trade results.

G. **Saved weights carry over between runs.** OnDeinit saves the weights to a file, and OnInit loads them (lines 568 to 576 and 1453 to 1459). One test can change the next.

H. **Minimum bars.** The gold preset keeps one bar between entries (line 139). A comment on the page suggests three. The port keeps one.

## Order values the chart shows

Each filled order is listed in `orders`. The chart reads these values from the strategy's output, through `/api/test` (the history tab) and `/api/operations` (the operations panel on the main page):

| Value | Shown as | Meaning |
|---|---|---|
| `signal_ms` | the ring's candle | the candle whose close gave the signal |
| `placed_ms` | "Placed (UTC)" in the trade table; "Order placed" in the operations panel | the close of the signal candle, the moment the order is placed |
| `placed_price` | the ring's height | the close price of the signal candle |
| `working_ms` | "Working (UTC)" in the trade table; "Order working" in the operations panel | the open of the next candle, the moment the order starts working |
| `entry`, `stop`, `target` | the trade table and the trade lines | the fill price (a buy pays the ask, a sell takes the bid) and the first levels |
| `pending` | "Order placed" and "Order working" while a signal waits | the same values for a signal at the last bar; `working_ms` stays empty until the next candle opens |
| `open.placed_ms`, `open.placed_price` | the operations panel | the placement of the open trade |
| `marks`, style `op-placed` | a marker on the main chart | one marker per placed order |

With market orders that fill at the next open, an order is placed at the close of its signal candle and starts working at the open of the next candle. Both happen at the same clock time. The history tab therefore draws the ring on one candle and the working arrow on the next. A stop or limit order that waits for a price would give the two times a real gap; the port does not have that rule yet.

The history tab shows UTC. The operations panel shows the viewer's local time, as the page did before.

## Entities drawn at a time (the chart's limit)

The chart draws at most 500 of each kind at a time, so each wheel or drag step stays quick. The limit is `ENTITY_LIMIT` in `live-lab/app.py`. The server sends it to both pages as `entity_limit`, and the pages read it from there. Change the number in one place.

- **What is limited, each kind on its own to 500:** orders (arrows, rings and their dotted lines), trades (target line, stop path and exit box), the trade table rows, and on the main page the operations trades and markers.
- **What is not limited:** the candles (the bars). The averages (the strategy's own lines) are drawn at one point per pixel at most, so they stay as they are. Say if you want them capped too.
- **Which ones are drawn:** the middle of the view, by time, is the centre. The chart takes the entities nearest the centre, 250 on each side. If that would run past the first or last entity in view, it starts or ends at that entity and takes the whole 500 from there. A trade counts from the moment the view shows it, so a trade entered before the left edge keeps its box and lines while it is open or closes inside the view. An order counts from one bar before the view, so its connector into the view is kept.
- **What is not drawn:** a trade beyond the 500 has no box, no lines and no arrow. A one-month view of the 5-minute run has about 760 trades, so about 260 of them are not drawn.
- **Side panels** (results, metrics, equity and months) are rebuilt 150 ms after the chart stops moving. A wheel or drag step only redraws the chart. The mouse-up also rebuilds them.

Measured in the built-in browser, 3-year view, Days candles for the hourly run and 5-minute candles for the 5-minute run:

| Run | Wheel step before | Wheel step after | Drag step before | Drag step after |
|---|---|---|---|---|
| Hourly | about 440 ms | 3 to 10 ms | about 39 ms | 4 to 9 ms |
| 5-minute | about 3,400 ms | 12 to 33 ms | about 400 ms | 13 to 20 ms |

The data sent by the server is still large: about 4.4 MB for the hourly run and about 49 MB for the 5-minute run. That is a loading cost, paid when a run is chosen. It is not changed here.

## The history chart on the GPU (WebGPU compute)

The Days and hours chart is painted by WebGPU compute shaders. The shader code is `GPU_CODE`, and the frame code is `gpuDraw`, both in `live-lab/index.html`. The 2D canvas painting it replaced has been removed. The CPU keeps the information and decides what is in view. The GPU paints.

- **CPU (JavaScript).** The bars, the strategy's lines, the trades, the stop paths and the orders are lists. They are built once per run and are the only copy of the data. The CPU also works out the view, the price scale (a range tree over the bars, plus the targets and first stops of the visible trades), the windows of 500, the stacking slots, the label text, and the page text (counts, readout and panels). Stacking slots are fixed for each run, so a trade's position no longer changes with the view. Before this change they depended on what was on screen.
- **GPU (WebGPU).** A copy of the lists is uploaded once per run. Each frame runs these passes: columns (the bars in each pixel column), base (background and grid), lines (the averages, one segment per point), candles, trades and orders (see Shared pixels), resolve, labels (text from a glyph atlas), and then one render pass that copies the image to the canvas. Nothing is read back from the GPU to draw.
- **Shared pixels.** Trade and order ink does not go straight to the image. It goes into a buffer with one 32-bit key per pixel, and the highest key wins: boxes over arrows, arrows over lines, orders over all of them, and a later trade over an earlier one. `resolve` then writes the winning colour. Without this, the GPU runs the threads in no fixed order, so two items on the same pixel could swap from one frame to the next.
- **Precision.** Times are whole seconds and prices are whole points (0.001). Positions come from differences of whole numbers, so they stay exact at every zoom.
- **Known differences from the 2D canvas.** The GPU draws hard pixels, with no anti-aliasing, so edges differ by part of a pixel. The averages are one pixel wide. The trade lines (target and stop) are solid, in the colour of the trade's box: blue for a profit, yellow for a loss. A trade still open takes the result at the last bar. The connector from an order's ring is still dotted. The labels use a glyph atlas of the same font, so their letters are a bitmap copy.
- **If WebGPU is missing,** the chart shows a message in the status line and draws nothing. The old chart is not kept as a fallback.

**Validation (30 Nov 2026, before the trade lines were made solid, the shared-pixel rule and the left-edge window fix).** The old 2D chart and the GPU chart were drawn at the same view, and their plot areas were compared pixel by pixel in device pixels. A pixel has ink when its alpha is at least 50%. A pixel matches exactly when it is empty on both sides, or inked on both sides with a colour distance of at most 150 (the sum of the RGB differences). A pixel inked on one side only counts as a tolerant match when the other side has similar ink within one pixel. The counts were checked against the page text, which gave 500 trades and 500 orders on the 5-minute 3-year view. Text is not part of the comparison. The labels were checked by eye.

| View | Exact match | Within 1 px | Old draw call (ms) | GPU: encode + GPU work (ms) |
|---|---|---|---|---|
| Hours, 3 years | 98.25 % | 98.99 % | not timed (first run, includes set-up) | not timed |
| Hours, 1 month | 98.44 % | 99.53 % | 0.8 | 0.4 + 2.8 |
| Hours, all history | 98.54 % | 99.11 % | 4.1 | 0.5 + 2.8 |
| Days, 3 years | 98.31 % | 99.06 % | 3.6 | 0.6 + 3.1 |
| 5 minutes, 1 month | 97.60 % | 98.73 % | 3.0 | 0.5 + 3.2 |
| 5 minutes, 3 years | 98.49 % | 98.84 % | 11.1 (16.7 with the canvas flush) | 1.3 + 5.7 (whole frame 4.0 in a second run) |
| 5 minutes, all history | 98.66 % | 98.99 % | 15.3 | 1.5 + 3.7 |

The old draw call times are the drawing call alone. On the 5-minute views the canvas flush adds about 5 ms more, which is included in the 16.7 ms whole-frame figure. The old chart is no longer in the page, so later changes can only be checked against these numbers and by eye.

## Validation

Run with `python -B validate_model.py quantum-xauusd` on 29 Nov 2026. The reports are `validation-results-HISTDATA-H1.txt`, `-M15.txt` and `-M5.txt` in this folder. The rows are the five of the specification, section 7.1.

**H1 (hourly bars): overall PASS**

| Row | Trades | Win % | PF | Net $ | Net R | Avg R |
|---|---|---|---|---|---|---|
| All, closed only | 3962 | 94.0 | 1.19 | +4279.25 | +91.3 | +0.023 |
| All, open at last price | 3968 | 93.9 | 1.18 | +4176.13 | +90.4 | +0.023 |
| In-sample | 1444 | 94.9 | 1.69 | +1917.53 | +49.2 | +0.034 |
| Out-of-sample, closed | 2518 | 93.4 | 1.12 | +2361.72 | +42.1 | +0.017 |
| Out-of-sample, with open | 2524 | 93.3 | 1.11 | +2258.60 | +41.2 | +0.016 |

Nearby out-of-sample PF, columns stop 6, 8, 10 and rows target 0.5, 0.7, 0.9: 1.02, 1.03, 1.17 / 1.10, 1.11, 1.24 / 1.09, 1.10, 1.18. Nine of nine above 1.0. Largest drop: -25.3 R.

**M15 (15-minute bars): overall PASS**

| Row | Trades | Win % | PF | Net $ | Net R | Avg R |
|---|---|---|---|---|---|---|
| All, closed only | 13981 | 91.1 | 1.02 | +744.42 | -74.3 | -0.005 |
| All, open at last price | 13989 | 91.0 | 1.02 | +671.30 | -75.1 | -0.005 |
| In-sample | 5437 | 90.5 | 0.86 | -1439.59 | -63.6 | -0.012 |
| Out-of-sample, closed | 8544 | 91.4 | 1.06 | +2184.01 | -10.7 | -0.001 |
| Out-of-sample, with open | 8552 | 91.3 | 1.06 | +2110.90 | -11.5 | -0.001 |

Nearby out-of-sample PF: 1.09, 1.01, 1.01 / 1.13, 1.06, 1.07 / 1.12, 1.03, 1.05. Nine of nine above 1.0. Largest drop: -173.2 R.

**M5 (5-minute bars): overall PASS**

| Row | Trades | Win % | PF | Net $ | Net R | Avg R |
|---|---|---|---|---|---|---|
| All, closed only | 40462 | 90.3 | 0.98 | -1693.73 | -444.5 | -0.011 |
| All, open at last price | 40464 | 90.3 | 0.98 | -1745.73 | -445.2 | -0.011 |
| In-sample | 15887 | 89.8 | 0.85 | -2381.84 | -216.4 | -0.014 |
| Out-of-sample, closed | 24575 | 90.7 | 1.01 | +688.12 | -228.0 | -0.009 |
| Out-of-sample, with open | 24577 | 90.7 | 1.01 | +636.12 | -228.8 | -0.009 |

Nearby out-of-sample PF: 0.98, 0.98, 1.04 / 1.01, 1.01, 1.07 / 1.02, 1.03, 1.09. Seven of nine above 1.0. Largest drop: -542.0 R.

**Reading the results.** The pass rules use profit factor in dollars. On M15 and M5, out-of-sample net R is negative, even though the dollar profit factor is above 1.0. The M5 profit factor is 1.01, which is weak evidence (specification, section 11). The largest drops are large on every run. At 1% risk per trade, the M5 drop is 542% of the balance. The expert's own halts (10% daily, 50% total) would have stopped trading many times. The port does not model those halts.

**Chart check:** run on 29 Nov 2026 with the live chart server. All 15 rows (H1, M15 and M5, five rows each) read "same" against the reports. After the trigger refactor, the three reports were byte-identical to the earlier ones (SHA-256), and the chart check again read "same" on all 15 rows.
