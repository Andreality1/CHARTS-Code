// Tests the hub's C++ side against the EA's real DLL. The test DLL plays the EA here, in this process, on the test block
// (the same block the Python tests use), so nothing live is touched. Run from the app folder:
//   build\hub_test.exe ..\build\NativeOrderBridge_test_x64.dll
#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <vector>

#include "hub.h"

using namespace g4;

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    std::printf("%s - %s\n", ok ? "PASS" : "FAIL", what);
    if (!ok) ++failures;
}

// The EA's side: the functions the EA itself calls through NativeOrderBridge.dll.
struct Ea {
    HMODULE dll = nullptr;
    int(__stdcall* Open)() = nullptr;
    int(__stdcall* Heartbeat)() = nullptr;
    int(__stdcall* TakeOrder)(int*, int*, int*, double*, double*, double*, long long*, long long*, double*) = nullptr;
    int(__stdcall* PostResult)(int, int, int, int, long long, double, double, double, double, double, double, double,
                               double) = nullptr;
    int(__stdcall* PublishMarket)(const wchar_t*, const wchar_t*, const double*) = nullptr;
    int(__stdcall* OrdersBegin)() = nullptr;
    int(__stdcall* OrderRow)(int, const double*, const wchar_t*) = nullptr;
    int(__stdcall* OrdersEnd)(int) = nullptr;
    int(__stdcall* ClosedBegin)() = nullptr;
    int(__stdcall* ClosedRow)(int, const double*, const wchar_t*) = nullptr;
    int(__stdcall* ClosedEnd)(int) = nullptr;
    double(__stdcall* NowUs)() = nullptr;

    bool load(const char* path) {
        dll = LoadLibraryA(path);
        if (!dll) return false;
#define LOAD(field, name)                                                 \
    field = reinterpret_cast<decltype(field)>(GetProcAddress(dll, name)); \
    if (!field) return false;
        LOAD(Open, "G4_Open");
        LOAD(Heartbeat, "G4_Heartbeat");
        LOAD(TakeOrder, "G4_TakeOrder");
        LOAD(PostResult, "G4_PostResult");
        LOAD(PublishMarket, "G4_PublishMarket");
        LOAD(OrdersBegin, "G4_OrdersBegin");
        LOAD(OrderRow, "G4_OrderRow");
        LOAD(OrdersEnd, "G4_OrdersEnd");
        LOAD(ClosedBegin, "G4_ClosedBegin");
        LOAD(ClosedRow, "G4_ClosedRow");
        LOAD(ClosedEnd, "G4_ClosedEnd");
        LOAD(NowUs, "G4_NowUs");
#undef LOAD
        return true;
    }
};

double clock_us() {
    LARGE_INTEGER f, c;
    QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return static_cast<double>(c.QuadPart) * 1e6 / static_cast<double>(f.QuadPart);
}

// Takes the next order the hub queued, as the EA does.
bool take(Ea& ea, int& id, int& kind, int& side, double& volume, double& stop, double& take_distance,
          long long& ticket) {
    long long created = 0;
    double written = 0;
    return ea.TakeOrder(&id, &kind, &side, &volume, &stop, &take_distance, &ticket, &created, &written) == 1;
}

double median(std::vector<double> v) {
    std::sort(v.begin(), v.end());
    return v.empty() ? 0.0 : v[v.size() / 2];
}

}  // namespace

