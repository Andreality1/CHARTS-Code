Strategies-TrendPullback
Strategy: Trend Pullback. Written for this project, not downloaded. It trades gold (XAUUSD) on hourly bars.

Files in this folder
- strategy.py: the rules. The test page runs this file. Do not change it while the forward test runs.
- validate.py: the history test. It reads MT5 history only and writes validation-results.txt.
- validation-results.txt: the last history test.
- forward_test.json: when the live forward test started. Created the first time the test page runs.
- Strategies-TrendPullback.bat: starts the test page.

The rules, in short
- Uptrend: the 50-hour average is above the 200-hour average. Downtrend: below it.
- Buy: in an uptrend, an hour dips down to the 50-hour average and closes back above it. Sell short: the mirror image in a downtrend.
- Stop: 2 x ATR(14) from the entry. It does not move.
- Exit: the trend flips against the trade, or the stop is hit. No take-profit. One trade at a time.

History test (validation-results.txt)
- From 2024 onward, open trade counted: 147 trades, profit factor 1.11.
- From 2024 onward, closed trades only: 146 trades, profit factor 1.03.
- Largest drop from a peak: 1,585 points.
- Nearby settings: 18 of 27 profitable from 2024 onward. The rule needs two thirds, so this passes only at its minimum.
- Overall: PASS.

Forward test (live, paper trading)
- It uses the newest MT5 bars. It sends no orders and buys or sells nothing.
- It starts flat, with the hourly bar that is forming when it is first run. Only bars that close after that count. The short that was open from 17 November 2026 is not counted.
- It uses the settings in strategy.py, not the values typed on the chart.
- Rule, set before the test started: after 4 weeks and 20 trades, the profit factor must be above 1.0.
- The numbers update every minute while the black window is open. Trades are worked out from MT5's bars, so closing the window loses nothing.
- To start a new forward test, close the window and delete forward_test.json. The old numbers are then lost.
- MT5 must be open and signed in.

Test chart
- The launcher opens it in your browser. Or open http://127.0.0.1:PORT/chart, with the port the window shows.
- It opens on the forward test. The other two views work as in the Gold folder.
- The chart needs internet access once, to load its chart library.
