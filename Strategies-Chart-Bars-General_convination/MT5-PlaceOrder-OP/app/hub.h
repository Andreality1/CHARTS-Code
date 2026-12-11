#pragma once
// The order page's rules in C++, as hub.py and hub4.py have them: what a parameter or an order must look like, what
// the DEMO and REAL marks do, and how each order or close is answered. Everything here is memory access to the block.
#include <map>
#include <string>
#include <vector>
#include "bridge4.h"

namespace g4 {

constexpr double kMaxDistance = 1000.0;   // dollars: a sanity limit for a stop or a take

struct Reply {
    int status = 200;        // 200 queued, 400 bad input, 409 refused now
    std::string message;
    uint32_t signal_id = 0;
};

const char* status_name(uint32_t status);   // "placed", "closed", ... as the page shows them

class Hub {
public:
    bool start(const std::wstring& name);     // opens the block and stamps the hub's clock
    Bridge& bridge() { return bridge_; }
    Params params() const { return bridge_.read_params(); }

    // Applies changes (parameter name -> value) to the marks and the limits. False, with the reason, when refused.
    bool set_params(const std::map<std::string, double>& changes, std::string& error);

    Reply send_order(uint32_t side, double volume, double stop, double take);
    Reply send_close(int64_t ticket);
    std::vector<Result> drain();

private:
    Bridge bridge_;
};

}  // namespace g4
