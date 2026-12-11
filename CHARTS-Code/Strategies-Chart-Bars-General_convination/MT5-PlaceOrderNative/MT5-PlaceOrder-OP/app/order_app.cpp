// The order app: a Dear ImGui window on the layout-4 block, through the C++ hub (hub.h). It marks DEMO or REAL, places
// buys and sells, closes one order or all of them (Control alone closes all), and shows the EA's market, open trades,
// closed trades and the outcomes. The layout follows the browser order page (MT5-PlaceOrder/index.html): the same
// cards in the same places, and the same dark colours. Run "GoldOrderApp.exe --test" to use the test block instead of the live one.
#include <windows.h>
#include <mmsystem.h>   // timeBeginPeriod: makes Sleep(1) last about 1 ms instead of the default ~15 ms
#include <d3d11.h>
#include <dxgi.h>

#include <cmath>
#include <cstdio>
#include <ctime>
#include <cwchar>
#include <map>
#include <string>
#include <vector>

#include "hub.h"
#include "local_api.h"
#include "imgui.h"
#include "imgui_impl_dx11.h"
#include "imgui_impl_win32.h"

using namespace g4;

extern IMGUI_IMPL_API LRESULT ImGui_ImplWin32_WndProcHandler(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam);

namespace {

// ---- Direct3D 11 -----------------------------------------------------------------------------------------------------

ID3D11Device* g_device = nullptr;
ID3D11DeviceContext* g_context = nullptr;
IDXGISwapChain* g_swap = nullptr;
ID3D11RenderTargetView* g_rtv = nullptr;

void create_rtv() {
    ID3D11Texture2D* back = nullptr;
    g_swap->GetBuffer(0, IID_PPV_ARGS(&back));
    g_device->CreateRenderTargetView(back, nullptr, &g_rtv);
    back->Release();
}

void cleanup_rtv() {
    if (g_rtv) {
        g_rtv->Release();
        g_rtv = nullptr;
    }
}

bool create_device(HWND hwnd) {
    DXGI_SWAP_CHAIN_DESC sd = {};
    sd.BufferCount = 2;
    sd.BufferDesc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    sd.BufferDesc.RefreshRate.Numerator = 60;
    sd.BufferDesc.RefreshRate.Denominator = 1;
    sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    sd.OutputWindow = hwnd;
    sd.SampleDesc.Count = 1;
    sd.Windowed = TRUE;
    sd.SwapEffect = DXGI_SWAP_EFFECT_DISCARD;
    const D3D_FEATURE_LEVEL wanted[] = {D3D_FEATURE_LEVEL_11_0};
    D3D_FEATURE_LEVEL got;
    if (FAILED(D3D11CreateDeviceAndSwapChain(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0, wanted, 1,
                                             D3D11_SDK_VERSION, &sd, &g_swap, &g_device, &got, &g_context))) {
        return false;
    }
    create_rtv();
    return true;
}

void cleanup_device() {
    cleanup_rtv();
    if (g_swap) g_swap->Release();
    if (g_context) g_context->Release();
    if (g_device) g_device->Release();
    g_swap = nullptr;
    g_context = nullptr;
    g_device = nullptr;
}

LRESULT WINAPI wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (ImGui_ImplWin32_WndProcHandler(hwnd, msg, wp, lp)) return true;
    switch (msg) {
        case WM_SIZE:
            if (g_device && wp != SIZE_MINIMIZED) {
                cleanup_rtv();
                g_swap->ResizeBuffers(0, LOWORD(lp), HIWORD(lp), DXGI_FORMAT_UNKNOWN, 0);
                create_rtv();
            }
            return 0;
        case WM_SYSCOMMAND:
            if ((wp & 0xfff0) == SC_KEYMENU) return 0;   // no menu on Alt
            break;
        case WM_DESTROY:
            PostQuitMessage(0);
            return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

// ---- colours: the browser order page's dark theme (MT5-PlaceOrder/index.html) ------------------------------------------

namespace Theme {
constexpr ImVec4 bg{0.082f, 0.086f, 0.102f, 1.0f};      // #15161a: the page background
constexpr ImVec4 panel{0.122f, 0.125f, 0.149f, 1.0f};   // #1f2026: the cards
constexpr ImVec4 ink{0.925f, 0.922f, 0.902f, 1.0f};     // #ecebe6: text
constexpr ImVec4 muted{0.604f, 0.604f, 0.576f, 1.0f};   // #9a9a93: notes
constexpr ImVec4 line{0.204f, 0.208f, 0.235f, 1.0f};    // #34353c: borders and separators
constexpr ImVec4 buy{0.247f, 0.749f, 0.498f, 1.0f};     // #3fbf7f
constexpr ImVec4 sell{0.878f, 0.420f, 0.369f, 1.0f};    // #e06b5e
}  // namespace Theme

struct Colors {
    static constexpr ImVec4 ok = Theme::buy;
    static constexpr ImVec4 bad = Theme::sell;
    static constexpr ImVec4 dim = Theme::muted;
};

void apply_theme() {
    ImGuiStyle& st = ImGui::GetStyle();
    st.WindowPadding = ImVec2(14, 12);
    st.FramePadding = ImVec2(8, 5);
    st.ItemSpacing = ImVec2(10, 8);
    st.WindowRounding = 0.0f;
    st.ChildRounding = 10.0f;
    st.FrameRounding = 6.0f;
    st.ChildBorderSize = 1.0f;
    st.FrameBorderSize = 1.0f;
    st.Colors[ImGuiCol_WindowBg] = Theme::bg;
    st.Colors[ImGuiCol_ChildBg] = Theme::bg;
    st.Colors[ImGuiCol_Border] = Theme::line;
    st.Colors[ImGuiCol_Text] = Theme::ink;
    st.Colors[ImGuiCol_TextDisabled] = Theme::muted;
    st.Colors[ImGuiCol_FrameBg] = Theme::bg;
    st.Colors[ImGuiCol_FrameBgHovered] = Theme::line;
    st.Colors[ImGuiCol_FrameBgActive] = Theme::line;
    st.Colors[ImGuiCol_Button] = Theme::bg;
    st.Colors[ImGuiCol_ButtonHovered] = Theme::line;
    st.Colors[ImGuiCol_ButtonActive] = Theme::line;
    st.Colors[ImGuiCol_Separator] = Theme::line;
    st.Colors[ImGuiCol_CheckMark] = Theme::buy;
    st.Colors[ImGuiCol_TableBorderLight] = Theme::line;
    st.Colors[ImGuiCol_TableBorderStrong] = Theme::line;
    st.Colors[ImGuiCol_TableHeaderBg] = Theme::panel;
    st.Colors[ImGuiCol_TableRowBg] = Theme::panel;
    st.Colors[ImGuiCol_TableRowBgAlt] = Theme::bg;
}

// ---- the app's state -----------------------------------------------------------------------------------------------

struct AppState {
    Hub hub;
    double volume = 0.01, stop = 0.0, take = 0.0;
    std::string message;
    bool message_is_error = false;
    std::vector<std::string> outcomes;    // newest last
    std::vector<int64_t> close_queue;     // Close all: the tickets still to close, one at a time
    bool close_waiting = false;           // a close was sent and its answer has not come back yet
    bool ctrl_was_down = false;
    bool ctrl_alone = false;
    double next_stamp = 0.0;              // when the hub's clock is next stamped in the block
    LocalApi api;                         // the chart's requests on 127.0.0.1:8793, answered on this thread
    bool has_last_result = false;
    Result last_result;                   // the newest outcome the EA posted, for the chart's "last result"
    bool closing_running = false;         // a Close all is running
    size_t close_total = 0;               // the orders this Close all started with
    std::vector<Result> close_results;    // the outcomes of the closes in this Close all
    std::vector<Result> results;          // the newest outcomes, for the chart's placed-orders list
};

void say(AppState& s, const std::string& text, bool error) {
    s.message = text;
    s.message_is_error = error;
}

double clock_seconds() {
    static const double per_second = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return static_cast<double>(f.QuadPart);
    }();
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return static_cast<double>(c.QuadPart) / per_second;
}

const char* side_name(uint32_t side) {
    return side == kSideBuy ? "BUY" : side == kSideSell ? "SELL" : "?";
}

// A price with 3 decimals, or "-" when there is none.
std::string price_text(double v) {
    if (v == 0) return "-";
    char buf[32];
    std::snprintf(buf, sizeof buf, "%.3f", v);
    return buf;
}

// The MT5 server time of an epoch second, as the browser page shows it.
std::string when_text(int64_t t) {
    if (t <= 0) return "-";
    std::tm tmv{};
    time_t tt = static_cast<time_t>(t);
    gmtime_s(&tmv, &tt);
    char buf[32];
    std::strftime(buf, sizeof buf, "%m-%d %H:%M:%S", &tmv);
    return buf;
}

std::string outcome_line(const Result& r) {
    char buf[256];
    const std::string status = status_name(r.status);
    if (r.status == 1) {
        std::snprintf(buf, sizeof buf, "placed  ticket %lld  %s %.2f lots at %.3f", static_cast<long long>(r.ticket),
                      side_name(r.side), r.volume, r.price);
    } else if (r.status == 5) {
        std::snprintf(buf, sizeof buf, "closed  ticket %lld at %.3f", static_cast<long long>(r.ticket), r.price);
    } else {
        std::snprintf(buf, sizeof buf, "%s  order %u, code %u", status.c_str(), r.id, r.code);
    }
    return buf;
}

// Once per frame: the outcomes the EA posted, and the next Close all order when the last one has been answered.
void update(AppState& s) {
    const double now = clock_seconds();
    if (now >= s.next_stamp) {        // the EA refuses orders when the hub's stamp goes stale
        s.hub.bridge().touch_hub();
        s.next_stamp = now + 0.5;
    }
    for (const Result& r : s.hub.drain()) {
        s.outcomes.push_back(outcome_line(r));
        s.last_result = r;
        s.has_last_result = true;
        s.results.push_back(r);
        while (s.results.size() > 100) s.results.erase(s.results.begin());
        if (r.kind == kKindClose) {
            s.close_waiting = false;
            if (s.closing_running) s.close_results.push_back(r);
        }
    }
    while (s.outcomes.size() > 60) s.outcomes.erase(s.outcomes.begin());
    if (!s.close_queue.empty() && !s.close_waiting && !s.hub.bridge().signal_pending()) {
        const int64_t ticket = s.close_queue.front();
        s.close_queue.erase(s.close_queue.begin());
        const Reply r = s.hub.send_close(ticket);
        if (r.status == 200) {
            s.close_waiting = true;
        } else {
            say(s, r.message, true);
            s.close_queue.clear();
        }
    }
    if (s.closing_running && s.close_queue.empty() && !s.close_waiting) s.closing_running = false;
}

// Starts Close all. Returns false when there is nothing to close.
bool close_all(AppState& s) {
    const std::vector<OpenTrade> open = s.hub.bridge().read_open();
    if (open.empty()) {
        say(s, "there are no open orders to close", true);
        return false;
    }
    s.close_queue.clear();
    for (const OpenTrade& t : open) s.close_queue.push_back(t.ticket);
    s.closing_running = true;
    s.close_total = open.size();
    s.close_results.clear();
    say(s, "closing " + std::to_string(open.size()) + " order(s), one at a time", false);
    return true;
}

// ---- the chart's requests: 127.0.0.1:8793 (local_api.h) ------------------------------------------------------------
// The chart server sends its order requests here. The window's rules decide, and the answers say what the window did.

// The age of the EA's market write, in seconds, and whether it is recent enough to be a live price.
bool market_fresh(const Market& m, double& age) {
    age = m.updated_us > 0 ? clock_seconds() - m.updated_us / 1e6 : 0.0;
    return m.updated_us > 0 && age <= 3.0;
}

std::string json_text(const std::string& text) {
    std::string out = "\"";
    for (const char ch : text) {
        if (ch == '"' || ch == '\\') {
            out += '\\';
            out += ch;
        } else if (ch == '\n') {
            out += "\\n";
        } else if (static_cast<unsigned char>(ch) < 0x20) {
            out += ' ';
        } else {
            out += ch;
        }
    }
    return out + "\"";
}

std::string json_number(double v) {
    if (!std::isfinite(v)) return "null";
    char buf[40];
    std::snprintf(buf, sizeof buf, "%.10g", v);
    return buf;
}

std::string json_bool(bool v) {
    return v ? "true" : "false";
}

std::string json_error(const std::string& message) {
    return "{\"error\":" + json_text(message) + "}";
}

// The reasons the EA gives for a refusal, in the words the order page uses.
const char* refusal_text(uint32_t code) {
    switch (code) {
        case 1: return "symbol does not match the EA's symbol";
        case 2: return "side is not BUY or SELL";
        case 3: return "volume is outside the allowed range or not a 0.01 step";
        case 4: return "a stop or take distance is negative";
        case 5: return "stop or take is closer to the price than the broker allows";
        case 6: return "max open trades reached";
        case 7: return "daily loss limit reached";
        case 8: return "signal is too old";
        case 10: return "nothing is marked on the order page: switch on DEMO or REAL and tick its checkbox";
        case 11: return "hub is not running";
        case 12: return "bridge block is not open";
        case 13: return "EA trading input is off";
        case 14: return "that order is not open: it was already closed, or it is not one of this EA's orders";
        default: return "refused";
    }
}

// Why an outcome was refused or failed, as JSON: a quoted text, or null when it was placed or closed.
std::string reason_json(const Result& r) {
    if (r.status == 2) return json_text(refusal_text(r.code));
    if (r.status == 3 || r.status == 4) return json_text("the broker answered with code " + std::to_string(r.code));
    return "null";
}

const char* kParamNames[P_NAMES] = {"trading_enabled", "volume", "max_volume", "max_open_trades", "max_daily_loss",
                                    "slippage_points", "order_account", "environment", "run_demo", "allow_demo",
                                    "run_real", "allow_real"};

ApiAnswer api_status(AppState& s) {
    const Params p = s.hub.params();
    double age = 0.0;
    const bool fresh = market_fresh(s.hub.bridge().read_market(), age);
    std::string values = "{";
    for (int i = 0; i < P_NAMES; ++i) {
        if (i) values += ",";
        values += json_text(kParamNames[i]) + ":" + json_number(p.values[i]);
    }
    values += "}";
    return {200, "{\"bridge\":{\"connected\":" + json_bool(fresh) + ",\"signal_pending\":" +
                 json_bool(s.hub.bridge().signal_pending()) + "},\"parameters\":{\"values\":" + values +
                 "},\"trading_on\":" + json_bool(p.values[P_TRADING_ENABLED] >= 0.5) + "}"};
}

ApiAnswer api_market(AppState& s) {
    const Market m = s.hub.bridge().read_market();
    double age = 0.0;
    const bool fresh = market_fresh(m, age);
    return {200, "{\"symbol\":" + json_text(m.symbol) + ",\"bid\":" + json_number(m.bid) + ",\"ask\":" +
                 json_number(m.ask) + ",\"fresh\":" + json_bool(fresh) + ",\"last_tick_age_s\":" +
                 json_number(age) + ",\"account\":" + std::to_string(m.account) + ",\"account_is_demo\":" +
                 json_bool(m.demo) + "}"};
}

ApiAnswer api_confirmation(AppState& s) {
    if (!s.has_last_result) return {200, "{\"status\":\"none\",\"signal_id\":null}"};
    const Result& r = s.last_result;
    return {200, "{\"signal_id\":" + std::to_string(r.id) + ",\"status\":" + json_text(status_name(r.status)) +
                 ",\"ticket\":" + (r.ticket ? std::to_string(r.ticket) : std::string("null")) +
                 ",\"volume\":" + json_number(r.volume) + ",\"fill_price\":" + json_number(r.price) +
                 ",\"stop_loss\":" + (r.sl != 0 ? json_number(r.sl) : std::string("null")) +
                 ",\"take_profit\":" + (r.tp != 0 ? json_number(r.tp) : std::string("null")) +
                 ",\"reason\":" + reason_json(r) + "}"};
}

ApiAnswer api_close_all_status(AppState& s) {
    std::string results = "[";
    for (size_t i = 0; i < s.close_results.size(); ++i) {
        const Result& r = s.close_results[i];
        if (i) results += ",";
        results += "{\"ticket\":" + std::to_string(r.ticket) + ",\"status\":" + json_text(status_name(r.status)) +
                   ",\"reason\":" + reason_json(r) + "}";
    }
    results += "]";
    return {200, "{\"running\":" + json_bool(s.closing_running) + ",\"done\":" +
                 std::to_string(s.close_results.size()) + ",\"total\":" + std::to_string(s.close_total) +
                 ",\"results\":" + results + "}"};
}

ApiAnswer api_parameters(AppState& s, const std::string& body) {
    JsonValue request;
    if (!parse_json(body, request)) return {400, json_error("the request is not valid JSON")};
    const JsonValue* values = request.find("values");
    if (!values || values->kind != JsonValue::kObject) {
        return {400, json_error("values must be a list of parameter changes")};
    }
    std::map<std::string, double> changes;
    for (size_t i = 0; i < values->keys.size(); ++i) {
        const JsonValue& v = values->values[i];
        if (v.kind == JsonValue::kBool) {
            changes[values->keys[i]] = v.boolean ? 1.0 : 0.0;
        } else if (v.kind == JsonValue::kNumber) {
            changes[values->keys[i]] = v.number;
        } else {
            return {400, json_error(values->keys[i] + " must be true, false or a number")};
        }
    }
    std::string error;
    if (!s.hub.set_params(changes, error)) return {400, json_error(error)};
    return {200, "{\"ok\":true}"};
}

ApiAnswer api_signal(AppState& s, const std::string& body) {
    JsonValue request;
    if (!parse_json(body, request)) return {400, json_error("the request is not valid JSON")};
    const JsonValue* side = request.find("side");
    const JsonValue* volume = request.find("volume");
    const JsonValue* stop = request.find("stop_distance");
    const JsonValue* take = request.find("take_distance");
    if (!side || side->kind != JsonValue::kString) return {400, json_error("side must be buy or sell")};
    uint32_t side_code = 0;
    if (side->text == "buy") side_code = kSideBuy;
    if (side->text == "sell") side_code = kSideSell;
    if (side_code == 0) return {400, json_error("side must be buy or sell")};
    if (!volume || volume->kind != JsonValue::kNumber) return {400, json_error("volume must be a number")};
    if (!stop || stop->kind != JsonValue::kNumber) return {400, json_error("stop_distance must be a number")};
    if (!take || take->kind != JsonValue::kNumber) return {400, json_error("take_distance must be a number")};
    const Reply r = s.hub.send_order(side_code, volume->number, stop->number, take->number);
    if (r.status != 200) return {r.status, json_error(r.message)};
    return {200, "{\"signal_id\":" + std::to_string(r.signal_id) + "}"};
}

ApiAnswer api_close(AppState& s, const std::string& body) {
    JsonValue request;
    if (!parse_json(body, request)) return {400, json_error("the request is not valid JSON")};
    const JsonValue* ticket = request.find("ticket");
    if (!ticket || ticket->kind != JsonValue::kNumber) return {400, json_error("ticket must be a number")};
    const Reply r = s.hub.send_close(static_cast<int64_t>(ticket->number));
    if (r.status != 200) return {r.status, json_error(r.message)};
    return {200, "{\"signal_id\":" + std::to_string(r.signal_id) + "}"};
}

ApiAnswer api_close_all_start(AppState& s) {
    if (s.closing_running) return {409, json_error("a Close all is already running")};
    if (!close_all(s)) return {409, json_error("there are no open orders to close")};
    return {200, "{\"total\":" + std::to_string(s.close_total) + "}"};
}

// The newest outcomes, oldest first: what the window sent to the EA and what the EA answered.
ApiAnswer api_results(AppState& s) {
    std::string items = "[";
    for (size_t i = 0; i < s.results.size(); ++i) {
        const Result& r = s.results[i];
        const char* side = r.kind == kKindClose ? "close" : (r.side == kSideBuy ? "buy" : (r.side == kSideSell ? "sell" : ""));
        if (i) items += ",";
        items += "{\"signal_id\":" + std::to_string(r.id) + ",\"side\":" + json_text(side) +
                 ",\"status\":" + json_text(status_name(r.status)) +
                 ",\"ticket\":" + (r.ticket ? std::to_string(r.ticket) : std::string("null")) +
                 ",\"volume\":" + json_number(r.volume) + ",\"fill_price\":" + json_number(r.price) +
                 ",\"stop_loss\":" + (r.sl != 0 ? json_number(r.sl) : std::string("null")) +
                 ",\"take_profit\":" + (r.tp != 0 ? json_number(r.tp) : std::string("null")) +
                 ",\"reason\":" + reason_json(r) + ",\"when\":" + std::to_string(r.when) + "}";
    }
    items += "]";
    return {200, "{\"results\":" + items + "}"};
}

ApiAnswer api_request(AppState& s, const std::string& method, const std::string& path, const std::string& body) {
    if (method == "GET") {
        if (path == "/api/status") return api_status(s);
        if (path == "/api/market") return api_market(s);
        if (path == "/api/confirmation") return api_confirmation(s);
        if (path == "/api/close_all") return api_close_all_status(s);
        if (path == "/api/results") return api_results(s);
    } else if (method == "POST") {
        if (path == "/api/parameters") return api_parameters(s, body);
        if (path == "/api/signal") return api_signal(s, body);
        if (path == "/api/close") return api_close(s, body);
        if (path == "/api/close_all") return api_close_all_start(s);
    }
    return {404, json_error("Not found.")};
}

bool any_other_key_down() {
    for (int vk = 0x01; vk <= 0xFE; ++vk) {
        if (vk == VK_CONTROL || vk == VK_LCONTROL || vk == VK_RCONTROL) continue;
        if (GetAsyncKeyState(vk) & 0x8000) return true;
    }
    return false;
}

// Control, left or right, pressed and released alone (nothing else down, no text being typed) closes all orders.
void watch_control(AppState& s) {
    const bool down = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
    if (down && !s.ctrl_was_down) s.ctrl_alone = !any_other_key_down();
    if (down && s.ctrl_alone && any_other_key_down()) s.ctrl_alone = false;
    if (!down && s.ctrl_was_down && s.ctrl_alone && !ImGui::GetIO().WantTextInput) {
        close_all(s);
        s.ctrl_alone = false;
    }
    s.ctrl_was_down = down;
}

// ---- the window --------------------------------------------------------------------------------------------------

// Cards whose content is sized to fit: no scroll bars. The lists (open, closed, outcomes) keep theirs.
constexpr ImGuiWindowFlags kFitCard = ImGuiWindowFlags_NoScrollbar | ImGuiWindowFlags_NoScrollWithMouse;

// A bordered card, like the browser page's cards. Always pair begin_card with end_card.
void begin_card(const char* id, ImVec2 size, ImGuiWindowFlags flags = 0) {
    ImGui::PushStyleColor(ImGuiCol_ChildBg, Theme::panel);
    ImGui::BeginChild(id, size, true, flags);
}

void end_card() {
    ImGui::EndChild();
    ImGui::PopStyleColor();
}

void set_mark(AppState& s, const char* name, bool on) {
    std::string error;
    if (!s.hub.set_params({{name, on ? 1.0 : 0.0}}, error)) say(s, error, true);
}

// The banner: the account type marked, or what is missing before orders can go (as the browser page says it).
void draw_banner(const Params& p, int running) {
    const bool run_demo = p.values[P_RUN_DEMO] >= 0.5, allow_demo = p.values[P_ALLOW_DEMO] >= 0.5;
    const bool run_real = p.values[P_RUN_REAL] >= 0.5, allow_real = p.values[P_ALLOW_REAL] >= 0.5;
    if (running != 0) {
        const char* name = running == 1 ? "DEMO" : "REAL";
        ImGui::PushStyleColor(ImGuiCol_Text, running == 1 ? Colors::ok : Colors::bad);
        ImGui::TextWrapped("%s is marked: orders go to MT5. Check that MT5 shows the %s account.", name, name);
        ImGui::PopStyleColor();
        return;
    }
    ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
    if (run_demo != allow_demo) {
        ImGui::TextWrapped(run_demo ? "DEMO toggle is on, but its checkbox is not ticked. Orders stay off until both are on."
                                    : "DEMO checkbox is ticked, but its toggle is off. Orders stay off until both are on.");
    } else if (run_real != allow_real) {
        ImGui::TextWrapped(run_real ? "REAL toggle is on, but its checkbox is not ticked. Orders stay off until both are on."
                                    : "REAL checkbox is ticked, but its toggle is off. Orders stay off until both are on.");
    } else {
        ImGui::TextWrapped("Nothing is marked: switch on DEMO or REAL and tick its checkbox to send orders.");
    }
    ImGui::PopStyleColor();
}

// One account type: its toggle (ON or OFF) and the checkbox the person ticks to confirm the account.
void draw_mark_row(AppState& s, const char* kind, const char* run_key, const char* allow_key, bool on, bool ticked) {
    char toggle[48];
    std::snprintf(toggle, sizeof toggle, "%s toggle: %s", kind, on ? "ON" : "OFF");
    ImGui::PushStyleColor(ImGuiCol_Text, on ? Colors::ok : Colors::dim);
    if (ImGui::Button(toggle)) set_mark(s, run_key, !on);
    ImGui::PopStyleColor();
    char check[64];
    std::snprintf(check, sizeof check, "I confirm this is the %s account", kind);
    bool box = ticked;
    if (ImGui::Checkbox(check, &box)) set_mark(s, allow_key, box);
}

void draw_account_card(AppState& s, const Params& p) {
    begin_card("account", ImVec2(0, 230), kFitCard);
    ImGui::TextUnformatted("Account type: you mark it");
    ImGui::Separator();
    ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
    ImGui::TextWrapped("Orders are sent only while the marked account type has its toggle ON and its checkbox ticked. "
                       "The window does not check MT5's account: you confirm it.");
    ImGui::PopStyleColor();
    draw_mark_row(s, "DEMO", "run_demo", "allow_demo", p.values[P_RUN_DEMO] >= 0.5, p.values[P_ALLOW_DEMO] >= 0.5);
    draw_mark_row(s, "REAL", "run_real", "allow_real", p.values[P_RUN_REAL] >= 0.5, p.values[P_ALLOW_REAL] >= 0.5);
    end_card();
}

void draw_last_card(AppState& s) {
    begin_card("last", ImVec2(0, 150), kFitCard);
    ImGui::TextUnformatted("Last order or close");
    ImGui::Separator();
    if (s.outcomes.empty()) {
        ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
        ImGui::TextUnformatted("No order yet.");
        ImGui::PopStyleColor();
    } else {
        ImGui::TextWrapped("%s", s.outcomes.back().c_str());
    }
    end_card();
}

void draw_price_card(const Market& m, bool fresh, double market_age) {
    begin_card("price", ImVec2(0, 120), kFitCard);
    ImGui::Text("Price from MT5 (%s)", m.symbol.empty() ? "-" : m.symbol.c_str());
    ImGui::Separator();
    if (!fresh) {
        ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
        ImGui::TextUnformatted("No price from MT5 yet.");
        ImGui::PopStyleColor();
    } else {
        ImGui::Text("Bid  %.3f", m.bid);
        ImGui::Text("Ask  %.3f", m.ask);
        ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
        ImGui::Text("Last price update %d s ago", static_cast<int>(market_age));
        ImGui::PopStyleColor();
    }
    end_card();
}

// One row: the number box first, then "-" and "+" directly after it, with no gap between the three. Each button is 30%
// of the row's width and the box takes the rest. The buttons are 30% taller than the box, and the box is centred
// against them. The box has no built-in buttons (step 0).
void step_box(const char* id, double* value, double step, const char* format) {
    ImGui::SetWindowFontScale(1.15f);
    const float box_h = ImGui::GetFrameHeight();
    const float button_h = box_h * 1.3f;
    const float row_w = ImGui::GetContentRegionAvail().x;
    const float button_w = row_w * 0.30f;
    // A little less than the rest of the row, so the last button never wraps to the next line.
    const float box_w = row_w - 2.0f * button_w - 2.0f;
    const float top = ImGui::GetCursorPosY();
    ImGui::PushStyleVar(ImGuiStyleVar_ItemSpacing, ImVec2(0.0f, ImGui::GetStyle().ItemSpacing.y));
    ImGui::PushID(id);
    ImGui::SetCursorPosY(top + (button_h - box_h) * 0.5f);
    ImGui::SetNextItemWidth(box_w);
    ImGui::InputDouble("##box", value, 0.0, 0.0, format);
    ImGui::SameLine();
    ImGui::SetCursorPosY(top);
    if (ImGui::Button("-", ImVec2(button_w, button_h))) *value -= step;
    ImGui::SameLine();
    if (ImGui::Button("+", ImVec2(button_w, button_h))) *value += step;
    ImGui::PopID();
    ImGui::PopStyleVar();
    ImGui::SetWindowFontScale(1.0f);
}

void draw_order_card(AppState& s, const Market& m, bool fresh, int running) {
    begin_card("order", ImVec2(0, 360), kFitCard);
    ImGui::TextUnformatted("Order");
    ImGui::Separator();
    // Each label sits above its box, so a long label wraps inside the card. The boxes are taller and their text is
    // larger; their - and + buttons grow with the box height.
    ImGui::PushStyleVar(ImGuiStyleVar_FramePadding, ImVec2(12, 10));
    ImGui::TextUnformatted("Volume (lots)");
    step_box("volume", &s.volume, 0.01, "%.2f");
    ImGui::TextWrapped("Stop loss, dollars from the price (0 = no stop)");
    step_box("stop", &s.stop, 1.0, "%.2f");
    ImGui::TextWrapped("Take profit, dollars from the price (0 = no take)");
    step_box("take", &s.take, 1.0, "%.2f");
    ImGui::PopStyleVar();

    const bool valid = s.volume >= 0.01 && s.stop >= 0 && s.take >= 0;
    ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
    if (running == 0) {
        ImGui::TextWrapped("Nothing is marked, so orders stay off. Closing still works.");
    } else if (!valid) {
        ImGui::TextWrapped("Enter the volume (at least 0.01), and the stop and take in dollars (0 = none).");
    } else if (!fresh) {
        ImGui::TextWrapped("No price yet: the order is still sent, and NativeOrderEA takes it when it runs.");
    } else {
        char preview[320];
        std::snprintf(preview, sizeof preview,
                      "BUY sends stop %s and take %s (from the ask %.3f). SELL sends stop %s and take %s (from the bid %.3f).",
                      s.stop > 0 ? price_text(m.ask - s.stop).c_str() : "none",
                      s.take > 0 ? price_text(m.ask + s.take).c_str() : "none", m.ask,
                      s.stop > 0 ? price_text(m.bid + s.stop).c_str() : "none",
                      s.take > 0 ? price_text(m.bid - s.take).c_str() : "none", m.bid);
        ImGui::TextWrapped("%s", preview);
    }
    ImGui::PopStyleColor();

    const bool can_order = running != 0 && valid;
    const float half = (ImGui::GetContentRegionAvail().x - ImGui::GetStyle().ItemSpacing.x) / 2.0f;
    ImGui::BeginDisabled(!can_order);
    ImGui::PushStyleVar(ImGuiStyleVar_FrameBorderSize, 2.0f);
    ImGui::PushStyleColor(ImGuiCol_Text, Colors::ok);
    ImGui::PushStyleColor(ImGuiCol_Border, Colors::ok);
    if (ImGui::Button("BUY", ImVec2(half, 36))) {
        const Reply r = s.hub.send_order(kSideBuy, s.volume, s.stop, s.take);
        say(s, r.status == 200 ? "buy queued: waiting for the EA" : r.message, r.status != 200);
    }
    ImGui::PopStyleColor(2);
    ImGui::SameLine();
    ImGui::PushStyleColor(ImGuiCol_Text, Colors::bad);
    ImGui::PushStyleColor(ImGuiCol_Border, Colors::bad);
    if (ImGui::Button("SELL", ImVec2(half, 36))) {
        const Reply r = s.hub.send_order(kSideSell, s.volume, s.stop, s.take);
        say(s, r.status == 200 ? "sell queued: waiting for the EA" : r.message, r.status != 200);
    }
    ImGui::PopStyleColor(2);
    ImGui::PopStyleVar();
    ImGui::EndDisabled();

    if (!s.message.empty()) {
        ImGui::PushStyleColor(ImGuiCol_Text, s.message_is_error ? Colors::bad : Colors::ok);
        ImGui::TextWrapped("%s", s.message.c_str());
        ImGui::PopStyleColor();
    }
    end_card();
}

void draw_open(AppState& s, const Market& m) {
    const std::vector<OpenTrade> open = s.hub.bridge().read_open();
    begin_card("open", ImVec2(0, 260));
    ImGui::Text("Open orders: %zu", open.size());
    ImGui::SameLine(ImGui::GetContentRegionMax().x - 110);
    if (ImGui::Button("Close all", ImVec2(110, 0))) close_all(s);
    ImGui::Separator();
    if (ImGui::BeginTable("open", 10, ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY,
                          ImVec2(0, 180))) {
        ImGui::TableSetupColumn("Ticket");
        ImGui::TableSetupColumn("Side");
        ImGui::TableSetupColumn("Lots");
        ImGui::TableSetupColumn("Opened");
        ImGui::TableSetupColumn("Price");
        ImGui::TableSetupColumn("Now");
        ImGui::TableSetupColumn("Stop");
        ImGui::TableSetupColumn("Take");
        ImGui::TableSetupColumn("Profit");
        ImGui::TableSetupColumn("");
        ImGui::TableHeadersRow();
        for (const OpenTrade& t : open) {
            const double now = t.side == kSideBuy ? m.bid : m.ask;   // a buy closes at the bid, a sell at the ask
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0);
            ImGui::Text("%lld", static_cast<long long>(t.ticket));
            ImGui::TableSetColumnIndex(1);
            ImGui::TextColored(t.side == kSideBuy ? Colors::ok : Colors::bad, "%s", side_name(t.side));
            ImGui::TableSetColumnIndex(2);
            ImGui::Text("%.2f", t.volume);
            ImGui::TableSetColumnIndex(3);
            ImGui::TextUnformatted(when_text(t.open_time).c_str());
            ImGui::TableSetColumnIndex(4);
            ImGui::Text("%.3f", t.open_price);
            ImGui::TableSetColumnIndex(5);
            ImGui::Text("%.3f", now);
            ImGui::TableSetColumnIndex(6);
            ImGui::TextUnformatted(price_text(t.sl).c_str());
            ImGui::TableSetColumnIndex(7);
            ImGui::TextUnformatted(price_text(t.tp).c_str());
            ImGui::TableSetColumnIndex(8);
            ImGui::TextColored(t.profit >= 0 ? Colors::ok : Colors::bad, "%+.2f", t.profit);
            ImGui::TableSetColumnIndex(9);
            ImGui::PushID(static_cast<int>(t.ticket));
            if (ImGui::SmallButton("Close")) {
                const Reply r = s.hub.send_close(t.ticket);
                say(s, r.status == 200 ? "close queued: waiting for the EA" : r.message, r.status != 200);
            }
            ImGui::PopID();
        }
        ImGui::EndTable();
    }
    end_card();
}

