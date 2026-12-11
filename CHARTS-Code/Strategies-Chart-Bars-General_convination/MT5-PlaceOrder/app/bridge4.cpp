#include "bridge4.h"

#include <cstring>
#include <ctime>

namespace g4 {
namespace {

constexpr size_t kSeqTries = 1000;
constexpr size_t kRequestsKept = 1000;

// Reads and writes one field of the block. The block is shared memory: each access is a plain copy.
template <class T>
T get(const uint8_t* base, size_t off) {
    T value;
    std::memcpy(&value, base + off, sizeof value);
    return value;
}

template <class T>
void put(uint8_t* base, size_t off, T value) {
    std::memcpy(base + off, &value, sizeof value);
}

// A text field: bytes up to the first zero.
std::string text(const uint8_t* p, size_t bytes) {
    size_t n = 0;
    while (n < bytes && p[n] != 0) ++n;
    return std::string(reinterpret_cast<const char*>(p), n);
}

// Runs reader() between two equal, even reads of a section's counter: the seqlock read. False when the writer never
// left the section alone within kSeqTries.
template <class F>
bool read_sequenced(const uint8_t* base, size_t seq, F&& reader) {
    for (size_t i = 0; i < kSeqTries; ++i) {
        MemoryBarrier();
        const uint32_t s1 = get<uint32_t>(base, seq);
        if (s1 & 1u) continue;
        reader();
        MemoryBarrier();
        if (get<uint32_t>(base, seq) == s1) return true;
    }
    return false;
}

// The writer's side of the counter: odd while a section is being written.
void begin_write(uint8_t* base, size_t seq) {
    put<uint32_t>(base, seq, get<uint32_t>(base, seq) + 1);
    MemoryBarrier();
}

void end_write(uint8_t* base, size_t seq) {
    MemoryBarrier();
    put<uint32_t>(base, seq, get<uint32_t>(base, seq) + 1);
}

// The hub's clock on the same scale as the DLL's stamps (QueryPerformanceCounter, in microseconds).
double now_us() {
    static const double per_second = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return static_cast<double>(f.QuadPart);
    }();
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return static_cast<double>(c.QuadPart) * 1e6 / per_second;
}

}  // namespace

Bridge::~Bridge() {
    if (order_event_) CloseHandle(order_event_);
    if (base_) UnmapViewOfFile(base_);
    if (mapping_) CloseHandle(mapping_);
}

bool Bridge::open(const std::wstring& name) {
    name_ = name;
    mapping_ = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, L4_TOTAL_SIZE, name.c_str());
    if (!mapping_) return false;
    base_ = static_cast<uint8_t*>(MapViewOfFile(mapping_, FILE_MAP_ALL_ACCESS, 0, 0, L4_TOTAL_SIZE));
    if (!base_) return false;
    // A writer that died mid-write leaves a counter odd: make it even again, as bridge4.py does.
    const size_t sections[] = {L4_SEC_PARAMS, L4_SEC_MARKET, L4_SEC_ORDERS, L4_SEC_CLOSED, L4_SEC_BARS};
    for (size_t sec : sections) {
        const uint32_t seq = get<uint32_t>(base_, sec);
        if (seq & 1u) put<uint32_t>(base_, sec, seq + 1);
    }
    if (get<uint32_t>(base_, L4_HDR_MAGIC) != L4_MAGIC) write_defaults();
    // Order ids keep counting up across restarts, as in bridge4.py.
    last_sid_ = (static_cast<uint32_t>(std::time(nullptr)) % 100000u) * 100u;
    return layout_ok();
}

bool Bridge::layout_ok() const {
    return base_ && get<uint32_t>(base_, L4_HDR_MAGIC) == L4_MAGIC && get<uint32_t>(base_, L4_HDR_LAYOUT) == L4_LAYOUT;
}

void Bridge::write_defaults() {
    // The values bridge4.py starts with: nothing runs until a mark is switched on.
    static const double defaults[P_NAMES] = {0.0, 0.01, 0.05, 2.0, 50.0, 30.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0};
    store_params(defaults, 1);
    put<uint32_t>(base_, L4_HDR_LAYOUT, L4_LAYOUT);
    put<uint32_t>(base_, L4_HDR_TOTAL_SIZE, L4_TOTAL_SIZE);
    put<uint32_t>(base_, L4_HDR_ABI, L4_ABI);
    put<uint32_t>(base_, L4_HDR_MAGIC, L4_MAGIC);   // last: marks the block as ready
}

