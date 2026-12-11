// The order app: a Dear ImGui window on the layout-4 block, through the C++ hub (hub.h). It marks DEMO or REAL, places
// buys and sells, closes one order or all of them (Control alone closes all), and shows the EA's market, open trades,
// closed trades and the outcomes. Run "GoldOrderApp.exe --test" to use the test block instead of the live one.
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>

#include <cmath>
#include <cstdio>
#include <cwchar>
#include <string>
#include <vector>

#include "hub.h"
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

// ---- the app's state -----------------------------------------------------------------------------------------------

struct Colors {
    static constexpr ImVec4 ok{0.45f, 0.85f, 0.50f, 1.0f};
    static constexpr ImVec4 bad{1.0f, 0.45f, 0.40f, 1.0f};
    static constexpr ImVec4 dim{0.60f, 0.60f, 0.65f, 1.0f};
};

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
        if (r.kind == kKindClose) s.close_waiting = false;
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
}

void close_all(AppState& s) {
    const std::vector<OpenTrade> open = s.hub.bridge().read_open();
    if (open.empty()) {
        say(s, "there are no open orders to close", true);
        return;
    }
    s.close_queue.clear();
    for (const OpenTrade& t : open) s.close_queue.push_back(t.ticket);
    say(s, "closing " + std::to_string(open.size()) + " order(s), one at a time", false);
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

void set_mark(AppState& s, const char* name, bool on) {
    std::string error;
    if (!s.hub.set_params({{name, on ? 1.0 : 0.0}}, error)) say(s, error, true);
}

void draw_marks(AppState& s, const Params& p) {
    const char* label = p.values[P_ENVIRONMENT] == 1.0 ? "marked: DEMO" :
                        p.values[P_ENVIRONMENT] == 2.0 ? "marked: REAL" : "nothing is marked";
    ImGui::TextColored(p.values[P_TRADING_ENABLED] >= 0.5 ? Colors::ok : Colors::bad, "%s", label);
    bool run_demo = p.values[P_RUN_DEMO] >= 0.5, allow_demo = p.values[P_ALLOW_DEMO] >= 0.5;
    bool run_real = p.values[P_RUN_REAL] >= 0.5, allow_real = p.values[P_ALLOW_REAL] >= 0.5;
    if (ImGui::Checkbox("DEMO toggle", &run_demo)) set_mark(s, "run_demo", run_demo);
    ImGui::SameLine();
    if (ImGui::Checkbox("DEMO: allow orders", &allow_demo)) set_mark(s, "allow_demo", allow_demo);
    if (ImGui::Checkbox("REAL toggle", &run_real)) set_mark(s, "run_real", run_real);
    ImGui::SameLine();
    if (ImGui::Checkbox("REAL: allow orders", &allow_real)) set_mark(s, "allow_real", allow_real);
}

void draw_order(AppState& s, const Market& m) {
    ImGui::SetNextItemWidth(120);
    ImGui::InputDouble("Volume (lots)", &s.volume, 0.01, 0.1, "%.2f");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(120);
    ImGui::InputDouble("Stop ($)", &s.stop, 1.0, 5.0, "%.2f");
    ImGui::SameLine();
    ImGui::SetNextItemWidth(120);
    ImGui::InputDouble("Take ($)", &s.take, 1.0, 5.0, "%.2f");
    if (ImGui::Button("BUY  (at ask)", ImVec2(160, 36))) {
        const Reply r = s.hub.send_order(kSideBuy, s.volume, s.stop, s.take);
        say(s, r.status == 200 ? "buy queued: waiting for the EA" : r.message, r.status != 200);
    }
    ImGui::SameLine();
    if (ImGui::Button("SELL  (at bid)", ImVec2(160, 36))) {
        const Reply r = s.hub.send_order(kSideSell, s.volume, s.stop, s.take);
        say(s, r.status == 200 ? "sell queued: waiting for the EA" : r.message, r.status != 200);
    }
    ImGui::SameLine();
    if (ImGui::Button("Close all", ImVec2(120, 36))) close_all(s);
    ImGui::SameLine();
    ImGui::TextColored(Colors::dim, "bid %.3f  ask %.3f", m.bid, m.ask);
    if (!s.message.empty()) ImGui::TextColored(s.message_is_error ? Colors::bad : Colors::ok, "%s", s.message.c_str());
}

void draw_open(AppState& s, const Market& m) {
    const std::vector<OpenTrade> open = s.hub.bridge().read_open();
    ImGui::Text("Open orders: %zu", open.size());
    if (!ImGui::BeginTable("open", 7, ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY,
                           ImVec2(0, 170))) {
        return;
    }
    ImGui::TableSetupColumn("Ticket");
    ImGui::TableSetupColumn("Side");
    ImGui::TableSetupColumn("Lots");
    ImGui::TableSetupColumn("Open price");
    ImGui::TableSetupColumn("Price now");
    ImGui::TableSetupColumn("Profit");
    ImGui::TableSetupColumn("");
    ImGui::TableHeadersRow();
    for (const OpenTrade& t : open) {
        const double now = t.side == kSideBuy ? m.bid : m.ask;   // a buy closes at the bid, a sell at the ask
        ImGui::TableNextRow();
        ImGui::TableSetColumnIndex(0);
        ImGui::Text("%lld", static_cast<long long>(t.ticket));
        ImGui::TableSetColumnIndex(1);
        ImGui::Text("%s", side_name(t.side));
        ImGui::TableSetColumnIndex(2);
        ImGui::Text("%.2f", t.volume);
        ImGui::TableSetColumnIndex(3);
        ImGui::Text("%.3f", t.open_price);
        ImGui::TableSetColumnIndex(4);
        ImGui::Text("%.3f", now);
        ImGui::TableSetColumnIndex(5);
        ImGui::TextColored(t.profit >= 0 ? Colors::ok : Colors::bad, "%.2f", t.profit);
        ImGui::TableSetColumnIndex(6);
        ImGui::PushID(static_cast<int>(t.ticket));
        if (ImGui::SmallButton("Close")) {
            const Reply r = s.hub.send_close(t.ticket);
            say(s, r.status == 200 ? "close queued: waiting for the EA" : r.message, r.status != 200);
        }
        ImGui::PopID();
    }
    ImGui::EndTable();
}

void draw_closed(AppState& s) {
    const std::vector<ClosedTrade> closed = s.hub.bridge().read_closed();
    ImGui::Text("Closed trades (latest %zu)", closed.size());
    if (!ImGui::BeginTable("closed", 6, ImGuiTableFlags_Borders | ImGuiTableFlags_RowBg | ImGuiTableFlags_ScrollY,
                           ImVec2(0, 150))) {
        return;
    }
    ImGui::TableSetupColumn("Ticket");
    ImGui::TableSetupColumn("Side");
    ImGui::TableSetupColumn("Lots");
    ImGui::TableSetupColumn("Open");
    ImGui::TableSetupColumn("Close");
    ImGui::TableSetupColumn("Profit");
    ImGui::TableHeadersRow();
    for (auto it = closed.rbegin(); it != closed.rend(); ++it) {
        ImGui::TableNextRow();
        ImGui::TableSetColumnIndex(0);
        ImGui::Text("%lld", static_cast<long long>(it->ticket));
        ImGui::TableSetColumnIndex(1);
        ImGui::Text("%s", side_name(it->side));
        ImGui::TableSetColumnIndex(2);
        ImGui::Text("%.2f", it->volume);
        ImGui::TableSetColumnIndex(3);
        ImGui::Text("%.3f", it->open_price);
        ImGui::TableSetColumnIndex(4);
        ImGui::Text("%.3f", it->close_price);
        ImGui::TableSetColumnIndex(5);
        ImGui::TextColored(it->profit >= 0 ? Colors::ok : Colors::bad, "%.2f", it->profit);
    }
    ImGui::EndTable();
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
    ImGui::TextColored(fresh ? Colors::ok : Colors::bad, "%s  bid %.3f  ask %.3f  (%s)", m.symbol.c_str(), m.bid,
                       m.ask, fresh ? "live" : "no current price from the EA");
    ImGui::TextColored(Colors::dim, "EA heartbeat %u   EA version %u   hub last stamp %lld s ago   account %lld (%s)",
                       m.ea_heartbeat, m.ea_version, static_cast<long long>(hub_age),
                       static_cast<long long>(m.account), m.demo ? "demo" : "real");
    ImGui::Separator();
    draw_marks(s, p);
    ImGui::Separator();
    draw_order(s, m);
    ImGui::Separator();
    draw_open(s, m);
    ImGui::Separator();
    draw_closed(s);
    ImGui::Separator();
    ImGui::Text("Outcomes");
    ImGui::BeginChild("outcomes", ImVec2(0, 0), true);
    for (const std::string& line : s.outcomes) ImGui::TextUnformatted(line.c_str());
    ImGui::EndChild();
    ImGui::End();
}

}  // namespace

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR command_line, int) {
    const bool test_block = command_line && std::wcsstr(command_line, L"--test") != nullptr;
    const std::wstring block = test_block ? L"Local\\GoldOrderBridgeV4Test" : L"Local\\GoldOrderBridgeV4";

    WNDCLASSEXW wc = {sizeof(wc), CS_CLASSDC, wnd_proc, 0, 0, instance, nullptr, nullptr, nullptr, nullptr,
                      L"GoldOrderApp", nullptr};
    RegisterClassExW(&wc);
    HWND hwnd = CreateWindowW(wc.lpszClassName, L"Gold orders", WS_OVERLAPPEDWINDOW, 100, 100, 1040, 800, nullptr,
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
    ImGui::StyleColorsDark();
    ImGui_ImplWin32_Init(hwnd);
    ImGui_ImplDX11_Init(g_device, g_context);

    AppState state;
    if (!state.hub.start(block)) say(state, "cannot open the order block: is the EA's DLL loaded?", true);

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
        draw(state);
        ImGui::Render();

        const float clear[4] = {0.07f, 0.07f, 0.08f, 1.0f};
        g_context->OMSetRenderTargets(1, &g_rtv, nullptr);
        g_context->ClearRenderTargetView(g_rtv, clear);
        ImGui_ImplDX11_RenderDrawData(ImGui::GetDrawData());
        g_swap->Present(1, 0);
    }

    ImGui_ImplDX11_Shutdown();
    ImGui_ImplWin32_Shutdown();
    ImGui::DestroyContext();
    cleanup_device();
    DestroyWindow(hwnd);
    UnregisterClassW(wc.lpszClassName, wc.hInstance);
    return 0;
}
