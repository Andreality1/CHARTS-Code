/*
 * GoldOrderBridge.c  (ABI version 3)
 *
 * Shared-memory bridge between the hub (Python, 64-bit) and the MT4 EA (MQL4, 32-bit).
 * MT4 loads DLLs as 32-bit __stdcall, so the MT4 build is 32-bit (build.bat).
 * A build with GB_TEST_BUILD uses a different mapping name, so tests never touch live parameters.
 *
 * Layout (little endian, byte offsets). bridge.py must match.
 *   0    magic u32            4    layout u32
 *   8    param_seq u32        12   param_version u32     16  param_count u32
 *   20   signal_seq u32       28   ack u32 (signal id the EA has handled)
 *   32   heartbeat u32 (EA)   36   result_seq u32
 *   40   param_time i64       48   hub_time i64 (hub clock, unix seconds)
 *   64   parameters: 16 f64
 *   256  signal: id u32, side u32 (1 buy, 2 sell), volume f64, stop f64, target f64,
 *                created i64 (unix seconds), written f64 (hub clock, microseconds)
 *   512  result: id u32, status u32, ticket i32, code i32, price f64, stop f64, target f64,
 *                volume f64, written f64, read f64, sent f64, confirmed f64, when i64
 *        (all times in the result are microseconds on the QueryPerformanceCounter clock,
 *         except when, which is unix seconds)
 *
 * Seqlock: a writer makes its counter odd while writing and even when done.
 * Readers retry on an odd counter, or a counter that changed during the read.
 *
 * Trigger: after the hub writes a signal it rings an auto-reset Windows event (GB_EVENT_NAME).
 * The EA sleeps in GB_WaitSignal until the event is rung, so it takes the order at once.
 */

#include <windows.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

#define GB_ABI_VERSION 3
#define GB_MAGIC 0x52424F47u   /* "GOBR" */
#define GB_MAP_SIZE 4096
#define GB_PARAM_SLOTS 16
#define GB_SPIN_TRIES 1000

#ifdef GB_TEST_BUILD
#define GB_MAP_NAME L"Local\\GoldOrderBridgeTest"
#define GB_EVENT_NAME L"Local\\GoldOrderBridgeTestSignal"
#elif defined(GB_MT5_BUILD)
#define GB_MAP_NAME L"Local\\GoldOrderBridgeMT5"
#define GB_EVENT_NAME L"Local\\GoldOrderBridgeMT5Signal"
#else
#define GB_MAP_NAME L"Local\\GoldOrderBridge"
#define GB_EVENT_NAME L"Local\\GoldOrderBridgeSignal"
#endif

/* Header */
#define OFF_MAGIC        0
#define OFF_LAYOUT       4
#define OFF_PARAM_SEQ    8
#define OFF_PARAM_VER    12
#define OFF_PARAM_COUNT  16
#define OFF_SIGNAL_SEQ   20
#define OFF_ACK          28
#define OFF_HEARTBEAT    32
#define OFF_RESULT_SEQ   36
#define OFF_PARAM_TIME   40
#define OFF_HUB_TIME     48
/* Parameters */
#define OFF_PARAMS       64
/* Signal slot */
#define OFF_SIGNAL       256
#define SIG_ID           0
#define SIG_SIDE         4
#define SIG_VOLUME       8
#define SIG_SL           16
#define SIG_TP           24
#define SIG_CREATED      32
#define SIG_WRITTEN      40
/* Result slot */
#define OFF_RESULT       512
#define RES_ID           0
#define RES_STATUS       4
#define RES_TICKET       8
#define RES_CODE         12
#define RES_PRICE        16
#define RES_SL           24
#define RES_TP           32
#define RES_VOLUME       40
#define RES_WRITTEN      48
#define RES_READ         56
#define RES_SENT         64
#define RES_CONFIRMED    72
#define RES_WHEN         80

static HANDLE g_map = NULL;
static HANDLE g_event = NULL;
static volatile uint8_t *g_view = NULL;

static volatile uint32_t *u32(int off) { return (volatile uint32_t *)(g_view + off); }
static void put_bytes(int off, const void *src, size_t n) { memcpy((void *)(g_view + off), src, n); }
static void get_bytes(void *dst, int off, size_t n) { memcpy(dst, (const void *)(g_view + off), n); }

static void seq_begin(int off)
{
    MemoryBarrier();
    InterlockedIncrement((volatile LONG *)(g_view + off));
    MemoryBarrier();
}