// ---- parameters -----------------------------------------------------------------------------------------------------

void Bridge::store_params(const double* values, uint32_t version) {
    const size_t seq = L4_SEC_PARAMS + L4_PAR_SEQ;
    begin_write(base_, seq);
    for (int i = 0; i < L4_PARAM_SLOTS; ++i) {
        put<double>(base_, L4_SEC_PARAMS + L4_PAR_VALUES + static_cast<size_t>(i) * 8,
                    i < P_NAMES ? values[i] : 0.0);
    }
    put<uint32_t>(base_, L4_SEC_PARAMS + L4_PAR_COUNT, L4_PARAM_SLOTS);
    put<uint32_t>(base_, L4_SEC_PARAMS + L4_PAR_VERSION, version);
    end_write(base_, seq);
}

Params Bridge::read_params() const {
    Params out;
    read_sequenced(base_, L4_SEC_PARAMS + L4_PAR_SEQ, [&] {
        out.version = get<uint32_t>(base_, L4_SEC_PARAMS + L4_PAR_VERSION);
        for (int i = 0; i < L4_PARAM_SLOTS; ++i) {
            out.values[i] = get<double>(base_, L4_SEC_PARAMS + L4_PAR_VALUES + static_cast<size_t>(i) * 8);
        }
    });
    return out;
}

// ---- the EA's sections (read only here) ---------------------------------------------------------------------------

Market Bridge::read_market() const {
    Market m;
    const size_t b = L4_SEC_MARKET;
    read_sequenced(base_, b + L4_MKT_SEQ, [&] {
        m.symbol = text(base_ + b + L4_MKT_SYMBOL, L4_MKT_SYMBOL_BYTES);
        m.bid = get<double>(base_, b + L4_MKT_BID);
        m.ask = get<double>(base_, b + L4_MKT_ASK);
        m.tick_msc = get<int64_t>(base_, b + L4_MKT_TICK_MSC);
        m.server_time = get<int64_t>(base_, b + L4_MKT_SERVER_TIME);
        m.gmt_time = get<int64_t>(base_, b + L4_MKT_GMT_TIME);
        m.server_offset_s = get<int32_t>(base_, b + L4_MKT_SERVER_OFFSET_S);
        m.period_min = get<int32_t>(base_, b + L4_MKT_PERIOD_MIN);
        m.account = get<int64_t>(base_, b + L4_MKT_ACCOUNT);
        m.demo = get<uint8_t>(base_, b + L4_MKT_DEMO) != 0;
        m.ea_trading = get<uint8_t>(base_, b + L4_MKT_EA_TRADING) != 0;
        m.currency = text(base_ + b + L4_MKT_CURRENCY, L4_MKT_CURRENCY_BYTES);
        m.updated_us = get<double>(base_, b + L4_MKT_UPDATED_US);
        m.bar_time = get<int64_t>(base_, b + L4_MKT_BAR_TIME);
        m.bar_open = get<double>(base_, b + L4_MKT_BAR_OPEN);
        m.bar_high = get<double>(base_, b + L4_MKT_BAR_HIGH);
        m.bar_low = get<double>(base_, b + L4_MKT_BAR_LOW);
        m.bar_close = get<double>(base_, b + L4_MKT_BAR_CLOSE);
    });
    m.ea_heartbeat = get<uint32_t>(base_, L4_HDR_EA_HEARTBEAT);
    m.ea_version = get<uint32_t>(base_, L4_HDR_EA_VERSION);
    m.ea_started = get<int64_t>(base_, L4_HDR_EA_STARTED);
    m.state_epoch = get<uint32_t>(base_, L4_HDR_STATE_EPOCH);
    return m;
}

