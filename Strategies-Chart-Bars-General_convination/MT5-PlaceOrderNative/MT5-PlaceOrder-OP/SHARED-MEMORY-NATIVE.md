# Shared memory, layout version 4

This is the definition of the block that the EA, the DLL, the hub and the chart share. The offsets are in
`NativeOrderLayout.py` (the single source of truth); `test_NativeOrderLayout.py` checks them. This document says what each part
means and who may write it.

Nothing in this layout is a file. The CSV files become a side output: a separate worker reads this block and
writes them on its own schedule, and the trading path never waits for it.

## Goals

- An order goes from the hub to the EA and the outcome comes back without a file, a poll interval or a sleep in
  the trading path.
- The chart and the order page read the same block. Their updates come from the block, not from files.
- Several orders can wait at once (a ring), instead of one slot that refuses the next order.
- Every part has one writer, so no lock is ever held across the trading path.

## Block

- Name: `Local\NativeOrderBridgeV4` (a new name, so the current layout 2 block is not touched while this is built).
- Size: 131072 bytes. 72704 are used.
- Events: `...V4OrderRung` (the hub rings it after an order is written), `...V4StateRung` (the EA rings it after
  the state is published; the hub and the chart wait on it).
- Little-endian. Every section starts on a 256-byte boundary. Numbers are aligned to their size.

## Conventions

- **Seqlock** (market, params, orders, closed trades, candles). The writer makes the counter odd, writes, then
  makes it even again. A reader copies the section and accepts it only when the counter was even and unchanged;
  otherwise it tries again.
- **Ring** (order ring, result ring). `head` is written by the producer, `tail` by the consumer. The producer
  writes the slot first and moves `head` last. The consumer reads the slot, then moves `tail`. The ring is full
  when `head - tail` equals the capacity (counters are unsigned 32-bit and wrap).
- **Times.** UTC epoch seconds for `created`, `when`, `hub_time`, `ea_started`. MT5 server time (epoch seconds) for
  `open_time`, `close_time`, `server_time`, candle times; `tick_msc` is MT5 server time in milliseconds. The
  current files already use these two clocks, so the chart's conversions stay the same.
- **Stamps.** `written_us` (hub), `read_us`, `sent_us`, `confirmed_us` (EA) are microseconds on one clock
  (QueryPerformanceCounter), so the differences are exact.

## Who writes what

| Part | Writer | Readers |
|---|---|---|
| header: `magic`, `layout`, `total_size`, `abi`, `ea_heartbeat`, `ea_version`, `ea_started`, `state_epoch` | EA | hub, chart |
| header: `hub_heartbeat`, `hub_time` | hub | EA |
| params | hub | EA, chart |
| market (price, server time, account, forming candle) | EA | hub, chart |
| orders (open positions of this EA) | EA | hub, chart |
| closed (closed trades of this EA, newest first) | EA | hub, chart |
| bars (closed candles, oldest first) | EA | hub, chart |
| order ring (orders waiting for the EA) | hub writes slots and `head`; EA moves `tail` | - |
| result ring (outcomes waiting for the hub) | EA writes slots and `head`; hub moves `tail` | - |

`state_epoch` goes up by one after each EA publish. A reader that only needs to know "something changed" can
compare it with its last value, and then read the sections it needs under their seqlocks.

## Order flow

1. The hub checks the request, fills an order slot (`kind` 1 = open with side, volume, stop and take distances;
   `kind` 2 = close with `ticket`), writes `written_us` and `created`, then moves `head`. If the ring is full the
   hub refuses the order and counts an overflow.
2. The hub rings `OrderRung` (optional, for a fast wake).
3. The EA takes the slot when `head != tail` (it reads the slot, then moves `tail`). Taking an order is what frees
   its slot, so a second order can be queued while the first is with the broker.
4. The EA runs its rules, sends the order, and fills a result slot with the same `id`, the stamps and the outcome.
   It moves the result ring's `head` and rings `StateRung`.
5. The hub reads the result ring, moves its `tail`, and pushes the outcome to the order page. The result is
   never dropped: if the result ring is full the EA keeps the outcome and tries again on its next cycle (and
   counts an overflow).

