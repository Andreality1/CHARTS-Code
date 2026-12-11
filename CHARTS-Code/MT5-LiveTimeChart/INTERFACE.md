# Live feed interface

This is the reference for sharing the live MT5 feed on this PC. It says who writes, who reads, through which channel, and what every value means. Section 7 lists every parameter the programs use.

## 1. The layer in short

- **Writer.** `python/feeder.py` is the only program that writes the feed. It reads MT5 (XAUUSDm, M1) and writes the result into shared memory. No other program writes into it.
- **Readers.** Programs that read the memory. Any number can read at the same time, and reading never changes what the writer writes.
- **Calculation channel.** The shared-memory block `Local\MT5LIVE_XAUUSDm_M1`. Programs on this PC read it directly. This is the fastest path and the one for calculations. It has no port number: its name is its address.
- **Display channel.** `http://127.0.0.1:8765`, served by `python/web_bridge.py`. It reads the same block and sends each new state to web pages as JSON over a local HTTP stream. It is for display only.
- **Same data on both channels.** Every closed bar the feeder holds (500 by default) and every stored tick (20 by default). The chart draws the newest 120 bars and the tables show all of them. Drawing fewer bars changes what is shown, not the data.
- **Outside this interface.** The order hub (`MT4-PlaceOrder/hub.py`, its page on port 8791) is an independent app and does not read this feed. The MT5 expert advisor `mql5/LiveShmPublisher.mq5` is a second writer that is not used here.

```
MT5 terminal
   |  read only (MetaTrader5 package), checked every 100 microseconds
   v
feeder.py  -- the only writer
   |  Local\MT5LIVE_XAUUSDm_M1   (shared memory, layout version 2)
   |
   +--> calculation channel: programs on this PC read the block directly
   |
   +--> web_bridge.py --> display channel: http://127.0.0.1:8765 --> browser chart
```

## 2. Calculation channel: shared memory

### 2.1 Name and access
- Name: `Local\MT5LIVE_<SYMBOL>_<TF>`, for example `Local\MT5LIVE_XAUUSDm_M1`. The feeder builds it from `--symbol` and `--tf`.
- `Local\` limits it to the current Windows user session. Readers must run in that session.
- Readers open it read-only. Only the feeder creates it.

### 2.2 Layout (version 2)
Every number is a little-endian float64 (8 bytes).

| Bytes | Content |
|---|---|
| 0–191 | 24 header slots (table 2.3) |
| 192–255 | Symbol name, ASCII, padded with zeros |
| 256–319 | Live quote: bid, ask, last, volume, time_msc, flags, volume_real, spread_points |
| 320–383 | Forming bar: time, open, high, low, close, tick_volume, real_volume, spread |
| 384 up to the tick table | Closed bars, 64 bytes each, oldest first. Valid count in slot 10 |
| after the closed bars | Tick table, 64 bytes per row, oldest first. Valid count in slot 20 |

A tick row holds: seq, time_msc, bid, ask, last, volume, flags, volume_real.

Size at the defaults: 33,664 bytes (384 + 500 × 64 + 20 × 64).

### 2.3 Header slots

| Slot | Name | Meaning |
|---|---|---|
| 0 | magic | `0x4D54354C` |
| 1 | version | 2 |
| 2 | total | size of the block in bytes |
| 3 | header bytes | 256 |
| 4 | seq | seqlock: odd while the writer writes, even when stable |
| 5 | status | 1 = running, 0 = stopped cleanly |
| 6 | timeframe | MT5 timeframe value (1 = M1, 16385 = H1) |
| 7 | digits | price decimals |
| 8 | point | point size |
| 9 | capacity | closed-bar capacity (`--bars`) |
| 10 | count | closed bars valid now |
| 11–13 | offsets | quote 256, forming bar 320, closed bars 384 |
| 14 | bar bytes | 64 |
| 15 | publishes | writes so far, heartbeats included |
| 16 | published UTC | PC UTC seconds of the last write |
| 17 | last bar | open time of the newest closed bar |
| 18 | tick offset | byte offset of the tick table |
| 19 | tick capacity | rows the table holds (`--ticks`) |
| 20 | tick count | rows valid now |
| 21 | newest seq | seq of the newest tick stored in this feeder run |
| 22 | tick bytes | 64 |
| 23 | publish time | monotonic clock (perf_counter_ns) at the last write, for delays on this PC |

### 2.4 What the writer does
- **Start-up:** reads the last 60 seconds of ticks (at most 5,000), then the closed bars (`--bars`) and the forming bar. It publishes once.
- **Writes:** every time the quote changes (MT5 is checked every `--poll-us`, 100 microseconds) and at least once a second, so a running feeder is never silent for more than about one second.
- **Closed bars** are refreshed when a new bar opens.
- **Clean stop** (Ctrl+C, or `--seconds` running out) writes status 0. A closed console window ends the process without this step; this is expected but not yet tested on this PC.
- **One writer:** a second feeder for the same name is refused while the block was written in the last 5 seconds.
- **Exit codes:** 0 normal; 1 MT5 not reachable; 2 unknown symbol, unknown timeframe, or no tick yet; 3 the block is already being written by another feeder.

### 2.5 How a reader reads
1. Open the mapping read-only. If it does not exist, the feeder is not running: wait and try again.
2. Check slot 0 (`0x4D54354C`) and slot 1 (2).
3. Claim a wake-up slot: the mutex `<name>_CLAIM_<n>`, n = 0 to 15, then the event `<name>_WAKE_<n>`. If the mutex already exists, the slot is taken: try the next one.
4. Wait for the event. Do not poll. The writer sets every slot after each write.
5. Copy the whole block. Keep the copy only if slot 4 was even before the copy and has the same value after it.
6. From that one copy, decode the quote, the forming bar, the ticks and the closed bars you need. In Python, `LiveFeed.read_all(last_bars=N)`; `last_bars=None` decodes every bar.
7. When you stop: close the event and the mutex, unmap the view, close the mapping.

Reader checks: a tick number lower than before means the feeder restarted, so reset your tables. Status 0 means it stopped cleanly. No write for more than 6 seconds (5 plus a 1-second allowance) means it died or hung.

### 2.6 Limits
- 16 wake-up slots per block. Each program that waits uses one; the display channel uses one.
- Windows only, same PC, same user session.
- Decoding all 500 closed bars costs about 1 ms per write; decoding the newest 20 costs about 0.15 ms.

## 3. Display channel: local HTTP

### 3.1 Address and access
- Address: `http://127.0.0.1:8765`. `--port` changes the port. The bridge listens on 127.0.0.1 only, and on IPv4 only, so programs should write `127.0.0.1`, not `localhost`.
- Host check: the `Host` header must be `127.0.0.1:<port>` or `localhost:<port>`. Anything else gets 403.
- No CORS headers are sent. A browser lets a page read the stream only when the page was loaded from the bridge's own address; pages from other addresses are blocked by the browser. Programs that are not browsers are not affected.
- No login. Protection is the local-only binding and the Host check.

