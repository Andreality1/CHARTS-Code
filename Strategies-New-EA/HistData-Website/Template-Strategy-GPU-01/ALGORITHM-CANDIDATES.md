# Candidate algorithms and validation check

Checked 30 Nov 2026. [SPECIFICATION.md](SPECIFICATION.md) was not changed. Its section 12 decisions still need your confirmation.

## 1. What was re-run

- `example-moving-average` and `quantum-xauusd` were re-run in a scratch copy of this folder, so the stored reports were not touched. All six reports are byte-identical to the stored files (SHA-256 match for H1, M15 and M5).
- `cache\index.json` matches spec section 2: M5 345,808, M15 115,278, H1 28,838, D1 1,540. The 16 zip files match too.

The arithmetic and the reports agree. The gaps are in the rules.

Out-of-sample rows, open trades at the last price:

| Strategy | Run | Trades | PF ($) | Net R | Nearby PF > 1 (of 9) | Largest drop | Overall |
|---|---|---|---|---|---|---|---|
| Example MA crossover | H1 | 373 | 1.05 | +15.0 | 6 | -43.0 R | PASS |
| Example MA crossover | M15 | 1405 | 0.90 | -109.3 | 0 | -160.7 R | FAIL |
| Example MA crossover | M5 | 3604 | 0.95 | -137.3 | 0 | -255.6 R | FAIL |
| Quantum XAUUSD | H1 | 2524 | 1.11 | +41.2 | 9 | -25.3 R | PASS |
| Quantum XAUUSD | M15 | 8552 | 1.06 | -11.5 | 9 | -173.2 R | PASS |
| Quantum XAUUSD | M5 | 24577 | 1.01 | -228.8 | 7 | -542.0 R | PASS |

## 2. Gaps in the validation

Code: [validate_model.py](validate_model.py). Pass rules are at lines 183 to 193, and the overall result at lines 198 to 203.