static void seq_end(int off)
{
    MemoryBarrier();
    InterlockedIncrement((volatile LONG *)(g_view + off));
    MemoryBarrier();
}

/* Defaults match bridge.py. Trading starts OFF. */
static void write_defaults(void)
{
    double d[GB_PARAM_SLOTS];
    memset(d, 0, sizeof d);
    d[0] = 0.0;    /* trading_enabled: off until the operator turns it on */
    d[1] = 0.01;   /* volume (lots) */
    d[2] = 0.05;   /* max_volume (lots) */
    d[3] = 2.0;    /* max_open_trades */
    d[4] = 50.0;   /* max_daily_loss ($) */
    d[5] = 30.0;   /* slippage_points */

    seq_begin(OFF_PARAM_SEQ);
    put_bytes(OFF_PARAMS, d, sizeof d);
    *u32(OFF_PARAM_COUNT) = GB_PARAM_SLOTS;
    *u32(OFF_PARAM_VER) = 1;
    seq_end(OFF_PARAM_SEQ);
}

/* Writes defaults only when the block has never been set up. */
static void init_if_empty(void)
{
    if (*u32(OFF_MAGIC) == GB_MAGIC) return;
    write_defaults();
    *u32(OFF_LAYOUT) = 2;
    *u32(OFF_ACK) = 0;
    MemoryBarrier();
    *u32(OFF_MAGIC) = GB_MAGIC;   /* last: marks the block as ready */
    MemoryBarrier();
}

/* ---- exported functions (names listed in GoldOrderBridge.def) ---- */

int __stdcall GB_Version(void)
{
    return GB_ABI_VERSION;
}

int __stdcall GB_Open(void)
{
    if (g_view) return 1;
    g_map = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, GB_MAP_SIZE, GB_MAP_NAME);
    if (!g_map) return 0;
    g_view = (volatile uint8_t *)MapViewOfFile(g_map, FILE_MAP_ALL_ACCESS, 0, 0, GB_MAP_SIZE);
    if (!g_view) {
        CloseHandle(g_map);
        g_map = NULL;
        return 0;
    }
    g_event = CreateEventW(NULL, FALSE, FALSE, GB_EVENT_NAME);   /* auto-reset, starts not rung */
    if (!g_event) {
        UnmapViewOfFile((void *)g_view);
        g_view = NULL;
        CloseHandle(g_map);
        g_map = NULL;
        return 0;
    }
    init_if_empty();
    return 1;
}

void __stdcall GB_Close(void)
{
    if (g_view) UnmapViewOfFile((void *)g_view);
    g_view = NULL;
    if (g_event) CloseHandle(g_event);
    g_event = NULL;
    if (g_map) CloseHandle(g_map);
    g_map = NULL;
}

/* Copies the parameter block into values[0..count-1]. Returns the parameter version, or -1. */
int __stdcall GB_ReadParams(double *values, int count)
{
    int n, tries;
    if (!g_view || !values || count <= 0) return -1;
    n = count < GB_PARAM_SLOTS ? count : GB_PARAM_SLOTS;
    for (tries = 0; tries < GB_SPIN_TRIES; tries++) {
        uint32_t s1 = *u32(OFF_PARAM_SEQ);
        uint32_t version;
        if (s1 & 1u) continue;
        MemoryBarrier();
        version = *u32(OFF_PARAM_VER);
        get_bytes(values, OFF_PARAMS, n * sizeof(double));
        MemoryBarrier();
        if (*u32(OFF_PARAM_SEQ) == s1) return (int)version;
    }
    return -1;
}

/* Reads the signal slot. Returns 1 when it holds a signal that has not been acknowledged yet.
 * Returns 0 for no new signal, or when the block is being written (try again at the next wake-up). */