### 3.2 Endpoints

| Method and path | Result |
|---|---|
| `GET /api/stream` | `text/event-stream`: one message per change (3.3) |
| `GET /api/state` | `application/json`: the latest message, once |
| `GET /`, `/index.html`, `/chart.js`, `/chart_math.js`, `/tests.html` | the chart pages |
| anything else | 404 |

### 3.3 Stream framing
- The first line is `retry: 1000`, which tells browsers to reconnect after one second.
- Each message is one line starting with `data: `, followed by a blank line. The JSON has no line breaks.
- If nothing has changed for 15 seconds, a comment line `: keep-alive` is sent.

### 3.4 Message (schema 1)

| Field | Type | Meaning and unit |
|---|---|---|
| `schema` | integer | 1 |
| `status` | string | `waiting`, `live`, `STALE` or `STOPPED` (3.5) |
| `note` | string | empty when live; otherwise the reason |
| `sent_ms` | number | PC clock, milliseconds since 1970, when the bridge published the message |
| `feeder_to_bridge_ms` | number or null | milliseconds from the feeder's write to the bridge's read; only while live; valid on this PC only |
| `symbol` | string or null | e.g. `XAUUSDm` |
| `timeframe` | string or null | e.g. `M1` |
| `digits` | integer | price decimals |
| `point` | number | point size |
| `publishes` | integer | writes so far, heartbeats included |
| `published_utc` | integer | PC UTC seconds of the last write |
| `newest_seq` | integer | seq of the newest tick stored in this feeder run |
| `quote` | object or null | `bid`, `ask` (prices), `spread_points` (integer), `time_msc` (broker server time, milliseconds) |
| `forming` | bar or null | the bar still open |
| `bars` | array | every closed bar the block holds, oldest first |
| `ticks` | array | the stored ticks, oldest first |

A bar has `t` (broker server time, seconds), `o`, `h`, `l`, `c` (prices) and `v` (tick volume).
A tick has `seq`, `msc` (broker server time, milliseconds), `bid`, `ask` and `vol` (tick volume).

### 3.5 Status

