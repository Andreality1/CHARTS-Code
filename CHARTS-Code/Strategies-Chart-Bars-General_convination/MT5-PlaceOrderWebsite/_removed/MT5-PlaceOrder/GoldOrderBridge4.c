/*
 * GoldOrderBridge4.c  (ABI 4)
 *
 * The shared block of layout version 4 (see SHARED-MEMORY-V4.md and layout_v4.py). The EA (MQL5, 64-bit) calls
 * these functions; the offsets come from GoldOrderLayout4.h, which gen_layout4_h.py writes from layout_v4.py.
 *
 * Each section has one writer. The EA writes market, orders, closed trades, candles and results; the hub writes
 * parameters, the order ring and the hub clock. Seqlocks guard the sections: the counter is odd while a writer is
 * busy. Rings: the producer writes a slot and moves head last; the consumer reads a slot and moves tail last.
 *
 * Build: build_v4.bat. The test build (GB4_TEST_BUILD) uses its own mapping name, so tests never touch a live block.
 */

#include <windows.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include "GoldOrderLayout4.h"

#if defined(GB4_TEST_BUILD)
#define G4_MAP_NAME L"Local\\GoldOrderBridgeV4Test"
#define G4_ORDER_EVENT L"Local\\GoldOrderBridgeV4TestOrderRung"
#define G4_STATE_EVENT L"Local\\GoldOrderBridgeV4TestStateRung"
#elif defined(GB4_BLOCK_B)
/* The second MetaTrader terminal's block (GB4_BLOCK_B): its own name, so two terminals never share a block. */
#define G4_MAP_NAME L"Local\\GoldOrderBridgeV4B"
#define G4_ORDER_EVENT L"Local\\GoldOrderBridgeV4BOrderRung"
#define G4_STATE_EVENT L"Local\\GoldOrderBridgeV4BStateRung"
#else
#define G4_MAP_NAME L"Local\\GoldOrderBridgeV4"
#define G4_ORDER_EVENT L"Local\\GoldOrderBridgeV4OrderRung"
#define G4_STATE_EVENT L"Local\\GoldOrderBridgeV4StateRung"
#endif

#define G4_SPIN_TRIES 1000

static HANDLE g_map = NULL;
static HANDLE g_order_event = NULL;
static HANDLE g_state_event = NULL;
static volatile uint8_t *g_view = NULL;

#define U32(off) (*(volatile uint32_t *)(g_view + (off)))
#define I64(off) (*(volatile int64_t *)(g_view + (off)))

static void fence(void) { MemoryBarrier(); }

static void putu(int off, uint32_t v) { U32(off) = v; }
static void puti(int off, int32_t v) { memcpy((void *)(g_view + off), &v, sizeof v); }
static void putq(int off, int64_t v) { memcpy((void *)(g_view + off), &v, sizeof v); }
static void putd(int off, double v) { memcpy((void *)(g_view + off), &v, sizeof v); }
static void putb(int off, uint8_t v) { g_view[off] = v; }
static double getd(int off) { double v; memcpy(&v, (const void *)(g_view + off), sizeof v); return v; }
static int64_t getq(int off) { int64_t v; memcpy(&v, (const void *)(g_view + off), sizeof v); return v; }
static uint32_t getu(int off) { return U32(off); }

/* Wide string (MQL5 string) to the block's ASCII field, zero-padded, at most n bytes. */
static void put_text(int off, const wchar_t *src, int n)
{
    int i;
    for (i = 0; i < n; i++) {
        uint8_t c = 0;
        if (src && src[i]) c = (uint8_t)(src[i] & 0x7F);
        g_view[off + i] = c;
        if (c == 0) {
            for (i = i + 1; i < n; i++) g_view[off + i] = 0;
            break;
        }
    }
}

static void seq_begin(int off)
{
    fence();
    InterlockedIncrement((volatile LONG *)(g_view + off));
    fence();
}

static void seq_end(int off)
{
    fence();
    InterlockedIncrement((volatile LONG *)(g_view + off));
    fence();
}

/* Every publish moves the header's state_epoch and rings the state event (for any waiter). */
static void publish_done(void)
{
    fence();
    InterlockedIncrement((volatile LONG *)(g_view + L4_SEC_HEADER + L4_HDR_STATE_EPOCH));
    fence();
    if (g_state_event) SetEvent(g_state_event);
}

