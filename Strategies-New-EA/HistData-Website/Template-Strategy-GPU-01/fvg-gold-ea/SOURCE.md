# FvgGold v2.01: source and port

This folder holds `strategy.py`, a port of the MQL5 expert named below. The file was read in full and not compiled or run. Nothing was downloaded to disk.

## Source

| Item | Value |
|---|---|
| Expert | FvgGold v2.01, `FvgGold.mq5`, 952 lines (33.1 KB) |
| Repository | https://github.com/foeed/FvgGold-EA (author foeed) |
| Read | Raw file, 1 Dec 2026, through the built-in browser |
| Licence | MIT (`LICENSE` in the repository) |
| Author's results (self-reported) | XAUUSD.m, M15, 0.01 lot: +5.2% over 3 months (35 trades), +48.7% over 6 months (64 trades). The optimiser criterion is the win rate. |

## The rules in words

- **Gap.** Three bars with a gap between the first and the third. At least 25 points (0.025 dollars) wide. Listed when it is 2 to 20 bars old and scores at least 50.
- **Score (0 to 100).** Gap size against the ATR (30), the body of the middle bar against its range (30), agreement with the H1 trend (20), freshness (10), discount for buys or premium for sells against the H1 EMA 50 (10). An order block of the same direction that overlaps the gap, or lies within 200 points, adds 20.
- **Trend.** H1 EMA 50 above EMA 200 allows buys only. Below allows sells only.
- **Order.** A buy limit at the gap's bottom plus half the buffer (1.50 dollars). The stop is 3.00 below the bottom. A sell mirrors it from the top. The target is 1.5 times the stop distance.
- **Time.** Orders go in only from 07:00 to 10:00 and from 12:00 to 21:00 UTC.
- **One at a time.** A waiting order or an open trade blocks a new order.
- **Break-even.** After half an ATR of profit, the stop moves to the entry plus 2 points (buy) or minus 2 points (sell).
- **Daily loss.** No new orders once the UTC day's closed trades have lost 5 dollars.

## Port decisions

1. **Bars.** The bars given to `run()` play the part of the expert's execution timeframe (FVGTimeframe). The H1 trend is built from the same bars, one close per clock hour. Only finished hours are used. The expert reads the forming hour, so its trend lags by at most one hour here.
2. **Units.** A point is 0.001 dollars. The expert's `MinGapSize` 25 is 0.025 dollars, `OB_MinSize` 10 is 0.01, and `OB_MaxDistance` 200 is 0.20. `FVGBuffer` 3.0 is dollars, as the expert's comment says.
3. **Clock.** The expert's GMT is UTC here. The killzone uses the hour of each bar's open.
4. **Lot.** 0.01 lot is one ounce, so a trade's value is one dollar per dollar of price move (the template's convention).
5. **Limit fills.** A buy limit at E fills when the bar's bid low plus the spread is at or below E, at E or at the open's ask if the bar opens below E. A sell limit fills when the bar's bid high is at or above E, at E or at the open's bid if the bar opens above E. An order placed at a bar's open can fill in that bar.
6. **Same bar as the fill.** The target is not taken in the bar that fills the order, because the order of moves inside that bar is unknown. A stop touched in that bar is taken. This is the pessimistic choice.
7. **Break-even and ATR.** The ATR is Wilder's ATR(14) of the run's bars, read at the bar's open. The break-even stop starts on the bar after the one that triggers it. MetaTrader's exact ATR was not compared.
8. **Gap life.** As in the expert. A gap is removed once its middle is crossed by the bid (buys) or the ask (sells), checked at the open and on the bar's extremes, and after 20 bars. The expert lists it again when the price returns, with its order flag cleared. The port does the same.
9. **Order blocks.** As in the expert. The README says the order block is required ("Require Order Block confluence"), but the code only adds the 20 points. The port follows the code.
10. **Waiting orders.** Never cancelled, as in the expert (`CloseAtEOD` is off by default).
11. **Not ported.** The end-of-day close (off by default), the prefer-overlap option (off), the optimiser criterion, the dashboard and the chart objects. The broker's stop-level check is taken as zero.
12. **Warm-up.** The first 200 H1 bars (about nine days) are used only to warm up the averages.

## Results (spread 200 points, out-of-sample rows with open trades at the last price)

| Run | Out-of-sample trades | PF | Net R | Largest drop (whole period) | Nearby PF above 1 | Overall |
|---|---|---|---|---|---|---|
| H1 | 0 | no trades | 0.0 | -18.2 R | 0 of 9 (no trades) | FAIL |
| M15 | 0 | no trades | 0.0 | -16.1 R | 0 of 9 (no trades) | FAIL |
| M5 | 0 | no trades | 0.0 | -20.4 R | 0 of 9 (no trades) | FAIL |

In-sample (all of the same trades, before 1 Jan 2024): H1 73 trades, PF 0.60, Net R -15.0. M15 94 trades, PF 0.80, Net R -6.1. M5 219 trades, PF 0.71, Net R -16.6.

## Finding: the expert stops trading after October 2023

In all three runs, the last order placed was a buy limit in mid-October 2023 (H1 at 1872.65, M15 at 1879.40, M5 at 1877.86). Gold never traded back down to it, so the order was still waiting at the end of the data (13 Nov 2026). Since one waiting order counts against the limit of one trade, no new order was placed after that. The expert does the same, because waiting orders are never cancelled. No out-of-sample trade was made, so the rules are not tested on this data.

A second effect is also in the code. A gap that the price has crossed is listed again when the price returns, with its order flag cleared. On M15 the same gap got two orders at 1882.66 on 13 March 2023 (09:15 and 13:00), which the expert's logic allows.

## Variant: `fvg-gold-ea-cancel`

This folder is our change, not the author's. It cancels a waiting order once its gap is more than 20 bars old, which is the gap's own lifetime in the expert. Results are in that folder's `SOURCE.md`. In short: out-of-sample PF 0.86 (H1), 0.83 (M15) and 0.89 (M5), so the rules lose money once they keep trading.

## Limits

- Spread fixed at 200 points. The expert's commission and slippage are not modelled.
- Bars do not show the order of moves inside a bar. Decision 6 above is one of the choices that this affects.
- One period and one split (spec section 6). The out-of-sample part is the only part that the pass rules use.
- The author's figures were not reproduced. They are self-reported, on a broker's own data.
- Not a recommendation to trade.