std::vector<OpenTrade> Bridge::read_open() const {
    std::vector<OpenTrade> out;
    const size_t b = L4_SEC_ORDERS;
    read_sequenced(base_, b + L4_ARH_SEQ, [&] {
        out.clear();
        uint32_t count = get<uint32_t>(base_, b + L4_ARH_COUNT);
        if (count > L4_MAX_OPEN) count = L4_MAX_OPEN;
        for (uint32_t i = 0; i < count; ++i) {
            const size_t r = b + L4_HEAD + static_cast<size_t>(i) * L4_OPN_SIZE;
            OpenTrade t;
            t.ticket = get<int64_t>(base_, r + L4_OPN_TICKET);
            t.side = get<uint32_t>(base_, r + L4_OPN_SIDE);
            t.volume = get<double>(base_, r + L4_OPN_VOLUME);
            t.open_time = get<int64_t>(base_, r + L4_OPN_OPEN_TIME);
            t.open_price = get<double>(base_, r + L4_OPN_OPEN_PRICE);
            t.sl = get<double>(base_, r + L4_OPN_SL);
            t.tp = get<double>(base_, r + L4_OPN_TP);
            t.profit = get<double>(base_, r + L4_OPN_PROFIT);
            t.comment = text(base_ + r + L4_OPN_COMMENT, L4_OPN_COMMENT_BYTES);
            out.push_back(t);
        }
    });
    return out;
}

std::vector<ClosedTrade> Bridge::read_closed() const {
    std::vector<ClosedTrade> out;
    const size_t b = L4_SEC_CLOSED;
    read_sequenced(base_, b + L4_ARH_SEQ, [&] {
        out.clear();
        uint32_t count = get<uint32_t>(base_, b + L4_ARH_COUNT);
        if (count > L4_MAX_CLOSED) count = L4_MAX_CLOSED;
        for (uint32_t i = 0; i < count; ++i) {
            const size_t r = b + L4_HEAD + static_cast<size_t>(i) * L4_CLS_SIZE;
            ClosedTrade t;
            t.ticket = get<int64_t>(base_, r + L4_CLS_TICKET);
            t.side = get<uint32_t>(base_, r + L4_CLS_SIDE);
            t.volume = get<double>(base_, r + L4_CLS_VOLUME);
            t.open_time = get<int64_t>(base_, r + L4_CLS_OPEN_TIME);
            t.open_price = get<double>(base_, r + L4_CLS_OPEN_PRICE);
            t.sl = get<double>(base_, r + L4_CLS_SL);
            t.tp = get<double>(base_, r + L4_CLS_TP);
            t.close_time = get<int64_t>(base_, r + L4_CLS_CLOSE_TIME);
            t.close_price = get<double>(base_, r + L4_CLS_CLOSE_PRICE);
            t.profit = get<double>(base_, r + L4_CLS_PROFIT);
            t.comment = text(base_ + r + L4_CLS_COMMENT, L4_CLS_COMMENT_BYTES);
            out.push_back(t);
        }
    });
    return out;
}

// ---- orders: the hub writes the order ring, the EA takes from it ------------------------------------------------

bool Bridge::signal_pending() const {
    return get<uint32_t>(base_, L4_SEC_ORDER_RING + L4_RGH_HEAD) != get<uint32_t>(base_, L4_SEC_ORDER_RING + L4_RGH_TAIL);
}

uint32_t Bridge::write_order(uint32_t side, double volume, double sl, double tp) {
    const size_t ring = L4_SEC_ORDER_RING;
    const uint32_t head = get<uint32_t>(base_, ring + L4_RGH_HEAD);
    const uint32_t tail = get<uint32_t>(base_, ring + L4_RGH_TAIL);
    if (head - tail >= L4_ORDER_SLOTS) {
        put<uint32_t>(base_, ring + L4_RGH_OVERFLOW, get<uint32_t>(base_, ring + L4_RGH_OVERFLOW) + 1);
        return 0;
    }
    uint32_t sid = last_sid_ + 1;
    if (sid > 0xFFFFFFFEu) sid = 1;
    last_sid_ = sid;
    const bool close = volume == 0.0;
    requests_[sid] = Request{side, volume, close ? 0.0 : sl, close ? 0.0 : tp, !close};
    if (requests_.size() > kRequestsKept) requests_.erase(requests_.begin());

    const size_t slot = ring + L4_HEAD + (head % L4_ORDER_SLOTS) * L4_ORD_SIZE;
    put<uint32_t>(base_, slot + L4_ORD_ID, sid);
    put<uint32_t>(base_, slot + L4_ORD_KIND, close ? kKindClose : kKindOpen);
    put<uint32_t>(base_, slot + L4_ORD_SIDE, side);
    put<double>(base_, slot + L4_ORD_VOLUME, volume);
    put<double>(base_, slot + L4_ORD_STOP_DISTANCE, close ? 0.0 : sl);
    put<double>(base_, slot + L4_ORD_TAKE_DISTANCE, close ? 0.0 : tp);
    put<int64_t>(base_, slot + L4_ORD_TICKET, close ? static_cast<int64_t>(sl) : 0);
    put<int64_t>(base_, slot + L4_ORD_CREATED, static_cast<int64_t>(std::time(nullptr)));
    put<double>(base_, slot + L4_ORD_WRITTEN_US, now_us());
    MemoryBarrier();                                    // the slot is complete before the EA can see it
    put<uint32_t>(base_, ring + L4_RGH_HEAD, head + 1);
    ring_order_event();                                 // wakes an EA that waits on the event
    return sid;
}