| No. | Gap | Evidence | Proposal |
|---|---|---|---|
| G1 | No drawdown rule. P1 to P3 are the only pass rules. "Largest drop" is reported, not tested. | Quantum M5 passes with a largest drop of -542 R. | Add a drawdown rule, with a limit you choose (for example 25 R). |
| G2 | P1 uses profit factor in dollars. R can say something else. | Quantum M15: PF 1.06, Net R -11.5. Quantum M5: PF 1.01, Net R -228.8. P1 is calculated in dollars at [validate_model.py:82](validate_model.py:82). | Add a rule that out-of-sample Net R is above 0, or define P1 in R. |
| G3 | No rule combines H1, M15 and M5 into one verdict. Each report says PASS or FAIL alone. | Example: H1 PASS, M15 FAIL, M5 FAIL. | Require all three runs to pass, or name one run as primary in the spec. |
| G4 | One split and no hold-out. The same 2024 to 2026 period judges every algorithm, and nothing counts how many were tested. | Quantum M5 in-sample PF 0.85, out-of-sample PF 1.01. The verdict depends on the split. | Lock a hold-out (for example the last six months), run it once at the end, and keep a count of algorithms tested. |
| G5 | Exit timing is not specified. Spec section 3 covers entries only. | RSI(2), Supertrend and session candidates need signal exits. | An exit on a signal fills at the next bar's open, with the same bid and ask rules as entries. |
| G6 | Simultaneous trades are not reported. | Quantum reached 26 open trades on M15 and 28 on M5 ([quantum-xauusd/SOURCE.md](quantum-xauusd/SOURCE.md)). | Report the most trades open at once in each report. |
| G7 | Costs are one number: spread fixed at 200 points, no slippage. Spikes near the daily break are not modelled (spec section 3). | Session breakouts enter at session opens, where the spread is likely wider. | Keep decision 6 (a 400-point row), and add a slippage row. |
| G8 | Ambiguous bars (stop and target both touched) are resolved one way only: stop first. | GOLD ORB, H1 run: 127 such bars. Out-of-sample PF is 0.84 pessimistic and 1.58 optimistic ([HistData-Program/gold_orb/validation-results-EXNESS-H1.txt](HistData-Program/gold_orb/validation-results-EXNESS-H1.txt)). Its verdict: "needs minute data to decide." | Use the one-minute zips in `..\data\HistData-XAUUSD-M1\` (next to this folder) to settle the order inside each ambiguous bar. This template does not read them yet. |
| G9 | The nearby grid is weak: plus or minus 25%, two parameters, and PF above 1 in six of nine cells. The cells overlap a lot. | Quantum M5 passes with 7 of 9. | Keep it for now. Add a wider grid later. |
| G10 | Units are easy to get wrong. A point is worth a different amount on each symbol: the author's 400 points are $4.00 on a 2-digit symbol and $0.40 on a 3-digit one. | GOLD ORB: out-of-sample PF 0.84 on the 2-digit basis, 0.13 on the 3-digit basis (its literal run). | Write the unit of every parameter in `PARAM_INFO` and in the spec: dollars, points, ATR multiples, bars or minutes. |
| G11 | Minor: `validate_model.py` skips the nearby grid silently when `NEARBY` does not have exactly two keys, and reports "the model defines no NEARBY". | [validate_model.py:168](validate_model.py:168), [validate_model.py:193](validate_model.py:193) | Raise an error instead. |
| G12 | Minor: the README title says "Template-Strategy-01". | [README.md](README.md) line 1 | Change the title to match the folder. |

## 3. Decisions to confirm

Section 12 of the spec, with a recommendation, then new decisions.

| No. | Decision | Recommendation |
|---|---|---|
| 1 | Who applies costs and fills | Agree. Move fills into one shared engine, so `run()` returns signals and levels only. The example and the quantum port each implement fills themselves today. |
| 2 | Split date | Keep 1 Jan 2024, and add the hold-out in G4. |
| 3 | Pass thresholds | Keep P1 to P3. Add the drawdown rule (G1) and the R rule (G2). The drawdown limit is your number. |
| 4 | Rows used by the pass rules | Keep "with open". It is the stricter choice. |
| 5 | Nearby values | Agree. The example and the quantum port already use plus or minus 25%, rounded to the step. |
| 6 | Spread | Keep 200 points. Add 400 as a sensitivity row, and add a slippage row (G7). |
| 7 | Same values for H1, M15 and M5 | Keep the same numbers, but say what they mean. A 20-bar average is 20 hours on H1 and 100 minutes on M5. |
| 8 | Drop display | Keep. It is an approximation when trades overlap (G6). |
| 9 (new) | Verdict across H1, M15 and M5 | All three runs must pass (G3). |
| 10 (new) | Hold-out and count of algorithms tested | Yes (G4). |
| 11 (new) | Exit fill rule | Next bar's open, with the entry bid and ask rules (G5). |
| 12 (new) | Ambiguous bars | Settle them with the one-minute bars, and report the bound when they are not available (G8). |
| 13 (new) | Units in `PARAM_INFO` and the spec | Required for every parameter (G10). |

## 4. Candidate algorithms

Claims about the web candidates come from search snippets. I did not open those pages. Verify each before porting.

### Already in the project

- **Quantum XAUUSD Silver Trader** (`quantum-xauusd`). Source: [MQL5 CodeBase item 73622](https://www.mql5.com/en/code/73622). The author's terms: "Open source. Use it as it is, adapt it, build your own version on top of it." It is ported and passes all three runs. The M15 and M5 out-of-sample Net R values are negative.
- **Example moving-average crossover** (`example-moving-average`). The template's example. It is not a recommendation.

### In-house, already ported once

- **GOLD ORB** (`HistData-Program\gold_orb`). The rules come from the author's description on GitHub, `yulz008/GOLD_ORB`. The name is taken from the port's docstring, and I did not check the repository. The port is a new Python implementation, not a copy of the MQL5 code.
  - Rules: the session range is the 01:00 server H1 bar, widened by later bars until 3 quiet bars in a row stay inside it. A close above the range high buys, and a close below the range low sells, at the next open. Stop $4, target $12, trailing from +$7 at $1 behind. One buy and one sell per session.
  - Its own validation (Exness MT5 H1, XAUUSDm) is a FAIL: out-of-sample PF 0.84, 614 trades, 0 of 9 nearby cells. The verdict says the result depends on the order of moves inside each hour.
  - I read its validation file. I did not re-run it.
  - Use: it is a good test of the new standard. The standard should not pass it, and the one-minute data can settle its ambiguous bars (G8).

### From the web: rules are published, verify before porting

1. **Donchian / Turtle breakout.** Enter on a break of the 20-day high or low (55-day for the slower system). Exit on a break of the 10-day channel. Stop at 2N, where N is the 20-day average true range.
   - Sources: [3Commas Turtle Strategy, TradingView open-source script](https://www.tradingview.com/script/9qFCuXqF-3Commas-Turtle-Strategy/). The primary reference is Curtis Faith, *Way of the Turtle* (2007), named in the results. I did not open it.
   - Fit: medium. The rules are written in days, and the validation runs H1, M15 and M5 only. A D1 run would need a decision (the D1 bars are in the cache). Risks: the sources disagree on the exit length (10 or 15 days), and the rules are secondhand.
2. **Supertrend (ATR 10, factor 3).** Stop and reverse when the ATR band flips.
   - Sources: [Quantified Strategies write-up](https://quantifiedstrategies.substack.com/p/the-supertrend-indicator-backtested), which tests the S&P 500 weekly, not gold. Also [SuperTrend STRATEGY, TradingView open-source script](https://www.tradingview.com/script/VLRj2sG9/).
   - Fit: high, once the exit rule (G5) is in the spec. Risk: it lags, and its published numbers are not on gold.
3. **Connors RSI(2) pullback.** Long when price is above a 200-bar average and RSI(2) is under a low threshold. Exit when price moves back across a 5-bar average. Short is the mirror.
   - Sources: [StockCharts RSI-2](https://chartschool.stockcharts.com/table-of-contents/trading-strategies-and-models/trading-strategies/rsi-2) uses 10 and 90. [MQL5 article 17636](https://www.mql5.com/en/articles/17636) is an intraday version, with a "Classic" variant at 5 and 95 on 30-minute bars. [Alpha Algo Trading write-up](https://algotr.substack.com/p/this-simple-mean-reversion-strategy).
   - Fit: good on H1, M15 and M5, with the thresholds in `NEARBY`. Risk: the thresholds differ by source. Pick one and record it in `SOURCE.md`.
4. **Asian-range or London breakout (gold).** Box the Asian high and low. Enter when a candle closes beyond the box by a fraction of ATR. Target 1.2 to 2 R. Take signals only in the first one or two hours after London opens.
   - Sources: [MQL5, London Breakout on Gold: 3.7 Years of Backtests](https://www.mql5.com/en/blogs/post/777540). Its figures were not in the excerpt. [TradingView, Session Breakout Context](https://www.tradingview.com/script/yl96pAod-Session-Breakout-Context/), an open-source script.
   - Fit: good on M5 and M15. Session times must be in UTC and follow daylight saving. Risks: several sources are promotional, the window end times differ, and the spread at session opens is wider than the fixed 200 points (G7).
5. **Gold machine-learning models.**
   - [andywarui/xaubot](https://github.com/andywarui/xaubot): LightGBM with Smart Money Concepts, MIT licence according to the snippet. Self-reported: 66.2% win rate and PF 1.96 over seven months.
   - [soloshun/Quantitative-XAUUSD-Strategy](https://github.com/soloshun/Quantitative-XAUUSD-Strategy): H1, xgboost and LSTM.
   - Fit: low for now. The template has one split and no walk-forward, so training leakage cannot be checked. A [walk-forward write-up](https://www.markaicode.com/gold-trading-walk-forward-optimization/) (snippet only) reports an 87% backtest win rate that fell to 43% after two months of live trading.
6. **Gold EA on GitHub (fair value gap and order block).** A lead from [github.com/topics/gold-ea](https://github.com/topics/gold-ea): a free MT5 EA with source. Self-reported: 45% win rate and +48.7% over six months. The specific repository was not identified.
   - Fit: medium to low. The rules need exact definitions before they can be coded.
7. **Gitee xauusd-backtest** ([gitee.com/wg722/xauusd-backtest](https://gitee.com/wg722/xauusd-backtest)). A standalone backtester, not a strategy, and the licence is not visible in the snippet. Use it only as a reference, after a licence check.

### Left out

- Two repositories came from mirror hosts, not github.com: `ziscross-gh/quant-trading` (gh.r-mj.com) and `kenchambers/ken_gold_candle` (github-users.yhajoa.workers.dev). Check the originals on github.com before any use.
- MQL5 Market products, such as Dual Strike Gold EA, are usually sold as compiled products, without source, so they cannot be ported.

## 5. Suggested order

1. Confirm the section 3 decisions, especially the drawdown limit, the verdict across the three runs, and the one-minute bars for ambiguous bars.
2. Port GOLD ORB under the new standard, as a negative control.
3. Donchian / Turtle, then Connors RSI(2), then Supertrend once G5 is settled.
4. London breakout, once the UTC session logic with daylight saving and a session spread row exist.
5. Machine learning only after a walk-forward test exists.

## 6. Limits

- One search per topic, read from snippets. The CodeBase search did not confirm another free gold EA with source. Filtering [mql5.com/en/code](https://www.mql5.com/en/code) by XAUUSD would be the next step.
- Nothing here is a recommendation to trade. Spec section 11 says the same.
