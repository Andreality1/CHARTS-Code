#pragma once
// A small local HTTP interface for the order window. The chart server sends its order requests here, on 127.0.0.1
// only. Each request is answered on the window's UI thread, the only thread that uses the hub, so the window's
// rules and its screen always agree with what the chart asked.
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace g4 {

// A parsed JSON value. Objects keep their members in order.
struct JsonValue {
    enum Kind { kNull, kBool, kNumber, kString, kObject } kind = kNull;
    bool boolean = false;
    double number = 0.0;
    std::string text;
    std::vector<std::string> keys;     // object members: names and values, in the same order
    std::vector<JsonValue> values;

    const JsonValue* find(const std::string& key) const;
};

// Reads one JSON value. Returns false when the text is not valid JSON.
bool parse_json(const std::string& text, JsonValue& out);

struct ApiAnswer {
    int code = 200;
    std::string json;
};

class LocalApi {
public:
    using Handler = std::function<ApiAnswer(const std::string& method, const std::string& path, const std::string& body)>;

    ~LocalApi();
    void set_handler(Handler handler);   // set before start; the handler runs on the UI thread, inside pump()
    bool start(unsigned short port);     // false when the port is already in use
    void pump();                         // on the UI thread, once a frame: answers the requests waiting
    void stop();

private:
    struct Task;
    void serve();
    void handle_client(uintptr_t client);

    Handler handler_;
    uintptr_t listener_ = ~static_cast<uintptr_t>(0);
    bool running_ = false;
    void* thread_ = nullptr;
    struct Shared;
    Shared* shared_ = nullptr;
};

}  // namespace g4
