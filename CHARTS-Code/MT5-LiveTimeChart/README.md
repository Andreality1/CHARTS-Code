# MT5 live feed in shared memory

One program (the **feeder**) reads live data from the running MT5 terminal and writes it into a named block of shared memory. Programs on this PC read that block directly: that is the **calculation channel**. A small bridge serves the same data to the browser chart: that is the **display channel**. Nothing is written to disk, nothing is sent over the network, and no reader checks in a loop. The full interface, with every value and parameter, is in [INTERFACE.md](INTERFACE.md).

## Files

| File | What it is |
|---|---|
| `INTERFACE.md` | The interface: who writes, who reads, both channels, every value and parameter |
| `python/feeder.py` | The writer: reads one symbol and timeframe from MT5 and writes the shared-memory block |
| `python/live_feed.py` | The layout, the reader (`LiveFeed`, with the `last_bars` option) and the wake-up signal (`Wake`) |
| `python/web_bridge.py` | The display channel: serves the chart page and the live stream at `http://127.0.0.1:8765/` (no window) |
| `python/web/index.html`, `chart.js`, `chart_math.js` | The browser chart: the page, its drawing and live connection, and the chart arithmetic |
| `python/web/tests.html` | Browser tests for the chart arithmetic (16 checks, linked from the chart) |
| `python/speed_check.py` | Measures how fast a program gets each write (used for the speed validation) |
| `python/check_hub.py` | Compares the block with MT5 (read only) and prints PASS or FAIL for each item |
| `python/tick_table.py` | `TickTable`: a program's own table of the last ticks, rewritten only when it differs |
| `python/read_live.py` | Console reader for the live quote and bars |
| `python/read_ticks.py` | Console reader that keeps a tick table and prints only the changes |
| `python/chart_app.py` | The older desktop chart window. Not in the menu; kept for reference |
| `python/test_*.py` | 86 tests: layout, shared memory, wake-up signals, the tick table, the feeder's rules, the `last_bars` option, the display channel, the speed summary, and the older chart window |
| `mql5/LiveShmPublisher.mq5` | An Expert Advisor writer inside MT5 (alternative; not part of the interface) |
| `live_feed.bat` | Menu and shortcuts for all of the above |

## Quick start

Double-click `live_feed.bat` in this folder, or run it from a terminal:

| Menu | Command | What it does |
|---|---|---|
| 1 | `live_feed.bat feeder` | Starts the feeder for XAUUSDm M1 in a new window |
| 2 | `live_feed.bat history` | Writes 30 days of closed bars to `python\data`, then keeps the file current from the feed |
| 3 | `live_feed.bat read` | Opens a window that prints the live quote and bars |
| 4 | `live_feed.bat ticks` | Opens a window that keeps the last ticks table |
| 5 | `live_feed.bat once` | Prints one snapshot and exits |
| 6 | `live_feed.bat test` | Runs all the Python tests |
| 7 | `live_feed.bat mt5` | Opens MT5 |
| 8 | `live_feed.bat web` | Starts the display channel in a new window and opens the chart in your browser |
| 9 | `live_feed.bat check` | Compares the feed with MT5 (read only) |

Setup needs only MT5 running and logged in, with the symbol visible in Market Watch (`XAUUSDm` on this broker), and Python 3.11 with the `MetaTrader5` package. The browser chart needs nothing more: the bridge uses only the Python standard library, and the page needs only a browser.

## How it fits together

1. **MT5** is the source. The feeder reads ticks and bars from the running terminal with the MetaTrader5 package. It only reads: it places no orders.
2. **The feeder** is the only writer. It checks MT5 every 100 microseconds, because the package has no tick callback. Each time the quote changes, and at least once a second, it writes the block and then signals every reader.
3. **The block** is named `Local\MT5LIVE_<SYMBOL>_<TF>`, for example `Local\MT5LIVE_XAUUSDm_M1`. It holds the live quote, the bar still forming, the closed bars (500 by default) and the last 20 ticks (layout below).
4. **The calculation channel** is the block itself. Programs on this PC open it and read it. A program that waits claims one of 16 signal slots and sleeps until the feeder writes. A program that needs only the newest bars passes `last_bars` and decodes less.
5. **The display channel** is `web_bridge.py`. It reads the same block and serves the browser chart at `http://127.0.0.1:8765/`. It carries the same data as the calculation channel; the chart draws the newest 120 bars and the tables show every bar.
6. **The order hub** (`MT4-PlaceOrder`) is a separate app with its own page on port 8791. It does not read this feed.

