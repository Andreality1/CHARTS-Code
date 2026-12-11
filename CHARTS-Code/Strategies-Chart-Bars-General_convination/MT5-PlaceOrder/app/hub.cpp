#include "hub.h"

#include <cmath>
#include <sstream>

namespace g4 {
namespace {

enum RuleKind { kBool, kLots, kInt, kMoney };

struct Rule {
    const char* name;
    ParamIndex index;
    RuleKind kind;
    double min, max, step;   // step 0: no step
};

// The limits hub.py's RULES give. trading_enabled and environment are worked out from the marks, not set.
const Rule kRules[] = {
    {"run_demo", P_RUN_DEMO, kBool, 0, 1, 0},
    {"allow_demo", P_ALLOW_DEMO, kBool, 0, 1, 0},
    {"run_real", P_RUN_REAL, kBool, 0, 1, 0},
    {"allow_real", P_ALLOW_REAL, kBool, 0, 1, 0},
    {"volume", P_VOLUME, kLots, 0.01, 1.0, 0.01},
    {"max_volume", P_MAX_VOLUME, kLots, 0.01, 1.0, 0.01},
    {"max_open_trades", P_MAX_OPEN_TRADES, kInt, 1, 10, 1},
    {"max_daily_loss", P_MAX_DAILY_LOSS, kMoney, 1, 10000, 0},
    {"slippage_points", P_SLIPPAGE_POINTS, kInt, 0, 200, 1},
};

// A toggle and its checkbox belong to one account type.
struct Trigger {
    const char* name;
    ParamIndex index;
    bool demo;
};
const Trigger kTriggers[] = {
    {"run_demo", P_RUN_DEMO, true},
    {"allow_demo", P_ALLOW_DEMO, true},
    {"run_real", P_RUN_REAL, false},
    {"allow_real", P_ALLOW_REAL, false},
};

const Rule* find_rule(const std::string& name) {
    for (const Rule& rule : kRules) {
        if (name == rule.name) return &rule;
    }
    return nullptr;
}

std::string number(double value) {
    std::ostringstream out;
    out << value;
    return out.str();
}

// Checks one value against its rule. Returns false with the reason in problem.
bool check_value(const Rule& rule, double raw, double& out, std::string& problem) {
    if (rule.kind == kBool) {
        if (raw == 0.0 || raw == 1.0) {
            out = raw;
            return true;
        }
        problem = "must be true or false";
        return false;
    }
    if (!std::isfinite(raw)) {
        problem = "must be a finite number";
        return false;
    }
    if (rule.kind == kInt && raw != std::floor(raw)) {
        problem = "must be a whole number";
        return false;
    }
    if (raw < rule.min || raw > rule.max) {
        problem = "must be between " + number(rule.min) + " and " + number(rule.max);
        return false;
    }
    if (rule.step > 0.0) {
        const double units = std::round(raw / rule.step);
        if (std::fabs(units * rule.step - raw) > 1e-9) {
            problem = "must be a multiple of " + number(rule.step);
            return false;
        }
    }
    out = raw;
    return true;
}

Reply refuse(int status, const std::string& message) {
    Reply reply;
    reply.status = status;
    reply.message = message;
    return reply;
}

}  // namespace

const char* status_name(uint32_t status) {
    switch (status) {
        case 1: return "placed";
        case 2: return "refused";
        case 3: return "broker_error";
        case 4: return "mismatch";
        case 5: return "closed";
        case 0: return "none";
        default: return "unknown";
    }
}

bool Hub::start(const std::wstring& name) {
    if (!bridge_.open(name)) return false;
    bridge_.touch_hub();
    return true;
}

bool Hub::set_params(const std::map<std::string, double>& changes, std::string& error) {
    const Params current = bridge_.read_params();
    double merged[P_NAMES];
    for (int i = 0; i < P_NAMES; ++i) merged[i] = current.values[i];

    for (const auto& change : changes) {
        const Rule* rule = find_rule(change.first);
        if (!rule) {
            error = change.first + ": unknown parameter";
            return false;
        }
        double value = 0.0;
        std::string problem;
        if (!check_value(*rule, change.second, value, problem)) {
            error = change.first + " " + problem;
            return false;
        }
        merged[rule->index] = value;
    }
    if (merged[P_VOLUME] > merged[P_MAX_VOLUME]) {
        error = "volume is larger than the largest allowed volume";
        return false;
    }

    // Turning on a toggle or checkbox of one account type turns off both of the other type. One type at a time.
    bool demo_on = false, real_on = false;
    for (const Trigger& trigger : kTriggers) {
        if (changes.count(trigger.name) && merged[trigger.index] >= 0.5) (trigger.demo ? demo_on : real_on) = true;
    }
    if (demo_on && real_on) {
        error = "turn on one account type at a time";
        return false;
    }
    if (demo_on) {
        merged[P_RUN_REAL] = 0.0;
        merged[P_ALLOW_REAL] = 0.0;
    }
    if (real_on) {
        merged[P_RUN_DEMO] = 0.0;
        merged[P_ALLOW_DEMO] = 0.0;
    }
    // An account type is marked only while its toggle and its checkbox are both on.
    int environment = 0;
    if (merged[P_RUN_DEMO] >= 0.5 && merged[P_ALLOW_DEMO] >= 0.5) {
        environment = 1;
    } else if (merged[P_RUN_REAL] >= 0.5 && merged[P_ALLOW_REAL] >= 0.5) {
        environment = 2;
    }
    merged[P_ENVIRONMENT] = environment;
    merged[P_TRADING_ENABLED] = environment ? 1.0 : 0.0;

    bridge_.store_params(merged, current.version + 1);
    return true;
}

Reply Hub::send_order(uint32_t side, double volume, double stop, double take) {
    if (side != kSideBuy && side != kSideSell) return refuse(400, "side must be buy or sell");
    const Params p = bridge_.read_params();
    double clean_volume = 0.0;
    std::string problem;
    if (!check_value(kRules[4], volume, clean_volume, problem)) return refuse(400, "volume " + problem);   // "volume"
    if (clean_volume > p.values[P_MAX_VOLUME]) {
        return refuse(400, "volume is larger than the largest allowed volume (" + number(p.values[P_MAX_VOLUME]) + ")");
    }
    for (double distance : {stop, take}) {
        if (!std::isfinite(distance) || distance < 0.0 || distance > kMaxDistance) {
            return refuse(400, "a stop or take must be a number of dollars from 0 (none) up to " + number(kMaxDistance));
        }
    }
    if (p.values[P_TRADING_ENABLED] < 0.5) {
        return refuse(409, "Nothing is marked: switch on the DEMO or REAL toggle and tick its checkbox.");
    }
    if (bridge_.signal_pending()) return refuse(409, "the previous order has not been taken by the EA yet");
    const uint32_t sid = bridge_.write_order(side, clean_volume, stop, take);
    if (sid == 0) return refuse(409, "the order queue is full: wait for the EA to take the orders");
    Reply reply;
    reply.signal_id = sid;
    return reply;
}

Reply Hub::send_close(int64_t ticket) {
    if (ticket <= 0) return refuse(400, "must be the ticket number of an open order");
    if (bridge_.signal_pending()) return refuse(409, "the previous order has not been taken by the EA yet");
    const uint32_t sid = bridge_.write_order(kSideBuy, 0.0, static_cast<double>(ticket), 0.0);
    if (sid == 0) return refuse(409, "the order queue is full: wait for the EA to take the orders");
    Reply reply;
    reply.signal_id = sid;
    return reply;
}

std::vector<Result> Hub::drain() {
    return bridge_.drain_results();
}

}  // namespace g4
