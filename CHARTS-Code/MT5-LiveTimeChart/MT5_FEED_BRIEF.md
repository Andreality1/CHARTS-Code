# MT5 feed brief: one file for building a program on the live XAUUSDm feed

Read this file first. It is the only file an AI or a new program needs in order to work with the feed.
Everything it names is in this project. Paths are relative to `C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart`.

---

## 1. Objective

Build a program that:

1. **At start** draws the last 30 days of XAUUSDm M1 closed bars (the history), from `python\data\XAUUSDm_M1_history.csv`.
2. **Then, in real time**, updates the chart from the tick data in shared memory: the quote (bid/ask), the bar
   still forming, and each new closed bar, as they arrive.

The program is read-only. It never sends orders and never writes to MT5 or to the shared memory.

---

## 2. What already exists (do not rebuild it)

| Piece | Where | What it does |
|---|---|---|
| Writer (the feeder) | `python\feeder.py` | Reads MT5 and writes the shared-memory block. Run it with `live_feed.bat feeder` (menu 1). |
| Week writer | `python\history_backfill.py` | Writes the 7-day file, then keeps it current from the feed. Run with `live_feed.bat history` (menu 2). |
| Reader library | `python\live_feed.py` | Opens the block, copies it safely, decodes it. |
| Specification | `python\feed_spec.py` | Names the sources, the read rules, the join and the checks. Import it or read it. |
| Layout table | `python\memory_map.csv` | Every field of the block with its byte offset, type and unit. |
| Browser chart (example) | `python\web_bridge.py`, `python\web\` | A working chart that shows the same feed in a browser. Read it as a reference. |
| Tests | `python\test_*.py` | 114 tests. Run with `python -m unittest` in the `python` folder. |

The EA writer (`mql5\LiveShmPublisher.mq5`) is not used. Do not run it with the feeder.

---

## 3. The two data sources

### Source A: the week (first load)
- File: `python\data\XAUUSDm_M1_history.csv`
- Description: `python\data\XAUUSDm_M1_history.json` (count, first and last bar time, written time)
- Columns: `time, open, high, low, close, tick_volume, real_volume, spread`
- `time` is broker server time in seconds since 1970. It is not local time.
- Oldest bar first. Closed bars only (the bar still forming is never in the file).
- Read it with `feed_spec.load_history()`, which returns `(bars, description)`.

### Source B: the live feed (real time)
- Shared-memory block name: `Local\MT5LIVE_XAUUSDm_M1`
- It holds: the newest 500 closed bars, the forming bar, the quote, and the last 20 ticks.
- Read it with `feed_spec.read()` (quote, forming bar, closed bars) and `feed_spec.read_ticks()` (ticks).
- Any language can read it. Python is the reference; the layout is in section 5.

---

## 4. Startup order (every new program)

1. **Load the week:** `bars, meta = load_history()`. Draw `bars` as the first chart.
2. **Read the live feed once:** `snap = read()`. Keep `snap.closed`, `snap.forming`, `snap.quote`. Also read the
   tick table once (`read_ticks()`) and remember its newest `seq` as `last_seq`.
3. **Join:** `chart = joined_bars(bars, snap.closed)`. This is the week, then the live closed bars that come after
   the week's last bar. No bar appears twice.
4. **Loop on the feed** (see section 6). Each update:
   - Read the tick table. Every tick with `seq` greater than the last `seq` you hold is new. Keep a tick list of the newest rows.
   - Update the quote (bid, ask) and the forming bar from the newest read.
   - When a closed bar is newer than the last bar in `chart`, append it.
5. **Show the status** on every update: `live`, `STALE` or `STOPPED` (section 7).

---

## 5. The memory layout (version 2)

Byte offsets from the start of the block. All numbers are little-endian float64 (8 bytes), unless marked.

### Header: 24 slots, slot k at byte 8×k

| Slot | Byte | Name | Meaning |
|---|---|---|---|
| 0 | 0 | magic | must be `0x4D54354C` ("MT5L"); otherwise refuse |
| 1 | 8 | layout_version | must be `2`; otherwise refuse |
| 2 | 16 | total_bytes | size of the whole block (33664 at the defaults) |
| 3 | 24 | header_bytes | 256 |
| 4 | 32 | seq | seqlock counter: odd while the writer is writing |
| 5 | 40 | status | 1 = feeder running, 0 = stopped cleanly |
| 6 | 48 | timeframe | 1 = M1 (MT5 enum value) |
| 7 | 56 | digits | price digits (3 for XAUUSDm) |
| 8 | 64 | point | price size of one point (0.001) |
| 9 | 72 | closed_capacity | most closed bars the block holds (500) |
| 10 | 80 | closed_count | closed bars valid now |
| 11 | 88 | live_offset | 256 (quote) |
| 12 | 96 | forming_offset | 320 (forming bar) |
| 13 | 104 | closed_offset | 384 (first closed bar) |
| 14 | 112 | bar_bytes | 64 |
| 15 | 120 | publishes | count of writes so far (rises by 1 each write) |
| 16 | 128 | published_utc | UTC seconds of the last write (use for STALE) |
| 17 | 136 | last_bar_time | open time of the newest closed bar |
| 18 | 144 | tick_offset | byte offset of the tick table (384 + 64 × closed_capacity) |
| 19 | 152 | tick_capacity | tick rows the table holds (20) |
| 20 | 160 | tick_count | tick rows valid now |
| 21 | 168 | newest_tick_seq | sequence number of the newest tick stored |
| 22 | 176 | tick_bytes | 64 |
| 23 | 184 | publish_ns | monotonic clock at the last write (this PC only; for delay checks) |

### Symbol: byte 192, 64 bytes, ASCII, zero-terminated (for example `XAUUSDm`).

### Quote: byte 256 (8 fields, 8 bytes each)

| Byte | Field | Unit |
|---|---|---|
| 256 | bid | price |
| 264 | ask | price |
| 272 | last | price (often 0 for CFDs) |
| 280 | volume | ticks |
| 288 | time_msc | broker milliseconds |
| 296 | flags | MT5 tick flags |
| 304 | volume_real | volume |
| 312 | spread_points | points |

### Forming bar: byte 320 (8 fields)
`time` 320 (broker seconds), `open` 328, `high` 336, `low` 344, `close` 352, `tick_volume` 360, `real_volume` 368, `spread` 376.

### Closed bars: start at byte 384, 64 bytes per bar, oldest first
Bar k starts at `384 + 64 × k`, for k = 0 … closed_count − 1. Fields inside each bar, in this order:
`time` +0, `open` +8, `high` +16, `low` +24, `close` +32, `tick_volume` +40, `real_volume` +48, `spread` +56.

### Tick table: starts at byte `tick_offset` (header slot 18), 64 bytes per row, oldest first
Row j starts at `tick_offset + 64 × j`, for j = 0 … tick_count − 1. Fields inside each row:
`seq` +0, `time_msc` +8, `bid` +16, `ask` +24, `last` +32, `volume` +40, `flags` +48, `volume_real` +56.

The full table with the same offsets is in `python\memory_map.csv`.

---

## 6. How to read it safely (every read, any language)

1. Open the block **read-only** by name `Local\MT5LIVE_XAUUSDm_M1`. If it does not exist, the feeder is not running.
2. Copy the whole block into memory (33664 bytes at the defaults; or read `total_bytes` first).
3. Read `seq` (slot 4). If it is odd, the writer is busy: wait a moment and copy again.
4. Read the magic and the layout version. Refuse anything other than `0x4D54354C` and `2`.
5. Decode the fields at the offsets above from your copy.
6. Read `seq` again. If it changed, the copy is torn: copy again. Accept the copy only when `seq` was even and is unchanged.
7. Waiting, not polling: the feeder signals each write through 16 named events `Local\MT5LIVE_XAUUSDm_M1_WAKE_<n>`
   (n = 0 … 15). Claim a free slot n by creating the mutex `Local\MT5LIVE_XAUUSDm_M1_CLAIM_<n>`; if it already exists,
   try the next n. Then wait on `..._WAKE_<n>` with a 500 ms timeout. Python: `LiveFeed.open_wake()` does this.
   Polling without the event is possible but uses more CPU; the feeder writes on every tick change.

Reference: `feed_spec.read()` and `feed_spec.read_ticks()` do steps 1–6.

---

## 7. Display rules (the same in every program)

- **Prices:** show with `digits` decimal places (3 for XAUUSDm). Python: `feed_spec.price(value, digits)`.
- **Times:** the feed's times are the broker's clock. Show them as they are, with no time-zone conversion.
  Python: `feed_spec.broker_time(seconds, msc)`.
- **Status:** the status is `STOPPED` when slot 5 is 0. It is `STALE` when `now − published_utc > 5 s`. Otherwise `live`.
  Python: `feed_spec.status_of(snap)`. Use the same words everywhere.
- **Closed bars** are the bars that are finished. The forming bar is the one still moving. Never mix them.
- **The chart** shows the joined list (week, then live). Draw the newest bars on the right.

---

## 8. Validation: what must pass before the program is trusted

Run these in order. Each one names a check; a FAIL means stop and fix it first.

| # | Check | How to run | Must be |
|---|---|---|---|
| 1 | Memory map agrees with the code | `python feed_spec.py --offline` (in `python`) | ALL PASS |
| 2 | Feeder is running and the block is valid | `python feed_spec.py` (feeder running) | ALL PASS |
| 3 | Week file and live feed agree | `python feed_spec.py --sources` (feeder running) | ALL PASS |
| 4 | Tests pass | `python -m unittest` (in `python`) | OK, 114 tests |
| 5 | Your program: the first chart shows the week, then the live closed bars after it, with no duplicate bar time | your program | visually checked |
| 6 | Your program: a new tick changes the quote within 1 s | your program, with MT5 trading | visually checked |
| 7 | Your program: the status shows `STALE` after the feeder is stopped (not `live`) | stop the feeder, wait 6 s | STALE shown |

The checks in 2 and 3 are the ones the program can run itself. `validate_sources()` returns them as rows
`(check, passed, detail)`.

What check 3 tests:
- the week file has bars, the count matches its description, bars are in time order with no duplicates,
  and its last bar matches the description;
- the live feed is readable and starts at or before the week file ends;
- the week file is within 2 bars of the feed's newest closed bar;
- the overlapping bars are identical (open, high, low, close);
- the tick table has ticks.

---

## 9. Steps to build the objective program (in order)

1. **Start the writers.** Menu 1 (feeder), then menu 2 (week history). Keep MT5 open and logged in.
2. **Check the feed.** Run checks 1–3 in section 8. Do not continue until all pass.
3. **Create the program's folder** and put a `README` in it that names this file.
4. **Load the week** from the file (section 3, source A). Confirm the bar count against the description.
5. **Read the live feed** once (section 6). Confirm the status is `live`.
6. **Join** the week and the live closed bars (section 4, step 3).
7. **Draw the joined chart** with the display rules (section 7).
8. **Start the tick loop**: wait on the feed's event (section 6, step 7), read the tick table, and handle new ticks
   (section 4, step 4).
9. **Handle the status** every loop: `live`, `STALE`, `STOPPED`. Show it on screen.
10. **Test** checks 5, 6 and 7 in section 8 by looking at the program.
11. **Keep it read-only.** Do not start a second writer on the same block name. The feeder refuses a second writer
    while the first is live.

---

## 10. Limits and open items

- The feed holds only the newest 500 closed bars. Older bars come only from the week file.
- The week file is current only while the history process (menu 2) runs. Check 3 reports when it is behind.
- Weekend and holiday gaps in the bars are normal: the market is closed.
- The tick table holds the last 20 ticks only. Keep your own list if you need more.
- Closing the feeder's window with the X button has not been tested. Expect `STALE`, not `STOPPED`.
- The order hub (`MT4-PlaceOrder\hub.py`) is a separate app. It is not part of this feed and this brief does not use it.
- MT5 is read only. No orders are placed by any program in this project.
- If the layout changes, change `memory_map.csv` and this file together, and bump the layout version.