## Setup (once)

1. Start MT5 and log in. Make sure `XAUUSDm` is visible in Market Watch.
2. Start the feeder: `live_feed.bat feeder`, or `python feeder.py --symbol XAUUSDm --tf M1`.
3. Open the chart: `live_feed.bat web`. Or start the console readers you need: `live_feed.bat read`, `live_feed.bat ticks`.

Start order: MT5, then the feeder, then the readers. The chart page waits for the feeder and connects by itself when it starts. The console reader `read_live.py` stops with an error if no feeder is running.

**One feeder per block.** A second feeder for the same symbol and timeframe is refused while the first one is still publishing, because two writers would corrupt the block. Stop the first feeder before you start another one.

## Chart in the browser

`live_feed.bat web` (menu 8) opens a window named `MT5 web chart`, which runs the display channel, and opens `http://127.0.0.1:8765/` in your default browser. Or run `python web_bridge.py` in the `python` folder and open that address yourself.

**Why a bridge.** A browser cannot read Windows shared memory. The bridge reads the block the same way the console readers do, and it sends each new state to the page over Server-Sent Events. The page is updated once per write and never polls. The bridge listens on `127.0.0.1` only, and it refuses any request whose Host name is not `127.0.0.1` or `localhost`.

What the page shows:

- **Header:** symbol and timeframe, the status, bid, ask and spread; the forming bar's open, high, low, close and tick count; the last closed bar; the newest tick number and the number of writes; `feeder to bridge` (feeder write to the bridge's read, on this PC) and `bridge to page` (bridge send to the page receiving it).
- **Status:** `live`, `STALE` (no write for about 5 to 6 seconds), `STOPPED` (the feeder stopped cleanly), `waiting` (no feeder yet) or `bridge not reachable`. Each has an icon and a word, never colour alone. The chart reconnects by itself when a feeder starts.
- **Chart:** the newest 120 closed bars as candles, then the forming bar with a light outline. The solid blue line is the bid and the dashed orange line is the ask, each labelled at the right edge. Hover a candle for a crosshair and its time, open, high, low, close and volume.
- **Tables:** the stored ticks and every closed bar the feed holds, both newest first. The tables give every value the feed sends.
- Times are the broker's server time, shown as they are.

Options: `python web_bridge.py --port 8800` (another port) and `--name "Local\MT5LIVE_XAUUSDm_M5"` (another feed). Only one bridge can use a port; a second one reports that the port is in use.

**Colours.** They come from the dark steps of the reference palette in the dataviz guidance, checked with its six-check validator on the chart surface `#1a1a19`. The bid blue `#3987e5` and the ask orange `#d95926` pass the lightness band, the colour-vision and normal-vision distances, and contrast. The candle colours `#26a69a` (up) and `#ef5350` (down) pass the colour-vision check with a distance of 11.6 (target 8). The page is dark only.

**Tests.** `python -m unittest` (or menu 5) runs the 86 Python tests; the bridge's server tests need Windows. Open `http://127.0.0.1:8765/tests.html` while the bridge runs for the 16 tests of the chart arithmetic, which run in the browser.

## Sharing the feed with other programs

There are two channels. Both carry the same data; INTERFACE.md has the full definition.

