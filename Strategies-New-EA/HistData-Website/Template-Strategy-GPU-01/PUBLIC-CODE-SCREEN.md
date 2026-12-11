# Public code screen: XAUUSD candidates

Checked on 1 Dec 2026, as option D of [ALGORITHM-CANDIDATES.md](ALGORITHM-CANDIDATES.md). Nothing was downloaded, compiled or run.

## Result

About 50 strategy candidates were checked. Three pass the must-haves, four need one more check, three can be used as reference only, and the rest fail on licence, missing stops or missing rules.

## What was searched

- **MQL5 CodeBase:** the site's own search, run in the browser. "XAUUSD open source" has 8 pages, and pages 1 to 3 were read. "XAUUSD" has 31 pages, and pages 1 to 3 were read. The rest are mostly indicators and were not read.
- **MQL5 items read in full:** 79822, 79733, 79531, 79828, 79825, 80121, 78968 and 71189.
- **GitHub:** 12 repositories read, including the README, the LICENSE where it was served, and the source shown on the page.
- **TradingView:** 8 scripts with the open-source badge, from search results. 7 were read and 1 returned 404. The Pine source did not appear in the fetched text for any of them.
- **Web search (standard mode):** mql5.com, github.com and tradingview.com.

## Must-haves

1. Source readable without a download, or a file you allow us to download (one yes per file).
2. A licence or the author's terms that allow adapting it. "Open source" with no terms means reference only.
3. Gold on H1, M15 or M5, or a rule that moves to one of them.
4. Written rules complete enough to code: entry, exit, stop, target, size and time window, with units.
5. A defined initial stop, so that one R exists under our standard.
6. No martingale, grid, averaging-in or unbounded pyramiding. No news, tick or order-book data we do not have.
7. Not compiled-only, not private, and no payment for the source.

## Keep: port candidates

