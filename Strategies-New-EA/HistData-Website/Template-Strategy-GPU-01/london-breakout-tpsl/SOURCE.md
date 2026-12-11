# London breakout (classic, TPSL): source and port

This folder holds `strategy.py`, a port of the rules that TPSL publishes for gold. The rules were read on 1 Dec 2026. Nothing was downloaded to disk, compiled or run from the source, because the repository only publishes the rules and a Python simulator for trade lists.

## Source

| Item | Value |
|---|---|
| Rules | https://github.com/TradingTPSL/Trading-Strategies-TPSL.si, `strategies/london-breakout-classic.md` and `.json` |
| Licence | MIT (repository `LICENSE`; the file returned HTTP 503 on an earlier read, and the README and sidebar say MIT) |
| Author's idea | From a public MQL5 blog post, which the author names |
| Author's results (self-reported) | 1 Oct 2025 to 27 Oct 2026, 239 trades, profit factor 1.35, +$1,004 per ounce, worst drop -$638. Costs assumed: commission $0.07 per trade, slippage $0.05 on entry and $0.10 on stops, spread from each candle, three times higher near news. |

## The rules as published

- **Days.** Monday to Friday, on the Athens clock (Europe/Athens).
- **Range.** High and low from 03:00 to 08:00. Skip the day if the range is under 0.3% or over 1.6% of the price.
- **Orders.** At 08:00, a buy stop 0.20 above the range high and a sell stop 0.20 below the range low. The first fill cancels the other.
- **Stop.** The other side of the range, at most 0.6% of the price.
- **Target.** 2.5 times the stop distance.
- **Break-even.** The stop moves to the entry once the trade is 1.5 times the stop distance in profit.
- **Time exit.** Close at 21:00 Athens, and cancel orders that have not filled.
- **Limit.** One trade a day.

## Port decisions

1. **Clock.** Athens is 2 hours ahead of UTC, and 3 hours from the last Sunday of March to the last Sunday of October (EU rule, switch at 01:00 UTC). The day of each bar is its Athens date, and the weekday is taken from it.
2. **Range.** All bars from 03:00 to 07:59 Athens, using bid highs and lows. The H1 run uses its five hourly bars. The M15 and M5 runs use the bars inside the same hours.
3. **Skip rule.** The width is compared with the bid open of the first bar at or after 08:00.
4. **Fills.** A buy stop triggers when the bar's bid high plus the spread reaches its level, and fills at the level, or at the open's ask if the bar opens above it. A sell stop triggers when the bar's bid low reaches its level, and fills at the level, or at the open's bid if the bar opens below it. This is the fill rule the source lacks (decision 4 of the screen).
5. **Both sides in one bar.** The side whose level is nearer the bar's open fills first. The bar counts as ambiguous.
6. **Stop cap.** "At most 0.6% of price" is read as a cap. When the other side of the range is further away, the stop sits 0.6% from the entry instead, so the trade is smaller in R. The source does not say what happens when the range is wider. A skip was the other choice, and it was not taken.
7. **Target and R.** R is the distance from the entry to the initial stop. The target is at 2.5 R.
8. **Break-even.** When the bar's bid high (buys) or ask low (sells) reaches 1.5 R, the stop moves to the entry from the next bar.
9. **Inside the fill bar.** A stop touched in the bar that fills the order is taken. This is the pessimistic choice, because the order of moves inside the bar is unknown. A target touched without a stop is taken, because the price must pass the fill level before it can reach the target.
10. **Time exit.** At 21:00 Athens, at the open of that bar: the bid for buys, the ask for sells.
11. **Costs.** The spread is the standard 200 points on every bar. The author's commission, slippage and news multiplier are not modelled (spec section 3). A 400-point spread is in the results as a sensitivity.
12. **Not ported.** The news multiplier, the author's own range-width and cost settings beyond the spread, and the prop challenge tools.

## Results (spread 200 points)

Out-of-sample rows with the open trade at the last price. Out-of-sample is from 1 Jan 2024.

| Run | Trades | Win % | PF | Net $ | Net R | Avg R | Largest drop (whole period) | Nearby above 1 | Overall |
|---|---|---|---|---|---|---|---|---|---|
| H1 | 610 | 43.9 | 1.24 | +1292.78 | +69.7 | +0.114 | -23.7 R | 9 of 9 | PASS |
| M15 | 610 | 44.4 | 1.27 | +1424.61 | +75.6 | +0.124 | -23.8 R | 9 of 9 | PASS |
| M5 | 610 | 44.6 | 1.29 | +1495.66 | +78.3 | +0.128 | -23.7 R | 9 of 9 | PASS |

In-sample (before 1 Jan 2024): 357 trades on every run, PF 1.05 (H1), 1.04 (M15) and 1.04 (M5). Net R +8.8, +6.5 and +6.5.

Sensitivity at a 400-point spread (out-of-sample): PF 1.19 (H1), 1.21 (M15) and 1.23 (M5). Net R +57.8, +63.8 and +66.5.

Nearby settings: target 1.9, 2.5 and 3.1 times R, against a stop cap of 0.45%, 0.6% and 0.75%. All nine are above 1.0 out-of-sample on each run.

### By calendar year (H1 run, entry year, default settings)

| Year | Trades | Buys PF | Sells PF | All PF | All net R |
|---|---|---|---|---|---|
| 2021 (from 15 Nov) | 16 | 0.24 | 2.14 | 0.68 | -2.3 |
| 2022 | 196 | 0.90 | 1.33 | 1.13 | +13.9 |
| 2023 | 145 | 0.94 | 1.03 | 0.98 | -2.7 |
| 2024 | 194 | 1.33 | 1.24 | 1.30 | +25.4 |
| 2025 | 228 | 1.45 | 1.02 | 1.24 | +23.7 |
| 2026 (to 13 Nov) | 188 | 0.91 | 1.55 | 1.22 | +20.7 |

The in-sample years (2021 to 2023) are close to break-even, at +8.8 R in total, and only 2022 is clearly positive. The gain comes from 2024 onward, when gold rose strongly. In 2024 both sides were profitable. In 2025 the buys carried the year and the sells were flat. In 2026 the buys lost and the sells carried the year.

## Limits

- One symbol, one split, bid data, and a fixed spread (spec sections 2 and 11). The pass rules use one split only. A hold-out and a walk-forward test are not part of this standard yet (candidates report gap G4).
- The out-of-sample period is trend-heavy for gold. The in-sample period is close to break-even, so the result depends on the period.
- The result uses bar data. The order of moves inside a bar is not known. The fill rules above are the choices made. The 1-minute zips in `..\..\data\HistData-XAUUSD-M1\` could settle them (candidates report gap G8).
- Not a recommendation to trade.
