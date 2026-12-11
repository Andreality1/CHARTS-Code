#pragma once
// The hub's side of the layout-4 shared block (SHARED-MEMORY-NATIVE.md). The offsets are NativeOrderLayout.h, the file the
// EA's DLL (NativeOrderBridge.c) is built from, so the two sides cannot disagree. The hub writes the parameters and the
// order ring, and reads the EA's sections and its result ring. One writer per section; readers retry a seqlock.
#include <windows.h>
#include <cstdint>
#include <map>
#include <string>
#include <vector>
#include "../NativeOrderLayout.h"

namespace g4 {

// The parameters in the order the block stores them (PARAM_NAMES in bridge.py).
enum ParamIndex {
    P_TRADING_ENABLED, P_VOLUME, P_MAX_VOLUME, P_MAX_OPEN_TRADES, P_MAX_DAILY_LOSS, P_SLIPPAGE_POINTS,
    P_ORDER_ACCOUNT, P_ENVIRONMENT, P_RUN_DEMO, P_ALLOW_DEMO, P_RUN_REAL, P_ALLOW_REAL, P_NAMES
};

constexpr uint32_t kSideBuy = 1;    // the side codes the EA reads
constexpr uint32_t kSideSell = 2;
constexpr uint32_t kKindOpen = 1;   // the order kinds in the order ring
constexpr uint32_t kKindClose = 2;

struct Params {
    double values[L4_PARAM_SLOTS] = {};
    uint32_t version = 0;
};

struct Market {
    std::string symbol, currency;
    double bid = 0, ask = 0, updated_us = 0;
    int64_t tick_msc = 0, server_time = 0, gmt_time = 0, account = 0, bar_time = 0;
    int32_t server_offset_s = 0, period_min = 0;
    bool demo = false, ea_trading = false;
    double bar_open = 0, bar_high = 0, bar_low = 0, bar_close = 0;
    uint32_t ea_heartbeat = 0, ea_version = 0, state_epoch = 0;
    int64_t ea_started = 0;
};

struct OpenTrade {
    int64_t ticket = 0, open_time = 0;
    uint32_t side = 0;
    double volume = 0, open_price = 0, sl = 0, tp = 0, profit = 0;
    std::string comment;
};

struct ClosedTrade {
    int64_t ticket = 0, open_time = 0, close_time = 0;
    uint32_t side = 0;
    double volume = 0, open_price = 0, sl = 0, tp = 0, close_price = 0, profit = 0;
    std::string comment;
};

struct Result {
    uint32_t id = 0, status = 0, code = 0, kind = 0;
    int64_t ticket = 0, when = 0;
    double volume = 0, price = 0, sl = 0, tp = 0;
    double written_us = 0, read_us = 0, sent_us = 0, confirmed_us = 0;
    // What the hub asked for, when the order came from it.
    bool has_request = false;
    uint32_t side = 0;
    double requested_volume = 0, requested_stop = 0, requested_take = 0;
    bool requested_levels = false;   // false for a close
};

class Bridge {
public:
    Bridge() = default;
    ~Bridge();
    Bridge(const Bridge&) = delete;
    Bridge& operator=(const Bridge&) = delete;

    // Opens the block the DLL created (or creates it). False when it cannot be opened or is not this layout.
    bool open(const std::wstring& name);
    bool layout_ok() const;

    Params read_params() const;
    void store_params(const double* values, uint32_t version);   // the caller picks the version

    Market read_market() const;
    std::vector<OpenTrade> read_open() const;
    std::vector<ClosedTrade> read_closed() const;
    bool signal_pending() const;

    // Queues one order. volume 0 is a close, with the ticket in sl. Returns the order id, or 0 when the queue is full.
    uint32_t write_order(uint32_t side, double volume, double sl, double tp);
    std::vector<Result> drain_results();   // every outcome posted since the last call, oldest first

    void touch_hub();                     // the hub's clock and heartbeat: the EA refuses orders when these go stale
    int64_t hub_age_seconds() const;      // -1 when the hub never touched the block

private:
    struct Request {
        uint32_t side;
        double volume, stop, take;
        bool levels;
    };
    void write_defaults();
    void ring_order_event();

    std::wstring name_;
    HANDLE mapping_ = nullptr;
    uint8_t* base_ = nullptr;
    HANDLE order_event_ = nullptr;     // opened on first use; the EA creates it
    uint32_t last_sid_ = 0;
    std::map<uint32_t, Request> requests_;   // order id -> what was asked, to attach to its outcome
};

}  // namespace g4
