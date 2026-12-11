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
| `entry`, `stop`, `target` | the trade table and the dashed lines | the fill price (a buy pays the ask, a sell takes the bid) and the first levels |
| `pending` | "Order placed" and "Order working" while a signal waits | the same values for a signal at the last bar; `working_ms` stays empty until the next candle opens |
| `open.placed_ms`, `open.placed_price` | the operations panel | the placement of the open trade |
| `marks`, style `op-placed` | a marker on the main chart | one marker per placed order |

With market orders that fill at the next open, an order is placed at the close of its signal candle and starts working at the open of the next candle. Both happen at the same clock time. The history tab therefore draws the ring on one candle and the working arrow on the next. A stop or limit order that waits for a price would give the two times a real gap; the port does not have that rule yet.

The history tab shows UTC. The operations panel shows the viewer's local time, as the page did before.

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

## The live tick engine (30 Nov 2026)

The live chart is the only chart in this folder: the Live ticks tab. It runs the algorithm on the ticks as they come in.
`strategy.py` holds the algorithm for that as `LiveEngine`. `run()` is unchanged, so the validation reports still come
from `run()`. A strategy without a `LiveEngine` keeps the batch run every 60 seconds.

- **Feed.** The chart follows the feed brief (`MT5-LiveTimeChart\MT5_FEED_BRIEF.md`). The week is the closed one-minute bars
  of the feed project's week file, `MT5-LiveTimeChart\python\data\XAUUSDm_M1_history.csv` (the brief's source A, read with
  `feed_spec.load_history()`; 30 days once the week writer makes 30). Each bar becomes four bid ticks: its open, its two
  extremes and its close. The bar does not say which extreme came first, so a bullish bar falls to its low before it rises to
  its high, and a bearish bar rises to its high first. Each ask is the bid plus the bar's own spread. After the week, the live
  closed bars and the ticks come from the MT5 feed in shared memory, read by the feed project's reader and joined as
  `joined_bars()` does, so no bar appears twice. The strategy's bars and its warm-up still come from the HistData bars in
  `live-lab/histdata_mt5.py`.
- **Warm-up.** Before the week's first bar, the engine runs over the HistData ticks from 15 Nov 2021, so its open trades and
  indicators are the ones the rules would have at that time (about 4 seconds).
- **Rules.** Each hour closes a bar and scores it with the triggers of `run()`. A signal enters at the first tick of the next
  hour: a buy at the ask, a sell at the bid. Stops and targets are checked on every tick: a buy closes at the bid and a sell
  at the ask. A stop or target fills at its level. Only the first tick of an hour fills at the tick's own price, when
  the market opens past the level (a gap), as `run()` does. Inside the hour the replay has four ticks per bar, so the tick
  that crosses a level is a bar extreme. Filling there overstated the wins (profit factor 1.43 instead of 1.19). The trailing stop follows the current price, at most once every 30 seconds, once the trade is
  `trail_activation` ATR in profit, and keeps at least 0.3 ATR from the price (XP_ApplyTrailing). Entries are spaced in
  time, as the expert spaces them. The broker's stop level is not modelled.
- **Indicators.** RSI, ADX, ATR, the two averages and the consistency are streamed one closed bar at a time, with the
  arithmetic of the batch functions. On the 28,838 saved hourly bars they equal the batch values exactly (0 mismatches).
- **Check against run().** The replayed ticks rebuild the saved hourly bars exactly (0 mismatches in 506 hours). Over the
  whole saved history the tick engine takes the same 3,962 trades as `run()`, with the same entries, sides and open trades.
  3,959 of them have the same exit reason. The three that differ are bars where the replay's order of the two extremes
  gives a different result from `run()`, which takes the stop first when both are touched. Exit times differ in most trades
  because the engine records the tick time and `run()` records the bar's open time. Win rate (94.0%) and profit factor
  (1.19) are the same as the H1 report. Net is +4,315.75 against the report's +4,279.25; the difference is those three
  trades. `run()` on the same bars gives the report's figures exactly.
- **Trailing stops are rare.** The target (0.7 ATR) is closer than the trailing activation (1 ATR), so a trade usually
  reaches its target first. Three of the 3,962 trades ended on a trailing stop.
- **Not yet validated.** The reports come from `run()`, which checks stops and targets on bars. The tick engine has been checked
  on the replayed HistData ticks only. It has not yet been checked on the live MT5 ticks, which carry real bid and ask prices.
