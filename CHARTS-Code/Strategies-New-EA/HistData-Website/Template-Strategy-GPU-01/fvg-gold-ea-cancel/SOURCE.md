# FvgGold v2.01 with stale orders cancelled: variant

This is our variant of `fvg-gold-ea`, not the author's expert. Read `..\fvg-gold-ea\SOURCE.md` first: the rules, the port decisions and the source are the same, except for one change.

## The change

The only difference from the published expert is `cancel_stale` (True here). A waiting order is cancelled once its gap is more than `max_age` (20) bars old, which is the gap's own lifetime in the expert. The expert never cancels a waiting order. Set `cancel_stale` to False to get the published expert back.

## Why this variant exists

On all three runs the published expert stops trading after October 2023, because one waiting order blocks every new order (see `..\fvg-gold-ea\SOURCE.md`). This variant tests what the same rules do when they keep trading.

## Results (spread 200 points, out-of-sample rows with open trades at the last price)

| Run | Out-of-sample trades | Win % | PF | Net $ | Net R | Avg R | Largest drop (whole period) | Overall |
|---|---|---|---|---|---|---|---|---|
| H1 | 590 | 35.3 | 0.86 | -233.06 | -51.7 | -0.088 | -75.3 R | FAIL |
| M15 | 1659 | 47.1 | 0.83 | -621.22 | -138.2 | -0.083 | -171.0 R | FAIL |
| M5 | 3485 | 58.2 | 0.89 | -622.55 | -138.3 | -0.040 | -248.0 R | FAIL |

Spread at 400 points (the sensitivity row in decision 6): out-of-sample PF 0.80 (H1), 0.74 (M15) and 0.77 (M5). Net R -76.0, -214.7 and -286.6.

No nearby setting is profitable out-of-sample on any run (0 of 9).

## Limits

The same as `..\fvg-gold-ea\SOURCE.md`. The variant's rule is our choice of lifetime. It was not tuned, and other lifetimes were not tested.