## Market, orders, closed trades and candles

- **market** is updated from each tick (bid, ask, `tick_msc`, `updated_us`, and the forming candle's open, high, low
  and close). The server time, offset, account and flags are updated on the timer.
- **orders** is rewritten when the open positions change, and **closed** when a closing deal is added. Both are
  filtered by this EA's magic number and symbol.
- **bars** is rewritten when a candle closes, and once at start. The forming candle lives in `market`, so the
  block is not rewritten on every tick.

## Layout

Sections (byte offsets in the block):

| Section | Offset | Size |
|---|---:|---:|
| header | 0 | 256 |
| params | 256 | 256 |
| market | 512 | 256 |
| orders | 768 | 8256 |
| closed | 9216 | 32832 |
| bars | 42240 | 20544 |
| order_ring | 62976 | 1088 |
| result_ring | 64256 | 8256 |

Capacities: 64 open orders, 256 closed trades, 512 candles, 16 waiting orders, 64 waiting outcomes.

Records (each is the byte offset of the field inside its record or section head):

- **Header** (72 bytes used): magic 0, layout 4, total_size 8, abi 12, ea_heartbeat 16, ea_version 20, ea_started 24
  (i64), hub_heartbeat 32, hub_time 40 (i64), state_epoch 48.
- **Params head**: seq 0, version 4, count 8, values 16 (16 doubles).
- **Market** (144 bytes): seq 0, symbol 8 (16 bytes), bid 24, ask 32, tick_msc 40, server_time 48, gmt_time 56,
  server_offset_s 64, period_min 68, account 72, demo 80, ea_trading 81, currency 88 (8 bytes), updated_us 96,
  bar_time 104, bar_open 112, bar_high 120, bar_low 128, bar_close 136.
- **Array head** (orders and closed): seq 0, count 4, capacity 8, record_size 12.
- **Bars head**: seq 0, count 4, capacity 8, period_min 12, last_bar_time 16.
- **Ring head** (order and result rings): head 0, tail 4, capacity 8, slot_size 12, overflow 16.
- **Open order record** (128 bytes): ticket 0, side 8 (1 buy, 2 sell), volume 16, open_time 24, open_price 32,
  sl 40, tp 48, profit 56 (net: profit, swap and commission), comment 64 (64 bytes).
- **Closed trade record** (128 bytes): ticket 0, side 8, volume 16, open_time 24, open_price 32, sl 40, tp 48,
  close_time 56, close_price 64, profit 72 (net), comment 80 (48 bytes).
- **Candle record** (40 bytes): time 0, open 8, high 16, low 24, close 32.
- **Order slot** (64 bytes): id 0, kind 4 (1 open, 2 close), side 8, volume 16, stop_distance 24, take_distance 32,
  ticket 40, created 48, written_us 56.
- **Result slot** (128 bytes): id 0, status 4, code 8, kind 12, ticket 16, volume 24, price 32, sl 40, tp 48,
  written_us 56, read_us 64, sent_us 72, confirmed_us 80, when 88 (UTC epoch seconds). Bytes 96 to 127 are reserved.

Status codes stay as today: 1 placed, 2 refused, 3 broker error, 4 mismatch, 5 closed. Refusal and broker
error codes are unchanged.

## Compatibility and checks

- A reader refuses a block whose `magic` is not `GOB4` or whose `layout` is not 4.
- The EA refuses to start unless the DLL reports `abi` 4. The DLL is rebuilt with this layout.
- The current layout 2 block and its DLL stay as they are until the switch. The EA and the DLL switch together,
  because the EA can only read one layout.

## Not defined here (next step, after approval)

- The EA logic (when it reads the order ring, how it handles several orders, the asynchronous order call).
- The DLL functions that read and write these sections.
- The hub's HTTP and push API, and the chart's reader.
- The CSV worker.

## Decisions to confirm

1. Sixteen waiting orders and sixty-four waiting outcomes: enough for bursts?
2. Sixty-four open orders and two hundred fifty-six closed trades kept in the block?
3. Keep the four stamps on every result (for the latency figures)?
4. The EA takes an order off the ring before it sends it, so a second order can queue. Is that the behaviour
   you want, or should the EA send one at a time?