| Channel | Who uses it | Address | Notes |
|---|---|---|---|
| Calculation | any program on this PC that can call the Windows API (Python, C#, C++) | `Local\MT5LIVE_XAUUSDm_M1` | the fastest path; reads the block directly |
| Display | web pages, and any program that can make HTTP requests | `http://127.0.0.1:8765` | JSON; served by `web_bridge.py` |

### Calculation channel

Follow these steps to read the block directly:

1. **Know the name.** The block is `Local\MT5LIVE_<SYMBOL>_<TF>`. The reader must run in the same Windows user session as the feeder.
2. **Open it read-only; never create it.** Open the named file mapping with read access (`OpenFileMappingW`) and map a view. If the mapping does not exist, the feeder is not running: wait and try again.
3. **Check the header.** Slot 0 must be `0x4D54354C` and slot 1 must be `2`. Otherwise the block is not this layout.
4. **Claim a wake-up slot.** Create the mutex `<name>_CLAIM_<n>` for n = 0 to 15. If it already exists (`ERROR_ALREADY_EXISTS`), another reader has that slot: try the next one. Then open the event `<name>_WAKE_<n>` with `SYNCHRONIZE`.
5. **Wait; do not poll.** Call `WaitForSingleObject(event, timeout)`. The feeder sets every slot after each write, so your program wakes once per write. The timeout only keeps your own window or loop responsive.
6. **Copy, then check.** On each wake, copy the whole block. Keep the copy only if slot 4 (seq) was even before the copy and the same after it (seqlock). Read the quote, the bars and the ticks from that one copy.
7. **Update only what changed.** Compare the new ticks with your own table and rewrite it only when they differ (`TickTable` does this in Python). Slot 23 holds the feeder's write time on the monotonic clock, so you can measure the delay on this PC.
8. **Handle the states.** Status 0 means the feeder stopped cleanly: close your view and wait for a new feeder. No write for about 6 seconds means the feeder was killed or hung: close and reconnect. A tick number that goes back means the feeder restarted: reset your table.
9. **Let go.** When you stop, close the event and mutex handles, unmap the view and close the mapping.

In Python, steps 2 to 9 are done by `LiveFeed` and `TickTable`. `feed.read_all(last_bars=20)` returns the quote, the newest 20 closed bars and all stored ticks from one consistent copy. `last_bars=None` returns every bar. Decoding every bar takes about 1 ms per write; the newest 20 take about 0.15 ms, so ask for the bars you need. `web_bridge.py` is a complete example of a reader.

### Display channel

The bridge sends each new state at `http://127.0.0.1:8765/`:

- `GET /api/stream`: a Server-Sent Events stream, one message per write. Each message is one JSON line with the status, the quote, the forming bar, every closed bar and every stored tick. INTERFACE.md lists every field with its type and unit.
- `GET /api/state`: the latest message, once.

**Who can read it from a browser.** A browser lets a web page read data only from the address the page was loaded from. A page loaded from another address (another port, or another app) is blocked, and the bridge does not allow it. Today only the chart page reads the display channel, and it is loaded from the bridge's own address. Programs that are not browsers do not go through a browser, so this rule does not affect them.

**Limits:** the readers must be on the same PC and in the same Windows user session, because of the `Local\` namespace. The bridge listens on this PC only. Another PC would need a bridge that is reachable over the network, which is not built.

## Feeder parameters

| Option | Default | Meaning |
|---|---|---|
| `--symbol` | `XAUUSDm` | Symbol as the broker names it |
| `--tf` | `M1` | Timeframe: M1, M5, H1, and so on. Use one feeder per timeframe. |
| `--bars` | 500 | Closed bars kept in the block (every one is sent on both channels) |
| `--ticks` | 20 | Ticks kept in the tick table |
| `--poll-us` | 100 | How often MT5 is checked, in microseconds |
| `--seconds` | 0 | Stop after this many seconds (0 = until Ctrl+C) |

Console reader options: `--name` picks the block, `--table` prints the whole tick table, and `--spin` makes the reader check the block in a tight loop instead of waiting for the signal. Spinning is the fastest and uses one full processor core per reader.

## The block (layout v2)

Every number is a little-endian float64 (8 bytes), so any language can read it.

| Bytes | Content |
|---|---|
| 0–191 | 24 header slots (table below) |
| 192–255 | Symbol name, ASCII, NUL padded |
| 256–319 | Live quote: bid, ask, last, volume, time_msc, flags, volume_real, spread_points |
| 320–383 | Forming bar: time, open, high, low, close, tick_volume, real_volume, spread |
| 384 up to the tick table | Closed bars, 64 bytes each, oldest first. The count is in slot 10. |
| after the closed bars | Tick table, 64 bytes per tick, oldest first. The count is in slot 20. |

Each tick row holds: seq, time_msc, bid, ask, last, volume, flags, volume_real. `seq` numbers the ticks of one feeder run: 1, 2, 3, and so on. At the defaults the block is 33,664 bytes.

| Slot | Name | Meaning |
|---|---|---|
| 0 | magic | `0x4D54354C` |
| 1 | version | 2 |
| 2 | total | Size of the whole block in bytes |
| 3 | header bytes | 256 |
| 4 | seq | Seqlock: odd while a write is in progress, even when stable |
| 5 | status | 1 = running, 0 = stopped cleanly |
| 6 | timeframe | MT5 timeframe value (1 = M1, 16385 = H1) |
| 7 | digits | Price digits of the symbol |
| 8 | point | Point size of the symbol |
| 9 | capacity | Closed-bar capacity |
| 10 | count | Closed bars valid now |
| 11–13 | offsets | Live quote 256, forming bar 320, closed bars 384 |
| 14 | bar bytes | 64 |
| 15 | publishes | Writes so far, heartbeats included |
| 16 | published UTC | Seconds of the last write (for detecting a stopped feeder) |
| 17 | last bar | Open time of the newest closed bar |
| 18 | tick offset | Byte offset of the tick table |
| 19 | tick capacity | Rows the tick table can hold |
| 20 | tick count | Tick rows valid now |
| 21 | newest seq | Seq of the newest tick stored |
| 22 | tick bytes | 64 |
| 23 | publish time | Monotonic clock at the last write, for delay checks on this PC |

Times are broker server time in seconds, except `time_msc` (milliseconds) and `published UTC` (UTC seconds).

**Reading safely:** read slot 4. If it is odd, the feeder is writing, so wait. Copy the block, then read slot 4 again. Keep the copy only if both values are equal and even. `LiveFeed.read_all()` does this, so a reader never mixes half of one update with half of the next.

**Wake-up signals:** the feeder creates 16 Windows events, named `<block>_WAKE_<n>`. A reader claims a free one with `open_wake()`, which creates a claim named `<block>_CLAIM_<n>`. After every write the feeder sets all 16, so each claimed reader wakes once per write. If every slot is taken, `open_wake()` reports it.

**Restart order:** if you change `--bars` or `--ticks`, stop the feeder, let the readers close, and start the feeder again, because the block size changes.

## Speed (validation)

**Question checked:** does the display channel slow the calculation readers?

**Setup.** The feeder was running and the machine has 12 logical processors. Four readers started together, each in its own process: three decode every closed bar, and one decodes only the newest 20 (`--last-bars 20`). The delay is measured from the feeder's write to the reader holding decoded data. The feeder used about 87% of one core, as designed. "Writes" is how many distinct writes each reader handled; the market sets that number, so compare runs only within the same period.

| Run | Display channel | Writes per reader | Every bar: median / p90 (ms) | Newest 20 bars: median / p90 / p99 (ms) | Display CPU |
|---|---|---|---|---|---|
| Baseline, 40 s | off | 124–125 | 1.19–1.23 / 1.46–1.50 | 0.25 / 0.33 / 0.51 | 0% |
| Display, no page, 40 s | on, no page | 121 | 1.15–1.18 / 1.49–1.50 | 0.27 / 0.34 / 1.11 | 0.9% |
| Display, page open, 40 s | on, page drawing | 107 | 1.17–1.21 / 1.52–1.58 | 0.27 / 0.38 / 1.42 | 1.1% |
| Baseline, 180 s | off | 688 | 0.88–0.98 / 1.23–1.26 | 0.22 / 0.29 / 0.45 | 0% |
| Display, page open, 180 s | on, page drawing | 548 | 1.24–1.27 / 1.60–1.65 | 0.27 / 0.38 / 1.42 | 1.1% |
| Control, 180 s (nothing changed) | off | 528 | 1.21–1.23 / 1.52–1.54 | 0.26 / 0.37 / 1.01 | 0% |

**Findings.**
- **The display channel does not measurably slow the calculation readers.** In the 180-second runs, with the page open and drawing, the median for readers that decode every bar was 1.26 ms, against 1.22 ms for the control run in the same period: 0.04 ms more. For the newest-20 readers it was 0.27 ms against 0.26 ms. The 40-second runs with and without the display agree.
- **Run-to-run drift is bigger than the display's effect.** The no-display baseline itself moved from 0.94 ms to 1.22 ms (median, every bar) between two 180-second runs, with nothing changed. At the 90th percentile, the display run for every-bar readers was about 0.1 ms above its control. That is smaller than the drift.
- **Nothing was missed.** No reader in any run lost a write.
- **The display channel's CPU use is about 1% of one core.** The feeder's share did not change in any run.
- **Decoding is the largest cost.** For readers that decode every bar, decoding takes about 1.1 ms of the 1.2 ms delay. For the newest 20, it takes about 0.15 ms of the 0.25 ms. Programs that need only recent bars should ask for them with `last_bars`.

**Browser chart, live on this PC (display channel).** `feeder to bridge` was 1.1 to 1.2 ms, because the bridge decodes the whole feed. `bridge to page` was about 3 ms, for a message of about 50 KB per write.

**How to repeat the check:**

```powershell
python speed_check.py --seconds 180                 # one reader, waits for the signal
python speed_check.py --seconds 180 --last-bars 20  # decodes only the newest 20 bars
python speed_check.py --spin --seconds 30           # never waits: the fastest read, uses a whole core
```

Run several copies at once to see what several programs get. Run the same readers once with the chart closed and once with `live_feed.bat web` open, and repeat the no-display run at the end to see the drift.

**Earlier test, synthetic feed (how a reader waits):**

| How a reader waits | Median delay | CPU use |
|---|---|---|
| Check every 5 ms (not used) | 2.8 ms | 0.7% |
| Check every 1 ms (not used) | 1.0 ms | 1.5% |
| Wait for the feeder's signal (used) | 0.06 ms | 0.2% |
| Spin in a tight loop (`--spin`) | 0.016 ms | about 99% of one core |

The feeder's own step (checking MT5 and writing) uses one processor core, because it checks MT5 every 100 microseconds. The broker's connection adds about 150 ms of ping before a tick reaches MT5, far more than anything on this PC.

## Verification checklist

1. `live_feed.bat test` (or `python -m unittest -v`) runs 86 tests, all OK. The bridge's server tests need Windows.
2. `live_feed.bat feeder` opens a window that prints `feeder running: XAUUSDm M1 -> Local\MT5LIVE_XAUUSDm_M1`.
3. `live_feed.bat check` prints PASS for every item (feed header, live quote, spread, forming bar, closed bars, last 20 ticks) and `result: all checks passed`.
4. `live_feed.bat web` opens the chart: the status shows `live`, and the newest tick number rises while the market moves. `http://127.0.0.1:8765/tests.html` shows all 16 tests passed.
5. Stop the feeder with Ctrl+C, or let `--seconds` run out: the chart shows `STOPPED`. Closing the feeder's window with its X button is expected to show `STALE` after about 6 seconds instead; this is not yet tested. Start the feeder again and the chart returns to `live` by itself.
6. `live_feed.bat once` prints the quote, the forming bar and the newest closed bars, with status `live`.

## Limits

- MT5 must be running and logged in. The feeder only sees what the terminal has.
- Readers and the feeder must run in the same Windows user session, because the block is named `Local\`.
- The browser chart works on this PC only, while the bridge runs.
- Each symbol and timeframe needs its own feeder, and only one feeder may write each block. Shared memory does not cross PCs.
- The tick table keeps only the newest ticks. A reader that falls far behind misses the older ones; `missed` reports how many.
- Outside market hours there are no new ticks, so the prices stay the same while the status stays `live`.
- The `vol` column shows 0 because MT5 reports no volume on these quote ticks.
- The chart draws the newest 120 closed bars; the tables show every bar the feed holds.
- The order hub is not connected to this feed.
- Nothing trades. The feeder only reads.
- `python/chart_app.py` (the desktop window) is still in the folder but no longer in the menu. It can be deleted.

## Alternative writer: the EA inside MT5

`mql5/LiveShmPublisher.mq5` writes the same layout from inside MT5, without Python. It is not part of the interface. It needs DLL imports (Tools → Options → Expert Advisors → "Allow DLL imports"), and it does not yet signal readers or check for another writer, so do not run it alongside the feeder for the same symbol and timeframe. It compiles with 0 errors and 0 warnings on MT5 build 6266, but it has not run with live data. Menu option 7 copies and compiles it.