int main(int argc, char** argv) {
    const char* dll_path = argc > 1 ? argv[1] : "..\\build\\NativeOrderBridge_test_x64.dll";
    const wchar_t* block = L"Local\\NativeOrderBridgeV4Test";

    Ea ea;
    if (!ea.load(dll_path)) {
        std::printf("could not load the EA's DLL: %s\n", dll_path);
        return 2;
    }
    check(ea.Open() == 1, "the EA's DLL opens the test block");
    Hub hub;
    check(hub.start(block), "the C++ hub opens the same block");
    check(hub.bridge().layout_ok(), "the block has this layout");
    ea.Heartbeat();

    // The EA publishes the market; the hub reads it back.
    double v[16] = {};
    v[0] = 4100.25;
    v[1] = 4100.55;
    v[2] = 1700000000000.0;
    v[3] = 1700000000.0;
    v[4] = 1700000000.0;
    v[5] = 10800;
    v[6] = 1;
    v[7] = 5555;
    v[8] = 1;
    v[9] = 1;
    v[10] = ea.NowUs();
    ea.PublishMarket(L"XAUUSDm", L"USD", v);
    const Market m = hub.bridge().read_market();
    check(m.symbol == "XAUUSDm" && std::fabs(m.bid - 4100.25) < 1e-9 && m.demo && m.account == 5555,
          "the hub reads the EA's market");

    // With nothing marked, an order is refused.
    Reply r = hub.send_order(kSideBuy, 0.01, 3.0, 5.0);
    check(r.status == 409 && r.message.find("Nothing is marked") != std::string::npos,
          "an order with nothing marked is refused");

    // DEMO on: the toggle, then the checkbox, as the page does it.
    std::string error;
    check(hub.set_params({{"run_demo", 1}}, error) && hub.set_params({{"allow_demo", 1}}, error),
          "DEMO is marked (toggle, then checkbox)");
    const Params p = hub.params();
    check(p.values[P_ENVIRONMENT] == 1.0 && p.values[P_TRADING_ENABLED] == 1.0,
          "the marks give environment 1 (DEMO) and trading on");
    check(!hub.set_params({{"run_demo", 1}, {"run_real", 1}}, error) && error.find("one account type") != std::string::npos,
          "both account types cannot be turned on in one change");
    check(!hub.set_params({{"volume", 0.5}, {"max_volume", 0.05}}, error),
          "a volume above the largest allowed volume is refused");
    check(!hub.set_params({{"volume", 0.015}}, error), "a volume off the 0.01 step is refused");

    // A buy: the hub queues it, the EA takes exactly that order.
    r = hub.send_order(kSideBuy, 0.01, 3.0, 5.0);
    check(r.status == 200 && r.signal_id != 0, "a buy is queued");
    int id = 0, kind = 0, side = 0;
    double volume = 0, stop = 0, take_distance = 0;
    long long ticket = 0;
    check(take(ea, id, kind, side, volume, stop, take_distance, ticket) && static_cast<uint32_t>(id) == r.signal_id &&
              kind == 1 && side == 1 && std::fabs(volume - 0.01) < 1e-9 && std::fabs(stop - 3.0) < 1e-9 &&
              std::fabs(take_distance - 5.0) < 1e-9,
          "the EA takes the buy with its volume and distances");
    check(!hub.bridge().signal_pending(), "the order ring is empty after the take");

    // The EA answers: placed at ticket 4242. The hub drains the outcome with what it asked for.
    const double written = ea.NowUs();
    check(ea.PostResult(id, 1, 0, 1, 4242, 0.01, 4101.5, 0, 0, written, ea.NowUs(), ea.NowUs(), ea.NowUs()) == 1,
          "the EA posts the outcome");
    std::vector<Result> outcomes = hub.drain();
    check(outcomes.size() == 1 && outcomes[0].id == r.signal_id && outcomes[0].ticket == 4242 &&
              std::string(status_name(outcomes[0].status)) == "placed" && outcomes[0].has_request &&
              outcomes[0].side == kSideBuy && std::fabs(outcomes[0].requested_stop - 3.0) < 1e-9,
          "the hub drains the placed outcome with what it asked for");

    // The EA publishes the open list; the hub reads it.
    double row[8] = {4242, 1, 0.01, 1700000000.0, 4101.5, 0, 0, -0.5};
    ea.OrdersBegin();
    ea.OrderRow(0, row, L"sig1");
    ea.OrdersEnd(1);
    const std::vector<OpenTrade> open = hub.bridge().read_open();
    check(open.size() == 1 && open[0].ticket == 4242 && open[0].side == 1 && std::fabs(open[0].open_price - 4101.5) < 1e-9
              && open[0].comment == "sig1",
          "the hub reads the open list the EA published");

    // A close: the ticket goes in the stop field; the EA takes it as a close and answers closed.
    r = hub.send_close(4242);
    check(r.status == 200, "a close of ticket 4242 is queued");
    check(take(ea, id, kind, side, volume, stop, take_distance, ticket) && kind == 2 && ticket == 4242,
          "the EA takes the close of ticket 4242");
    ea.PostResult(id, 5, 0, 2, 4242, 0.01, 4100.0, 0, 0, ea.NowUs(), ea.NowUs(), ea.NowUs(), ea.NowUs());
    outcomes = hub.drain();
    check(outcomes.size() == 1 && std::string(status_name(outcomes[0].status)) == "closed" && !outcomes[0].requested_levels,
          "the hub drains the closed outcome (a close asks for no levels)");
    double closed_row[10] = {4242, 1, 0.01, 1700000000.0, 4101.5, 0, 0, 1700000100.0, 4100.0, -1.5};
    ea.ClosedBegin();
    ea.ClosedRow(0, closed_row, L"sig1");
    ea.ClosedEnd(1);
    const std::vector<ClosedTrade> closed = hub.bridge().read_closed();
    check(closed.size() == 1 && closed[0].ticket == 4242 && std::fabs(closed[0].close_price - 4100.0) < 1e-9,
          "the hub reads the closed list the EA published");

    // Latency: the hub's call to queue an order, and the EA's call to take it, on this PC. The EA takes each order
    // before the next is queued, as it does in the running system.
    const int rounds = 2000;
    std::vector<double> send_us, take_us;
    send_us.reserve(rounds);
    take_us.reserve(rounds);
    int queued = 0;
    for (int i = 0; i < rounds; ++i) {
        const double t0 = clock_us();
        const Reply sent = hub.send_order(kSideBuy, 0.01, 0.0, 0.0);
        const double t1 = clock_us();
        if (sent.status != 200) break;
        ++queued;
        send_us.push_back(t1 - t0);
        const double t2 = clock_us();
        take(ea, id, kind, side, volume, stop, take_distance, ticket);
        take_us.push_back(clock_us() - t2);
    }
    check(queued == rounds, "2000 orders are queued one after another");
    std::printf("hub queues an order (send_order): median %.2f us\n", median(send_us));
    std::printf("EA takes it (through the DLL):    median %.2f us\n", median(take_us));

    std::printf("%s\n", failures == 0 ? "ALL CHECKS PASSED" : "SOME CHECKS FAILED");
    return failures == 0 ? 0 : 1;
}