static void write_default_params(void)
{
    static const double defaults[L4_PARAM_SLOTS] = {
        0.0,   /* trading_enabled: off until the operator turns it on */
        0.01,  /* volume (lots) */
        0.05,  /* max_volume (lots) */
        2.0,   /* max_open_trades */
        50.0,  /* max_daily_loss ($) */
        30.0,  /* slippage_points */
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    };
    int base = L4_SEC_PARAMS;
    seq_begin(base + L4_PAR_SEQ);
    memcpy((void *)(g_view + base + L4_PAR_VALUES), defaults, sizeof defaults);
    putu(base + L4_PAR_COUNT, L4_PARAM_SLOTS);
    putu(base + L4_PAR_VERSION, 1);
    seq_end(base + L4_PAR_SEQ);
}

/* Sets up a block that has never been used. The magic is written last: it marks the block as ready. */
static void init_block(void)
{
    write_default_params();
    putu(L4_SEC_HEADER + L4_HDR_LAYOUT, L4_LAYOUT);
    putu(L4_SEC_HEADER + L4_HDR_TOTAL_SIZE, L4_TOTAL_SIZE);
    putu(L4_SEC_HEADER + L4_HDR_ABI, L4_ABI);
    fence();
    putu(L4_SEC_HEADER + L4_HDR_MAGIC, L4_MAGIC);
    fence();
}

static void close_handles(void)
{
    if (g_view) UnmapViewOfFile((void *)g_view);
    g_view = NULL;
    if (g_order_event) CloseHandle(g_order_event);
    g_order_event = NULL;
    if (g_state_event) CloseHandle(g_state_event);
    g_state_event = NULL;
    if (g_map) CloseHandle(g_map);
    g_map = NULL;
}

/* ---- exports (names listed in GoldOrderBridge4.def) ---------------------------------------------------------- */

int __stdcall G4_Version(void)
{
    return L4_ABI;
}

int __stdcall G4_Open(void)
{
    if (g_view) return 1;
    g_map = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, L4_TOTAL_SIZE, G4_MAP_NAME);
    if (!g_map) return 0;
    g_view = (volatile uint8_t *)MapViewOfFile(g_map, FILE_MAP_ALL_ACCESS, 0, 0, L4_TOTAL_SIZE);
    if (!g_view) {
        close_handles();
        return 0;
    }
    g_order_event = CreateEventW(NULL, FALSE, FALSE, G4_ORDER_EVENT);   /* auto-reset */
    g_state_event = CreateEventW(NULL, FALSE, FALSE, G4_STATE_EVENT);   /* auto-reset */
    if (!g_order_event || !g_state_event) {
        close_handles();
        return 0;
    }
    if (U32(L4_SEC_HEADER + L4_HDR_MAGIC) != L4_MAGIC) init_block();
    return 1;
}

void __stdcall G4_Close(void)
{
    close_handles();
}

/* Copies the parameters into values[0..count-1]. Returns the parameter version, or -1 when not open or busy. */
int __stdcall G4_ReadParams(double *values, int count)
{
    int n, tries;
    if (!g_view || !values || count <= 0) return -1;
    n = count < L4_PARAM_SLOTS ? count : L4_PARAM_SLOTS;
    for (tries = 0; tries < G4_SPIN_TRIES; tries++) {
        uint32_t s1 = U32(L4_SEC_PARAMS + L4_PAR_SEQ);
        uint32_t version;
        if (s1 & 1u) continue;
        fence();
        version = U32(L4_SEC_PARAMS + L4_PAR_VERSION);
        memcpy(values, (const void *)(g_view + L4_SEC_PARAMS + L4_PAR_VALUES), (size_t)n * sizeof(double));
        fence();
        if (U32(L4_SEC_PARAMS + L4_PAR_SEQ) == s1) return (int)version;
    }
    return -1;
}

/* The EA's version and start time (UTC seconds), shown by the hub and the chart. */
int __stdcall G4_SetInfo(int version, long long started)
{
    if (!g_view) return 0;
    putu(L4_SEC_HEADER + L4_HDR_EA_VERSION, (uint32_t)version);
    putq(L4_SEC_HEADER + L4_HDR_EA_STARTED, (int64_t)started);
    return 1;
}

/* The EA's heartbeat: the hub can see the EA is running. */
int __stdcall G4_Heartbeat(void)
{
    if (!g_view) return 0;
    InterlockedIncrement((volatile LONG *)(g_view + L4_SEC_HEADER + L4_HDR_EA_HEARTBEAT));
    return 1;
}

