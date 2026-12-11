# Live Lab chart on the MT5 live feed

This folder's chart takes its values from the MT5 live feed, not from the MetaTrader5 package. It follows the brief:
`C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\MT5_FEED_BRIEF.md`

| File | What it is |
|---|---|
| `chart_connection.py` | The server. Reads the week file and the shared-memory block with the brief's reader (`feed_spec`, `live_feed`), serves the page on 127.0.0.1, and sends the feed to it over Server-Sent Events. Read only: it never sends orders and never writes to MT5 or to the shared memory. |
| `chart_connection.bat` | Starts the server and keeps its window open. |
| `index.html` | The chart page. It draws the closed M1 bars (the week, then the live closed bars), the bar still forming, and the quote. |
| `styles.json` | The shape styles, shared with `app.py`. |
| `app.py` | The earlier server that reads MT5 through the MetaTrader5 package. Left as it was; this folder's page does not use it. |

## Start order

1. Open MT5 and sign in.
2. In `MT5-LiveTimeChart`, run `live_feed.bat` and choose 1 (the feeder), then 2 (the history).
3. In this folder, run `chart_connection.bat`. It prints the address to open in the browser.

## Checks

The validation steps are in section 8 of the brief. The chart's own checks (5 to 7) are done by looking at the page:
the first chart shows the week and then the live closed bars with no repeated bar time, a new tick moves the quote
within a second, and the status shows `STALE` after the feeder stops.