| Candidate | Licence or terms | Stop and target | Notes |
|---|---|---|---|
| FvgGold-EA ([GitHub](https://github.com/foeed/FvgGold-EA)) | MIT, LICENSE checked | Stop 3.0 price units past the FVG edge; target 1.5R; break-even at 0.5×ATR | Readable MQL5, 952 lines, no news data. The author fixed a P/L double-count on 12 Sep 2026 and does not say the tests were rerun. The optimiser's criterion is win rate. The FVG score needs an exact definition, and "price units" need mapping to dollars. |
| Opening Range Breakout EA Gold ([CodeBase 79822](https://www.mql5.com/en/code/79822)) | "Use it as it is, adapt it, build your own version on top of it." | Stop on the far side of the 30-minute range; target 1.5× stop; 1% of balance | The trigger is a candle close, which fits our fill model. Porting needs the `.mq5` (19.18 KB), which is a download and needs your permission. No results are published. Session times are fixed offsets, so daylight saving moves them. |
| London breakout rules ([GitHub](https://github.com/TradingTPSL/Trading-Strategies-TPSL.si)) | MIT per README and sidebar; LICENSE not read (HTTP 503) | Range 03:00 to 08:00 broker time; stop orders 0.2 beyond the range; stop on the other side, at most 0.6% of price; target 2.5R | The rules are written out in full. Stop orders trigger inside a bar, and the template fills only at the next open, so a fill rule is needed. "Broker time" needs UTC conversion. The author reports PF 1.35 over 239 trades in one 13-month window and says there is no walk-forward test. |

## Check first: one open point each

| Candidate | Licence or terms | Open point |
|---|---|---|
| Volume-profile backtest, V7 and V8 ([GitHub](https://github.com/sonu71072/XAUUSD-Volume-Profile-Backtest)) | MIT, LICENSE read | Needs volume at each price, and the template's bars carry no volume. The threshold was set on full-sample data, and the out-of-sample samples are 13 and 27 trades. The README has a note addressed to AI assistants, which was ignored. |
| xauusd-trend-follow ([GitHub](https://github.com/maker-tung/xauusd-trend-follow)) | CC BY-NC 4.0, abridged, with added lines | Non-commercial use only. The figures disagree: 25.8% wins in one table and 28% in the text, and PF 1.17 against roughly 1.7 implied by 25.8% wins at 4.8 to 1. |
| xauusd-mt5-expert-advisor ([GitHub](https://github.com/RicardoBarato/xauusd-mt5-expert-advisor)) | GPL-3.0-only | The entry trigger is past line 1000 and needs the raw file, which is a download. Any shared derivative must also be GPL. |
| SMC ICT Backtest XAUUSD + MNQ ([TradingView](https://www.tradingview.com/script/QpR7OWpA-SMC-ICT-Backtest-XAUUSD-MNQ/)) | Open-source badge only | Source not visible in the fetched text. The pivot-sweep rules are partly subjective, and the time zone is not stated. Re-implement from the rules only. |

## Reference only: licence unclear

Re-implement from the written rules at most. Do not copy code.

| Candidate | Terms | Rules as written |
|---|---|---|
| Gold Trend Breakout Lite ([CodeBase 79733](https://www.mql5.com/en/code/79733)) | "Educational code" disclaimer only | Long if D1 EMA(100) rose over the last 3 days, short if it fell. Enter on an H1 close beyond the previous 120-bar high or low. Stop 3×ATR(14). Break-even at +1R. No take-profit. Fixed 0.01 lot. |
| Supertrend EA Gold Breakeven ([CodeBase 79531](https://www.mql5.com/en/code/79531)) | "Open source", "provided as is, use at your own risk" | ATR 10 × 3.0 flips on closed candles. Stop at the Supertrend line plus 50 points. Target 2× stop. Break-even at 1×. An opposite flip closes the trade. |
| Algo: EMA Trend Cross, M30 ([CodeBase 78968](https://www.mql5.com/en/code/78968)) | "Open source" wording, no licence | EMA 20 crossing EMA 50 on closed M30 bars, with the close above EMA 20 and EMA 200. Stop 1%. Daily close-all at 20:00. Window 07:00 to 19:00. M30 is not one of our three runs. The author's backtest reads +110.73% on 1,000 USD, but the author and the banner name differ, and a 34h30m maximum hold conflicts with the daily close-all. |

## Rejected

- **Grid, averaging or pyramiding:** XANDER Grid XAUUSD ([71776](https://www.mql5.com/en/code/71776)); Xander Grid RSI Gold; XANDER Gold Recovery ([72278](https://www.mql5.com/en/code/72278)); SuperTrend VPT (Market); Tomukas Wave VWAP DCA Scalper PRO (TradingView, add-on ladder); Algo-Trading-Experiment (GitHub, 98% of equity, four pyramid entries, code unreadable).
- **Needs news or external data:** News Straddle EA ([79828](https://www.mql5.com/en/code/79828)), which does not run in the tester; cfournel/orderBlock (GitHub), which uses an economic calendar and COT weighting, has no licence, and ships compiled binaries.
- **Does not run, contradicts its README, or looks ahead:** JoelPasapera/ExpertAdvisory (does not run as displayed; the default entry uses the entry candle's own high and low); BAKOMEGoldScalper (a 100-lot cap makes the sizing something other than 1% risk, the daily cap never resets, and the ICT structure does not gate entries); ikeawesom/xauusd-backtest (a "WIN" is a price touch, not profit and loss).
- **No stop, so R cannot be measured:** AluminumShark/Tick-Backtest (MA 12 and 34 with RSI 14; 3.28× leverage; tuned on 2024; tick data not included).
- **Rules or parameters missing:** Gold Trade Setup (Arthavidhi, TradingView; no parameters); XAUUSD Auto Strategy (TradingView; no entry triggers); XAUUSD Trend Strategy (TradingView; ambiguous entries); GOLD Volume-Based Entry (Rendon1; no default stop; fixed $5 target); MACD Volume (PineIndicators; full-equity sizing; 10,100-point stop); Advanced Gold Scalping with RSI Divergence (1-minute; pip size undefined; last updated June 2024); Shivkeerth-Laj/XAUUSD-Backtesting (rules not written; notebook unread; MIT claimed with no LICENSE file); ASQ Safe Scalping v1.20 ([71189](https://www.mql5.com/en/code/71189); stop and target values not on the page; licence unclear; Monte Carlo claims only); GSLP Active Research EA ([80121](https://www.mql5.com/en/code/80121); the author says no edge was shown, and a 2R pullback test lost USD 5,540.87).
- **Private, proprietary, compiled or paid:** Sandyyy123/xauusd-scalper-research (all rights reserved); paulobankai/expert-advisor-mt5 (source private); Michael-Ishak (C++ on request); AI Gold Dust (Market, compiled only); XAU 1 Minute (free EA, full source sold for $800); GoldScalpBot (rent to trade live).
- **Not labelled open source, so not screened in:** Devil Trader AI Lite (79905), H4 Breakout Retest EA (78537), Giano Session Range Breakout (79679), Seven-Bar Pressure Flip (79887), APEX Velocity, SMC Gold liquidity sweep (77639), Gold Breakout EA H4 "+90%" (77691), EMA Cross Scalper M15, Moving Average Crossover EA Gold (79234).
- **Machine learning:** soloshun/Quantitative-XAUUSD-Strategy (MIT; XGBoost and LSTM research; no walk-forward). Excluded for now.
- **Not strategies, kept for later:** RealCost XAU Session Cost Snapshot (open-source script that records a broker's contract settings); History Integrity Auditor (checks MT5 bar history); Repaint Inspector (checks whether an indicator repaints); Local Timezones library (time zones and daylight saving); letianzj/quanttrader (Apache-2.0 framework); PropFirm Equity Protector and Daily Loss and Profit Lock (risk guards); trade panels and managers; indicators.

## Source notes

- Several titles and pages name different authors: "MetaSignalsPro" against Christophe Trouillas (78968); "Robin2.0" against Muharrem Rogova (71189); Latradeclub against Marwanefxx (TradingView).
- Several self-reported figures do not match the author's own numbers: BAKOMEGoldScalper (68.7% wins at 2.3 to 1 implies a profit factor near 5, not 1.82), maker-tung, and ASQ.
- Three LICENSE or source pages returned HTTP 503 (TPSL, ExpertAdvisory, Tick-Backtest's strategy file). One TradingView page returned 404.

## Limits

- Pages 4 to 8 of "XAUUSD open source" and pages 4 to 31 of "XAUUSD" were not read.
- MQL5 attachments were not opened, because that means downloading them.
- Licence checks depend on what the page shows. A licence file that was not served was not read.

## Decisions needed

1. Permission to download the ORB Gold `.mq5` (79822, 19.18 KB) for porting.
2. Policy for reference-only items: re-implement from the written rules, without copying code. Proposed.
3. Add a defined initial stop to the must-haves. Proposed.
4. A fill rule for intrabar stop orders (London breakout). The 1-minute bars in the data folder can settle it.
5. Time standard: UTC, with daylight saving handled in code.
6. Volume: check whether the HistData one-minute files carry volume. If they do not, drop the volume-profile candidate.

## Proposed order

FvgGold-EA first (MIT, readable, no download needed). Then London breakout, once the fill rule is set. Then ORB Gold, once the download is allowed.