/* Seconds since the hub last touched the block, or -1 if it never has. */
int __stdcall G4_HubAge(void)
{
    int64_t stamp, now;
    if (!g_view) return -1;
    stamp = I64(L4_SEC_HEADER + L4_HDR_HUB_TIME);
    if (stamp <= 0) return -1;
    now = (int64_t)time(NULL);
    return (int)(now - stamp);
}

/* Microseconds on the QueryPerformanceCounter clock; the hub's Python side uses the same clock. */
static double clock_us(void)
{
    LARGE_INTEGER freq, now;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&now);
    return (double)now.QuadPart * 1000000.0 / (double)freq.QuadPart;
}

double __stdcall G4_NowUs(void)
{
    return clock_us();
}

/* Waits up to ms for the hub to ring the order event. Returns 1 when rung. Optional: the EA may poll instead. */
int __stdcall G4_WaitOrder(int ms)
{
    if (!g_order_event) return 0;
    return WaitForSingleObject(g_order_event, (DWORD)(ms < 0 ? 0 : ms)) == WAIT_OBJECT_0 ? 1 : 0;
}

/* Takes the oldest order the hub queued. Returns 1 and fills the fields, or 0 when the ring is empty.
 * The order is taken (its slot freed) when this returns 1; the outcome comes back with G4_PostResult. */
int __stdcall G4_TakeOrder(int *id, int *kind, int *side, double *volume, double *stop, double *take,
                           long long *ticket, long long *created, double *written)
{
    int base = L4_SEC_ORDER_RING;
    uint32_t head, tail, slot;
    int off;
    if (!g_view || !id || !kind || !side || !volume || !stop || !take || !ticket || !created || !written) return 0;
    head = U32(base + L4_RGH_HEAD);
    tail = U32(base + L4_RGH_TAIL);
    if (head == tail) return 0;
    fence();
    slot = tail % L4_ORDER_SLOTS;
    off = base + L4_HEAD + (int)slot * L4_ORD_SIZE;
    *id = (int)getu(off + L4_ORD_ID);
    *kind = (int)getu(off + L4_ORD_KIND);
    *side = (int)getu(off + L4_ORD_SIDE);
    *volume = getd(off + L4_ORD_VOLUME);
    *stop = getd(off + L4_ORD_STOP_DISTANCE);
    *take = getd(off + L4_ORD_TAKE_DISTANCE);
    *ticket = getq(off + L4_ORD_TICKET);
    *created = getq(off + L4_ORD_CREATED);
    *written = getd(off + L4_ORD_WRITTEN_US);
    fence();
    putu(base + L4_RGH_TAIL, tail + 1);
    fence();
    if (g_state_event) SetEvent(g_state_event);   /* the hub wakes at once: the order is taken */
    return 1;
}

/* Posts one outcome for the hub. Returns 1 when posted, or 0 when the result ring is full (the EA keeps the
 * outcome and tries again on its next cycle; the overflow counter goes up). */
int __stdcall G4_PostResult(int id, int status, int code, int kind, long long ticket, double volume, double price,
                            double sl, double tp, double written, double read, double sent, double confirmed)
{
    int base = L4_SEC_RESULT_RING;
    uint32_t head, tail;
    int off;
    if (!g_view) return 0;
    head = U32(base + L4_RGH_HEAD);
    tail = U32(base + L4_RGH_TAIL);
    if (head - tail >= L4_RESULT_SLOTS) {
        putu(base + L4_RGH_OVERFLOW, U32(base + L4_RGH_OVERFLOW) + 1);
        return 0;
    }
    off = base + L4_HEAD + (int)(head % L4_RESULT_SLOTS) * L4_RES_SIZE;
    putu(off + L4_RES_ID, (uint32_t)id);
    putu(off + L4_RES_STATUS, (uint32_t)status);
    putu(off + L4_RES_CODE, (uint32_t)code);
    putu(off + L4_RES_KIND, (uint32_t)kind);
    putq(off + L4_RES_TICKET, (int64_t)ticket);
    putd(off + L4_RES_VOLUME, volume);
    putd(off + L4_RES_PRICE, price);
    putd(off + L4_RES_SL, sl);
    putd(off + L4_RES_TP, tp);
    putd(off + L4_RES_WRITTEN_US, written);
    putd(off + L4_RES_READ_US, read);
    putd(off + L4_RES_SENT_US, sent);
    putd(off + L4_RES_CONFIRMED_US, confirmed);
    putq(off + L4_RES_WHEN, (int64_t)time(NULL));
    fence();
    putu(base + L4_RGH_HEAD, head + 1);
    fence();
    if (g_state_event) SetEvent(g_state_event);   /* the hub wakes at once: an outcome is ready */
    return 1;
}

