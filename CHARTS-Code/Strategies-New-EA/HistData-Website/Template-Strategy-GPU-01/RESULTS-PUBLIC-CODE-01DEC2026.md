# Results: public-code candidates on the standard, 1 Dec 2026

Each row is the out-of-sample period (trades entered from 1 Jan 2024), with open trades valued at the last price, on the HistData bars, spread 200 points, default values. Rules and port decisions are in each folder's `SOURCE.md`. The validation is `validate_model.py`, as in [SPECIFICATION.md](SPECIFICATION.md) section 7.

| Algorithm | Run | Trades | PF | Net R | Avg R | Largest drop (whole period) | Nearby above 1 | Overall |
|---|---|---|---|---|---|---|---|---|
| London breakout, TPSL ([folder](london-breakout-tpsl/SOURCE.md)) | H1 | 610 | 1.24 | +69.7 | +0.114 | -23.7 R | 9 of 9 | PASS |
| London breakout, TPSL | M15 | 610 | 1.27 | +75.6 | +0.124 | -23.8 R | 9 of 9 | PASS |
| London breakout, TPSL | M5 | 610 | 1.29 | +78.3 | +0.128 | -23.7 R | 9 of 9 | PASS |
| Quantum XAUUSD (existing, [folder](quantum-xauusd/SOURCE.md)) | H1 | 2524 | 1.11 | +41.2 | +0.016 | -25.3 R | 9 of 9 | PASS |
| Quantum XAUUSD | M15 | 8552 | 1.06 | -11.5 | -0.001 | -173.2 R | 9 of 9 | PASS |
| Quantum XAUUSD | M5 | 24577 | 1.01 | -228.8 | -0.009 | -542.0 R | 7 of 9 | PASS |
| Example moving-average (existing) | H1 | 373 | 1.05 | +15.0 | +0.040 | -43.0 R | 6 of 9 | PASS |
| Example moving-average | M15 | 1405 | 0.90 | -109.3 | -0.078 | -160.7 R | 0 of 9 | FAIL |
| Example moving-average | M5 | 3604 | 0.95 | -137.3 | -0.038 | -255.6 R | 0 of 9 | FAIL |
| FvgGold v2.01, as published ([folder](fvg-gold-ea/SOURCE.md)) | H1, M15, M5 | 0 | no trades | 0.0 | - | -18.2 / -16.1 / -20.4 R | 0 of 9 | FAIL |
| FvgGold, stale orders cancelled (our variant, [folder](fvg-gold-ea-cancel/SOURCE.md)) | H1 | 590 | 0.86 | -51.7 | -0.088 | -75.3 R | 0 of 9 | FAIL |
| FvgGold, stale orders cancelled | M15 | 1659 | 0.83 | -138.2 | -0.083 | -171.0 R | 0 of 9 | FAIL |
| FvgGold, stale orders cancelled | M5 | 3485 | 0.89 | -138.3 | -0.040 | -248.0 R | 0 of 9 | FAIL |

The existing Quantum and Example rows are from [ALGORITHM-CANDIDATES.md](ALGORITHM-CANDIDATES.md), before the fix below. Their values are unchanged by it.

## Reading the table

- **London breakout is the only candidate with a positive net R on all three runs, and it passes them all.** Its edge is thin: average R about +0.11 to +0.13, against an in-sample PF of 1.04 to 1.05 (357 trades on each run, net +6.5 to +8.8 R). The gain is in 2024 to 2026, a strongly rising gold market, and the period is one split. It still reaches PF 1.19 to 1.23 with the spread at 400 points.
- **Quantum XAUUSD passes the pass rules on all three runs, but its net R is negative on M15 and M5.** Its PF passes by very little. Its largest drops are large.
- **Example moving-average is the template's example, not a recommendation.** It passes only on H1, with a small net R.
- **FvgGold, as published, makes no trade after October 2023 on any run.** A buy limit placed on 13 Oct 2023 was never reached again, and the expert never cancels a waiting order, so no new order can be placed. Its in-sample PF is 0.60 to 0.80.
- **FvgGold with stale orders cancelled (our variant) loses money on all three runs,** with out-of-sample PF 0.83 to 0.89, and it stays below 1.0 with the spread at 400 points.

Net R adds up trades, so it favours the most trades. Avg R compares the quality of each trade. On that measure London is the best of the candidates here.

## Validator fix made while running this

`validate_model.py` showed a run with no out-of-sample trades as "no losses" PF and passed P1 and the nearby check on it, and its verdict said "Profitable out-of-sample". That was wrong. The fix shows "no trades", a run with no trades fails P1 and P3, and the verdict says "No trades out-of-sample". The reports of `example-moving-average` and `quantum-xauusd` were re-run in scratch copies and are byte-identical to the stored files, so nothing else changed.

## Not done yet

- ORB Gold (CodeBase 79822) needs the `.mq5` downloaded, which needs your permission.
- Reference-only items (CodeBase 79531 and 79733) are not ported. Decision 2 in [PUBLIC-CODE-SCREEN.md](PUBLIC-CODE-SCREEN.md) is still open.
- The chart check (spec section 10, step 4) needs `OWN_CHART` on each model. None of the new models has it yet.
- The spec's decisions 1 to 13 are still open. The rules above use the spec as it stands and the 400-point sensitivity from decision 6.
- Costs beyond the spread (the TPSL assumptions of commission and slippage) are not modelled.

Not a recommendation to trade.