| Status | When |
|---|---|
| `waiting` | no feeder has been found yet |
| `live` | the feeder wrote within the last 6 seconds (5 plus the 1-second allowance) |
| `STALE` | the feeder has been silent for longer than that, or the bridge has lost its connection to it |
| `STOPPED` | the feeder wrote status 0 (clean stop) |

The page adds one state of its own, `bridge not reachable`, when its stream is down. The bridge does not send it.

### 3.6 Rates and timing
- One message per feeder write: about once a second when the quote is still, more when it moves. No throttle.
- While connected, the bridge checks the feed at least every 250 ms. While the feeder is away, it tries again every 0.5 seconds.
- Browsers retry the stream after 1 second (3.3).

### 3.7 Errors

| Case | Answer |
|---|---|
| wrong `Host` header | 403, text `forbidden: open http://127.0.0.1:8765/` |
| unknown path | 404 |
| port already in use when the bridge starts | the bridge exits with code 3 |
| unexpected error inside the bridge | `note` says `bridge error: ...`; the bridge keeps trying |

## 4. Speed requirement and how it is checked

- **Measure:** the delay from the writer's publish (slot 23) to a reader holding decoded data. `python speed_check.py` measures it for one reader. Run several copies at once to see what several readers get.
- **Requirement:** the display channel must not add more delay to calculation readers than the normal variation of this PC.
- **Method:** the same readers, in the same period, with the display channel off (control) and on (page open and drawing). Repeat a control run at the end, so the variation between two runs with nothing changed is visible.
- **Result:** see the README, section "Speed (validation)". The display added 0.04 ms to the median of a reader that decodes everything and 0.01 ms to a reader that decodes the newest 20 bars. Two control runs with nothing changed differed by about 0.3 ms. The requirement is met.

## 5. Versions
- Calculation channel: layout version 2 (slot 1). A change to the layout needs a new version number.
- Display channel: `schema` 1. Adding a field keeps schema 1. Removing or renaming a field, or changing a unit, needs schema 2.

## 6. Who may do what
- **Writers:** the feeder only, one per symbol and timeframe.
- **Readers:** any number of programs on this PC. At most 16 can wait on the calculation channel at once, and the display channel uses one of them.
- Nothing sends commands back to the feeder. To change what it publishes (symbol or timeframe), start another feeder.

## 7. Parameters

| Name | Value | Where set | Meaning |
|---|---|---|---|
| symbol | `XAUUSDm` | feeder `--symbol` | symbol as the broker names it |
| timeframe | `M1` | feeder `--tf` | timeframe |
| closed bars | 500 | feeder `--bars` | bars kept in the block (its capacity) |
| ticks | 20 | feeder `--ticks` | ticks kept in the table |
| poll interval | 100 µs | feeder `--poll-us` | how often MT5 is checked |
| run length | 0 (until Ctrl+C) | feeder `--seconds` | stop after this many seconds |
| heartbeat | 1 s | feeder (fixed) | at least one write per second |
| start-up history | 60 s, up to 5,000 ticks | feeder (fixed) | ticks read when the feeder starts |
| one-writer window | 5 s | feeder `LIVE_WINDOW_S` | refuse a second writer while the block was written within this time |
| wake-up slots | 16 | `live_feed` `WAKE_SLOTS` | programs that can wait on one block at once |
| read attempts | 1,000 | `live_feed` | copies tried before a reader gives up on a busy writer |
| bars decoded | all | reader `last_bars` | `None` decodes every bar; N decodes the newest N |
| stale limit | 5 s | `read_live` `STALE_AFTER_S` | silence before a feed counts as stale |
| write allowance | 1 s | `web_bridge` `WRITE_GRACE_S` | extra allowance for the whole-second timestamp |
| bridge check | 250 ms | `web_bridge` `IDLE_MS` | longest wait between checks while connected |
| bridge retry | 0.5 s | `web_bridge` `RECONNECT_S` | pause between attempts while the feeder is away |
| keep-alive | 15 s | `web_bridge` `HEARTBEAT_S` | comment line when nothing has changed |
| browser retry | 1 s | `web_bridge` (`retry:` line) | reconnect delay sent to browsers |
| port | 8765 | `web_bridge` `--port` | display channel port |
| address | 127.0.0.1 | `web_bridge` `HOST` | the only address it listens on |
| schema | 1 | `web_bridge` `SCHEMA` | version of the display message |
| block layout | 2 | `live_feed` | version of the calculation channel |
| chart bars | 120 | `chart_math.js` `VISIBLE_BARS` | bars the chart draws (display only) |
| speed run | 30 s | `speed_check` `--seconds` | default length of one speed measurement |