/* Market: one publish with the values in v (16 numbers, in the order below) and the two texts.
 *   0 bid  1 ask  2 tick_msc  3 server_time  4 gmt_time  5 server_offset_s  6 period_min  7 account
 *   8 demo (1 or 0)  9 ea_trading (1 or 0)  10 updated_us  11 bar_time  12 bar_open  13 bar_high
 *   14 bar_low  15 bar_close */
int __stdcall G4_PublishMarket(const wchar_t *symbol, const wchar_t *currency, const double *v)
{
    int base = L4_SEC_MARKET;
    if (!g_view || !v) return 0;
    seq_begin(base + L4_MKT_SEQ);
    put_text(base + L4_MKT_SYMBOL, symbol, L4_MKT_SYMBOL_BYTES);
    putd(base + L4_MKT_BID, v[0]);
    putd(base + L4_MKT_ASK, v[1]);
    putq(base + L4_MKT_TICK_MSC, (int64_t)v[2]);
    putq(base + L4_MKT_SERVER_TIME, (int64_t)v[3]);
    putq(base + L4_MKT_GMT_TIME, (int64_t)v[4]);
    puti(base + L4_MKT_SERVER_OFFSET_S, (int32_t)v[5]);
    puti(base + L4_MKT_PERIOD_MIN, (int32_t)v[6]);
    putq(base + L4_MKT_ACCOUNT, (int64_t)v[7]);
    putb(base + L4_MKT_DEMO, v[8] >= 0.5 ? 1 : 0);
    putb(base + L4_MKT_EA_TRADING, v[9] >= 0.5 ? 1 : 0);
    put_text(base + L4_MKT_CURRENCY, currency, L4_MKT_CURRENCY_BYTES);
    putd(base + L4_MKT_UPDATED_US, v[10]);
    putq(base + L4_MKT_BAR_TIME, (int64_t)v[11]);
    putd(base + L4_MKT_BAR_OPEN, v[12]);
    putd(base + L4_MKT_BAR_HIGH, v[13]);
    putd(base + L4_MKT_BAR_LOW, v[14]);
    putd(base + L4_MKT_BAR_CLOSE, v[15]);
    seq_end(base + L4_MKT_SEQ);
    publish_done();
    return 1;
}

/* Open orders of this EA. Call OrdersBegin, one OrderRow per position (f: ticket, side 1/2, volume, open_time,
 * open_price, sl, tp, profit), then OrdersEnd with the count. */
int __stdcall G4_OrdersBegin(void)
{
    if (!g_view) return 0;
    seq_begin(L4_SEC_ORDERS + L4_ARH_SEQ);
    return 1;
}

int __stdcall G4_OrderRow(int index, const double *f, const wchar_t *comment)
{
    int off;
    if (!g_view || !f || index < 0 || index >= L4_MAX_OPEN) return 0;
    off = L4_SEC_ORDERS + L4_HEAD + index * L4_OPN_SIZE;
    putq(off + L4_OPN_TICKET, (int64_t)f[0]);
    putu(off + L4_OPN_SIDE, (uint32_t)f[1]);
    putd(off + L4_OPN_VOLUME, f[2]);
    putq(off + L4_OPN_OPEN_TIME, (int64_t)f[3]);
    putd(off + L4_OPN_OPEN_PRICE, f[4]);
    putd(off + L4_OPN_SL, f[5]);
    putd(off + L4_OPN_TP, f[6]);
    putd(off + L4_OPN_PROFIT, f[7]);
    put_text(off + L4_OPN_COMMENT, comment, L4_OPN_COMMENT_BYTES);
    return 1;
}