void draw_closed(AppState& s) {
    const std::vector<ClosedTrade> closed = s.hub.bridge().read_closed();
    begin_card("closed", ImVec2(0, 220));
    ImGui::Text("Closed orders: %zu", closed.size());
    ImGui::Separator();
    if (ImGui::BeginTable("closed", 10, ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY,
                          ImVec2(0, 150))) {
        ImGui::TableSetupColumn("Ticket");
        ImGui::TableSetupColumn("Side");
        ImGui::TableSetupColumn("Lots");
        ImGui::TableSetupColumn("Opened");
        ImGui::TableSetupColumn("Price");
        ImGui::TableSetupColumn("Closed");
        ImGui::TableSetupColumn("Close price");
        ImGui::TableSetupColumn("Profit");
        ImGui::TableSetupColumn("Stop");
        ImGui::TableSetupColumn("Take");
        ImGui::TableHeadersRow();
        for (auto it = closed.rbegin(); it != closed.rend(); ++it) {   // newest first
            ImGui::TableNextRow();
            ImGui::TableSetColumnIndex(0);
            ImGui::Text("%lld", static_cast<long long>(it->ticket));
            ImGui::TableSetColumnIndex(1);
            ImGui::TextColored(it->side == kSideBuy ? Colors::ok : Colors::bad, "%s", side_name(it->side));
            ImGui::TableSetColumnIndex(2);
            ImGui::Text("%.2f", it->volume);
            ImGui::TableSetColumnIndex(3);
            ImGui::TextUnformatted(when_text(it->open_time).c_str());
            ImGui::TableSetColumnIndex(4);
            ImGui::Text("%.3f", it->open_price);
            ImGui::TableSetColumnIndex(5);
            ImGui::TextUnformatted(when_text(it->close_time).c_str());
            ImGui::TableSetColumnIndex(6);
            ImGui::Text("%.3f", it->close_price);
            ImGui::TableSetColumnIndex(7);
            ImGui::TextColored(it->profit >= 0 ? Colors::ok : Colors::bad, "%+.2f", it->profit);
            ImGui::TableSetColumnIndex(8);
            ImGui::TextUnformatted(price_text(it->sl).c_str());
            ImGui::TableSetColumnIndex(9);
            ImGui::TextUnformatted(price_text(it->tp).c_str());
        }
        ImGui::EndTable();
    }
    end_card();
}