int __stdcall GB_ReadSignal(int *id, int *side, double *volume, double *sl, double *tp,
                            int *created, double *written)
{
    int tries;
    if (!g_view || !id || !side || !volume || !sl || !tp || !created || !written) return 0;
    for (tries = 0; tries < GB_SPIN_TRIES; tries++) {
        uint32_t s1 = *u32(OFF_SIGNAL_SEQ);
        uint32_t sid, sside, ack;
        int64_t made;
        double v, s, t, w;
        if (s1 & 1u) continue;
        MemoryBarrier();
        sid = *u32(OFF_SIGNAL + SIG_ID);
        sside = *u32(OFF_SIGNAL + SIG_SIDE);
        get_bytes(&v, OFF_SIGNAL + SIG_VOLUME, sizeof v);
        get_bytes(&s, OFF_SIGNAL + SIG_SL, sizeof s);
        get_bytes(&t, OFF_SIGNAL + SIG_TP, sizeof t);
        get_bytes(&made, OFF_SIGNAL + SIG_CREATED, sizeof made);
        get_bytes(&w, OFF_SIGNAL + SIG_WRITTEN, sizeof w);
        MemoryBarrier();
        if (*u32(OFF_SIGNAL_SEQ) != s1) continue;
        *id = (int)sid;
        *side = (int)sside;
        *volume = v;
        *sl = s;
        *tp = t;
        *created = (int)made;
        *written = w;
        ack = *u32(OFF_ACK);
        return (sid != 0 && (sside == 1u || sside == 2u) && sid != ack) ? 1 : 0;
    }
    return 0;
}

/* The EA calls this from its timer to sleep until the hub rings the signal event, or until timeout_ms has
 * passed. Returns 1 when the hub rang (a new signal may be waiting), 0 on timeout or when the block is not
 * open. The event is auto-reset: a ring made while nobody waits is kept for the next wait. */
int __stdcall GB_WaitSignal(int timeout_ms)
{
    DWORD wait;
    if (!g_event) return 0;
    if (timeout_ms < 0) timeout_ms = 0;
    wait = WaitForSingleObject(g_event, (DWORD)timeout_ms);
    return (wait == WAIT_OBJECT_0) ? 1 : 0;
}

/* The EA calls this once a signal has a final outcome, so it is never handled twice. */
int __stdcall GB_Ack(int id)
{
    if (!g_view) return 0;
    MemoryBarrier();
    *u32(OFF_ACK) = (uint32_t)id;
    MemoryBarrier();
    return 1;
}

/* The EA calls this on each timer tick, so the hub can see it is alive. */
void __stdcall GB_Heartbeat(void)
{
    if (g_view) InterlockedIncrement((volatile LONG *)(g_view + OFF_HEARTBEAT));
}

/* Seconds since the hub last touched the block, or -1 if it never has.
 * The EA refuses signals when this is missing or too old, so a stopped hub cannot leave trading on. */
int __stdcall GB_HubAge(void)
{
    int64_t stamp, now;
    if (!g_view) return -1;
    get_bytes(&stamp, OFF_HUB_TIME, sizeof stamp);
    if (stamp <= 0) return -1;
    now = (int64_t)time(NULL);
    return (int)(now - stamp);
}

/* Current time in microseconds on the QueryPerformanceCounter clock.
 * The hub uses the same clock, so the EA's timings and the hub's can be compared. */
double __stdcall GB_NowUs(void)
{
    LARGE_INTEGER freq, now;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&now);
    return (double)now.QuadPart * 1000000.0 / (double)freq.QuadPart;
}

/* The EA posts the outcome of a signal here, then acknowledges it. The hub reads it back.
 * status: 1 placed and confirmed, 2 refused, 3 broker error, 4 placed but mismatch. */
int __stdcall GB_PostResult(int id, int status, int ticket, int code, double price, double sl, double tp,
                            double volume, double written, double read, double sent, double confirmed)
{
    int64_t when;
    if (!g_view) return 0;
    when = (int64_t)time(NULL);
    seq_begin(OFF_RESULT_SEQ);
    *u32(OFF_RESULT + RES_ID) = (uint32_t)id;
    *u32(OFF_RESULT + RES_STATUS) = (uint32_t)status;
    *u32(OFF_RESULT + RES_TICKET) = (uint32_t)ticket;
    *u32(OFF_RESULT + RES_CODE) = (uint32_t)code;
    put_bytes(OFF_RESULT + RES_PRICE, &price, sizeof price);
    put_bytes(OFF_RESULT + RES_SL, &sl, sizeof sl);
    put_bytes(OFF_RESULT + RES_TP, &tp, sizeof tp);
    put_bytes(OFF_RESULT + RES_VOLUME, &volume, sizeof volume);
    put_bytes(OFF_RESULT + RES_WRITTEN, &written, sizeof written);
    put_bytes(OFF_RESULT + RES_READ, &read, sizeof read);
    put_bytes(OFF_RESULT + RES_SENT, &sent, sizeof sent);
    put_bytes(OFF_RESULT + RES_CONFIRMED, &confirmed, sizeof confirmed);
    put_bytes(OFF_RESULT + RES_WHEN, &when, sizeof when);
    seq_end(OFF_RESULT_SEQ);
    return 1;
}