int __stdcall G4_OrdersEnd(int count)
{
    if (!g_view) return 0;
    if (count < 0) count = 0;
    if (count > L4_MAX_OPEN) count = L4_MAX_OPEN;
    putu(L4_SEC_ORDERS + L4_ARH_COUNT, (uint32_t)count);
    putu(L4_SEC_ORDERS + L4_ARH_CAPACITY, L4_MAX_OPEN);
    putu(L4_SEC_ORDERS + L4_ARH_RECORD_SIZE, L4_OPN_SIZE);
    putd(L4_SEC_ORDERS + L4_ARH_UPDATED_US, clock_us());
    seq_end(L4_SEC_ORDERS + L4_ARH_SEQ);
    publish_done();
    return 1;
}

/* Closed trades of this EA, newest first. f: ticket, side, volume, open_time, open_price, sl, tp, close_time,
 * close_price, profit. */
int __stdcall G4_ClosedBegin(void)
{
    if (!g_view) return 0;
    seq_begin(L4_SEC_CLOSED + L4_ARH_SEQ);
    return 1;
}

int __stdcall G4_ClosedRow(int index, const double *f, const wchar_t *comment)
{
    int off;
    if (!g_view || !f || index < 0 || index >= L4_MAX_CLOSED) return 0;
    off = L4_SEC_CLOSED + L4_HEAD + index * L4_CLS_SIZE;
    putq(off + L4_CLS_TICKET, (int64_t)f[0]);
    putu(off + L4_CLS_SIDE, (uint32_t)f[1]);
    putd(off + L4_CLS_VOLUME, f[2]);
    putq(off + L4_CLS_OPEN_TIME, (int64_t)f[3]);
    putd(off + L4_CLS_OPEN_PRICE, f[4]);
    putd(off + L4_CLS_SL, f[5]);
    putd(off + L4_CLS_TP, f[6]);
    putq(off + L4_CLS_CLOSE_TIME, (int64_t)f[7]);
    putd(off + L4_CLS_CLOSE_PRICE, f[8]);
    putd(off + L4_CLS_PROFIT, f[9]);
    put_text(off + L4_CLS_COMMENT, comment, L4_CLS_COMMENT_BYTES);
    return 1;
}

int __stdcall G4_ClosedEnd(int count)
{
    if (!g_view) return 0;
    if (count < 0) count = 0;
    if (count > L4_MAX_CLOSED) count = L4_MAX_CLOSED;
    putu(L4_SEC_CLOSED + L4_ARH_COUNT, (uint32_t)count);
    putu(L4_SEC_CLOSED + L4_ARH_CAPACITY, L4_MAX_CLOSED);
    putu(L4_SEC_CLOSED + L4_ARH_RECORD_SIZE, L4_CLS_SIZE);
    putd(L4_SEC_CLOSED + L4_ARH_UPDATED_US, clock_us());
    seq_end(L4_SEC_CLOSED + L4_ARH_SEQ);
    publish_done();
    return 1;
}

/* Closed candles of the chart's period, oldest first. f: time, open, high, low, close. */
int __stdcall G4_BarsBegin(int period_min)
{
    if (!g_view) return 0;
    seq_begin(L4_SEC_BARS + L4_BRH_SEQ);
    putu(L4_SEC_BARS + L4_BRH_PERIOD_MIN, (uint32_t)period_min);
    return 1;
}

int __stdcall G4_BarRow(int index, const double *f)
{
    int off;
    if (!g_view || !f || index < 0 || index >= L4_MAX_BARS) return 0;
    off = L4_SEC_BARS + L4_HEAD + index * L4_BAR_SIZE;
    putq(off + L4_BAR_TIME, (int64_t)f[0]);
    putd(off + L4_BAR_OPEN, f[1]);
    putd(off + L4_BAR_HIGH, f[2]);
    putd(off + L4_BAR_LOW, f[3]);
    putd(off + L4_BAR_CLOSE, f[4]);
    return 1;
}

int __stdcall G4_BarsEnd(int count, long long last_bar_time)
{
    if (!g_view) return 0;
    if (count < 0) count = 0;
    if (count > L4_MAX_BARS) count = L4_MAX_BARS;
    putu(L4_SEC_BARS + L4_BRH_COUNT, (uint32_t)count);
    putu(L4_SEC_BARS + L4_BRH_CAPACITY, L4_MAX_BARS);
    putq(L4_SEC_BARS + L4_BRH_LAST_BAR_TIME, (int64_t)last_bar_time);
    putd(L4_SEC_BARS + L4_BRH_UPDATED_US, clock_us());
    seq_end(L4_SEC_BARS + L4_BRH_SEQ);
    publish_done();
    return 1;
}