void draw_outcomes(AppState& s) {
    begin_card("outcomes", ImVec2(0, 170));
    ImGui::TextUnformatted("Outcomes from this window");
    ImGui::Separator();
    if (s.outcomes.empty()) {
        ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
        ImGui::TextUnformatted("No orders sent from this window yet.");
        ImGui::PopStyleColor();
    }
    for (auto it = s.outcomes.rbegin(); it != s.outcomes.rend(); ++it) ImGui::TextUnformatted(it->c_str());
    end_card();
}

void draw(AppState& s) {
    const ImGuiIO& io = ImGui::GetIO();
    ImGui::SetNextWindowPos(ImVec2(0, 0));
    ImGui::SetNextWindowSize(io.DisplaySize);
    ImGui::Begin("Gold orders", nullptr,
                 ImGuiWindowFlags_NoTitleBar | ImGuiWindowFlags_NoResize | ImGuiWindowFlags_NoMove |
                     ImGuiWindowFlags_NoCollapse);

    const Market m = s.hub.bridge().read_market();
    const Params p = s.hub.params();
    const double market_age = m.updated_us > 0 ? clock_seconds() - m.updated_us / 1e6 : -1.0;
    const bool fresh = market_age >= 0 && market_age <= 3.0;
    const int64_t hub_age = s.hub.bridge().hub_age_seconds();
    // The EA's trading switch and the marked account type: 0 nothing, 1 DEMO, 2 REAL (as the browser page reads them).
    const int running = p.values[P_TRADING_ENABLED] >= 0.5 ? static_cast<int>(p.values[P_ENVIRONMENT]) : 0;

    // Top row: the banner, and the hub and EA status.
    begin_card("banner", ImVec2(-330, 64));
    draw_banner(p, running);
    end_card();
    ImGui::SameLine();
    begin_card("status", ImVec2(0, 64));
    ImGui::Text("Hub: running (stamped %lld s ago)", static_cast<long long>(hub_age));
    ImGui::TextColored(fresh ? Colors::ok : Colors::bad, "MT5 EA: %s",
                       fresh ? "connected" : "not seen (attach NativeOrderEA to the chart)");
    end_card();

    // The two columns: account and last result on the left; price and order on the right.
    // The columns have no padding of their own, so each card is exactly as wide as its column.
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(0, 0));
    ImGui::BeginChild("left", ImVec2(340, 490), false, kFitCard);
    draw_account_card(s, p);
    draw_last_card(s);
    ImGui::EndChild();
    ImGui::SameLine();
    ImGui::BeginChild("right", ImVec2(0, 490), false, kFitCard);
    draw_price_card(m, fresh, market_age);
    draw_order_card(s, m, fresh, running);
    ImGui::EndChild();
    ImGui::PopStyleVar();

    // Full width: the open, closed and outcome lists.
    draw_open(s, m);
    draw_closed(s);
    draw_outcomes(s);

    ImGui::PushStyleColor(ImGuiCol_Text, Colors::dim);
    ImGui::TextUnformatted("Orders go to MT5 while an account type is marked. Closing always works.");
    ImGui::PopStyleColor();
    ImGui::End();
}

}  // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR command_line, int) {
    const bool test_block = command_line && std::wcsstr(command_line, L"--test") != nullptr;
    const std::wstring block = test_block ? L"Local\\NativeOrderBridgeV4Test" : L"Local\\NativeOrderBridgeV4";

    WNDCLASSEXW wc = {sizeof(wc), CS_CLASSDC, wnd_proc, 0, 0, instance, nullptr, nullptr, nullptr, nullptr,
                      L"GoldOrderApp", nullptr};
    RegisterClassExW(&wc);
    HWND hwnd = CreateWindowW(wc.lpszClassName, L"Gold orders", WS_OVERLAPPEDWINDOW, 100, 100, 1120, 960, nullptr,
                              nullptr, wc.hInstance, nullptr);
    if (!create_device(hwnd)) {
        cleanup_device();
        UnregisterClassW(wc.lpszClassName, wc.hInstance);
        return 1;
    }
    ShowWindow(hwnd, SW_SHOWDEFAULT);
    UpdateWindow(hwnd);

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    apply_theme();
    ImGui_ImplWin32_Init(hwnd);
    ImGui_ImplDX11_Init(g_device, g_context);

    AppState state;
    if (!state.hub.start(block)) say(state, "cannot open the order block: is the EA's DLL loaded?", true);
    state.api.set_handler([&state](const std::string& method, const std::string& path, const std::string& body) {
        return api_request(state, method, path, body);
    });
    if (!state.api.start(8793)) say(state, "the chart cannot reach this window: port 8793 is in use", true);

    timeBeginPeriod(1);
    bool done = false;
    while (!done) {
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
            if (msg.message == WM_QUIT) done = true;
        }
        if (done) break;

        ImGui_ImplDX11_NewFrame();
        ImGui_ImplWin32_NewFrame();
        ImGui::NewFrame();
        watch_control(state);
        update(state);
        state.api.pump();
        draw(state);
        ImGui::Render();

        const float clear[4] = {Theme::bg.x, Theme::bg.y, Theme::bg.z, 1.0f};
        g_context->OMSetRenderTargets(1, &g_rtv, nullptr);
        g_context->ClearRenderTargetView(g_rtv, clear);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
        g_swap->Present(0, 0);   // no wait for the monitor: the frame goes out at once
        Sleep(1);                // a short pause, so the loop does not use a whole core
    }

    timeEndPeriod(1);
    ImGui_ImplDX11_Shutdown();
    ImGui_ImplWin32_Shutdown();
    ImGui::DestroyContext();
    cleanup_device();
    DestroyWindow(hwnd);
    UnregisterClassW(wc.lpszClassName, wc.hInstance);
    return 0;
}