void Bridge::ring_order_event() {
    if (!order_event_) order_event_ = OpenEventW(EVENT_MODIFY_STATE, FALSE, (name_ + L"OrderRung").c_str());
    if (order_event_) SetEvent(order_event_);
}

// ---- results: the EA posts them, the hub drains them -----------------------------------------------------------

std::vector<Result> Bridge::drain_results() {
    std::vector<Result> out;
    const size_t ring = L4_SEC_RESULT_RING;
    uint32_t head = get<uint32_t>(base_, ring + L4_RGH_HEAD);
    uint32_t tail = get<uint32_t>(base_, ring + L4_RGH_TAIL);
    while (head != tail && out.size() < L4_RESULT_SLOTS) {
        const size_t slot = ring + L4_HEAD + (tail % L4_RESULT_SLOTS) * L4_RES_SIZE;
        Result r;
        r.id = get<uint32_t>(base_, slot + L4_RES_ID);
        r.status = get<uint32_t>(base_, slot + L4_RES_STATUS);
        r.code = get<uint32_t>(base_, slot + L4_RES_CODE);
        r.kind = get<uint32_t>(base_, slot + L4_RES_KIND);
        r.ticket = get<int64_t>(base_, slot + L4_RES_TICKET);
        r.volume = get<double>(base_, slot + L4_RES_VOLUME);
        r.price = get<double>(base_, slot + L4_RES_PRICE);
        r.sl = get<double>(base_, slot + L4_RES_SL);
        r.tp = get<double>(base_, slot + L4_RES_TP);
        r.written_us = get<double>(base_, slot + L4_RES_WRITTEN_US);
        r.read_us = get<double>(base_, slot + L4_RES_READ_US);
        r.sent_us = get<double>(base_, slot + L4_RES_SENT_US);
        r.confirmed_us = get<double>(base_, slot + L4_RES_CONFIRMED_US);
        r.when = get<int64_t>(base_, slot + L4_RES_WHEN);
        const auto asked = requests_.find(r.id);
        if (asked != requests_.end()) {
            r.has_request = true;
            r.side = asked->second.side;
            r.requested_volume = asked->second.volume;
            r.requested_stop = asked->second.stop;
            r.requested_take = asked->second.take;
            r.requested_levels = asked->second.levels;
            requests_.erase(asked);
        }
        out.push_back(r);
        ++tail;
        MemoryBarrier();
        put<uint32_t>(base_, ring + L4_RGH_TAIL, tail);
    }
    return out;
}

// ---- hub liveness ----------------------------------------------------------------------------------------------

void Bridge::touch_hub() {
    put<int64_t>(base_, L4_HDR_HUB_TIME, static_cast<int64_t>(std::time(nullptr)));
    put<uint32_t>(base_, L4_HDR_HUB_HEARTBEAT, get<uint32_t>(base_, L4_HDR_HUB_HEARTBEAT) + 1);
}

int64_t Bridge::hub_age_seconds() const {
    const int64_t stamp = get<int64_t>(base_, L4_HDR_HUB_TIME);
    if (stamp <= 0) return -1;
    return static_cast<int64_t>(std::time(nullptr)) - stamp;
}

}  // namespace g4
