Strategies-GoldTrendBreakout
Strategy: Gold Trend Breakout Lite (Shipra Gupta, SGupta30; MQL5 Code Base 79733).

Files in this folder
- GoldTrendBreakoutLite.mq5: the source the rules were rebuilt from. Kept for reference, not run.
- strategy.py: the rules in Python. The test page runs this file.
- validate.py: the validation. It reads MT5 history only and writes validation-results.txt.
- validation-results.txt: the last validation output.
- Strategies-GoldTrendBreakout.bat: starts the test page, which is the template in BaseFile-Strategies.

Test chart (the one to use)
- The launcher opens it in your browser. Or open http://127.0.0.1:PORT/chart, with the port the window shows.
- It opens on the last 2 years, in daily candles. Buttons: last 1 year, last 2 years, all history; daily or hourly candles.
- "As it really happened" shows the real trades.
- "What if it started flat" starts the rules with no trade at the start of the period, to show how they would
  have behaved from there. It is a what-if, not what happened.
- The blue band along the bottom shows when a buy trade is open; pink for a short trade.
- It refreshes itself every minute with the newest MT5 bars.
- Hover over the chart to read the values at any bar.
- The chart needs internet access once, to load the Lightweight Charts library from unpkg.com.

Validation
Run validate.py with the Python that has the MetaTrader5 package (for example: python validate.py).
It sends no orders and saves no tick data.
