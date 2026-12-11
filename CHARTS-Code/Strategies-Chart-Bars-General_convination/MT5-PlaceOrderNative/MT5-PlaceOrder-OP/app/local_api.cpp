// The window's local request interface: a small HTTP server on 127.0.0.1, and a minimal JSON reader for the bodies the
// chart sends. See local_api.h.
#include "local_api.h"

#include <winsock2.h>
#include <ws2tcpip.h>

#include <cctype>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <future>
#include <memory>
#include <mutex>
#include <thread>

namespace g4 {

// ---- JSON ----------------------------------------------------------------------------------------------------------

const JsonValue* JsonValue::find(const std::string& key) const {
    if (kind != kObject) return nullptr;
    for (size_t i = 0; i < keys.size(); ++i) {
        if (keys[i] == key) return &values[i];
    }
    return nullptr;
}

namespace {

struct Cursor {
    const char* p;
    const char* end;
};

void skip_ws(Cursor& c) {
    while (c.p < c.end && (*c.p == ' ' || *c.p == '\t' || *c.p == '\r' || *c.p == '\n')) ++c.p;
}

bool parse_string(Cursor& c, std::string& out) {
    if (c.p >= c.end || *c.p != '"') return false;
    ++c.p;
    while (c.p < c.end && *c.p != '"') {
        if (*c.p == '\\') {
            ++c.p;
            if (c.p >= c.end) return false;
            switch (*c.p) {
                case 'n': out += '\n'; break;
                case 't': out += '\t'; break;
                case 'r': out += '\r'; break;
                case 'u':
                    for (int i = 0; i < 4 && c.p + 1 < c.end; ++i) ++c.p;   // the four hex digits: not needed here
                    out += '?';
                    break;
                default: out += *c.p; break;
            }
            ++c.p;
        } else {
            out += *c.p++;
        }
    }
    if (c.p >= c.end) return false;
    ++c.p;   // the closing quote
    return true;
}

bool parse_value(Cursor& c, JsonValue& out, int depth) {
    if (depth > 8) return false;
    skip_ws(c);
    if (c.p >= c.end) return false;
    const char ch = *c.p;
    if (ch == '{') {
        ++c.p;
        out.kind = JsonValue::kObject;
        skip_ws(c);
        if (c.p < c.end && *c.p == '}') {
            ++c.p;
            return true;
        }
        for (;;) {
            skip_ws(c);
            std::string key;
            if (!parse_string(c, key)) return false;
            skip_ws(c);
            if (c.p >= c.end || *c.p != ':') return false;
            ++c.p;
            JsonValue value;
            if (!parse_value(c, value, depth + 1)) return false;
            out.keys.push_back(key);
            out.values.push_back(value);
            skip_ws(c);
            if (c.p >= c.end) return false;
            if (*c.p == ',') {
                ++c.p;
                continue;
            }
            if (*c.p == '}') {
                ++c.p;
                return true;
            }
            return false;
        }
    }
    if (ch == '"') {
        out.kind = JsonValue::kString;
        return parse_string(c, out.text);
    }
    if (c.end - c.p >= 4 && std::strncmp(c.p, "true", 4) == 0) {
        out.kind = JsonValue::kBool;
        out.boolean = true;
        c.p += 4;
        return true;
    }
    if (c.end - c.p >= 5 && std::strncmp(c.p, "false", 5) == 0) {
        out.kind = JsonValue::kBool;
        out.boolean = false;
        c.p += 5;
        return true;
    }
    if (c.end - c.p >= 4 && std::strncmp(c.p, "null", 4) == 0) {
        out.kind = JsonValue::kNull;
        c.p += 4;
        return true;
    }
    char* stop = nullptr;
    const double number = std::strtod(c.p, &stop);
    if (stop == c.p || stop > c.end) return false;
    out.kind = JsonValue::kNumber;
    out.number = number;
    c.p = stop;
    return true;
}

}  // namespace

bool parse_json(const std::string& text, JsonValue& out) {
    Cursor c{text.data(), text.data() + text.size()};
    if (!parse_value(c, out, 0)) return false;
    skip_ws(c);
    return c.p == c.end;
}

// ---- the server --------------------------------------------------------------------------------------------------

struct LocalApi::Task {
    std::string method;
    std::string path;
    std::string body;
    std::promise<ApiAnswer> answer;
};

struct LocalApi::Shared {
    std::mutex lock;
    std::deque<std::shared_ptr<Task>> tasks;
};

namespace {

const char* reason_phrase(int code) {
    switch (code) {
        case 200: return "OK";
        case 400: return "Bad Request";
        case 404: return "Not Found";
        case 409: return "Conflict";
        case 503: return "Service Unavailable";
        default: return "Error";
    }
}

void send_all(uintptr_t client, const std::string& data) {
    size_t sent = 0;
    while (sent < data.size()) {
        const int n = send(static_cast<SOCKET>(client), data.data() + sent, static_cast<int>(data.size() - sent), 0);
        if (n <= 0) return;
        sent += static_cast<size_t>(n);
    }
}

void send_answer(uintptr_t client, const ApiAnswer& answer) {
    std::string head = "HTTP/1.1 " + std::to_string(answer.code) + " " + reason_phrase(answer.code) + "\r\n";
    head += "Content-Type: application/json\r\n";
    head += "Content-Length: " + std::to_string(answer.json.size()) + "\r\n";
    head += "Cache-Control: no-store\r\nConnection: close\r\n\r\n";
    send_all(client, head + answer.json);
}

}  // namespace

LocalApi::~LocalApi() {
    stop();
}

void LocalApi::set_handler(Handler handler) {
    handler_ = std::move(handler);
}

bool LocalApi::start(unsigned short port) {
    WSADATA data;
    if (WSAStartup(MAKEWORD(2, 2), &data) != 0) return false;
    SOCKET listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (listener == INVALID_SOCKET) return false;
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);   // this computer only
    if (bind(listener, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0 || listen(listener, 8) != 0) {
        closesocket(listener);
        return false;
    }
    listener_ = static_cast<uintptr_t>(listener);
    shared_ = new Shared();
    running_ = true;
    thread_ = new std::thread([this] { serve(); });
    return true;
}

void LocalApi::serve() {
    while (running_) {
        const SOCKET client = accept(static_cast<SOCKET>(listener_), nullptr, nullptr);
        if (client == INVALID_SOCKET) {
            if (!running_) break;
            continue;
        }
        handle_client(static_cast<uintptr_t>(client));
        closesocket(client);
    }
}

void LocalApi::handle_client(uintptr_t client) {
    DWORD timeout_ms = 3000;
    setsockopt(static_cast<SOCKET>(client), SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout_ms),
               sizeof timeout_ms);
    std::string data;
    char chunk[4096];
    size_t header_end = std::string::npos;
    while (header_end == std::string::npos && data.size() < 16384) {
        const int n = recv(static_cast<SOCKET>(client), chunk, sizeof chunk, 0);
        if (n <= 0) return;
        data.append(chunk, static_cast<size_t>(n));
        header_end = data.find("\r\n\r\n");
    }
    if (header_end == std::string::npos) return;

    const std::string head = data.substr(0, header_end);
    const size_t line_end = head.find("\r\n");
    const std::string request_line = head.substr(0, line_end);
    const size_t first_space = request_line.find(' ');
    const size_t second_space = request_line.find(' ', first_space + 1);
    if (first_space == std::string::npos || second_space == std::string::npos) {
        send_answer(client, {400, "{\"error\":\"bad request\"}"});
        return;
    }
    const std::string method = request_line.substr(0, first_space);
    const std::string path = request_line.substr(first_space + 1, second_space - first_space - 1);

    size_t length = 0;
    size_t pos = line_end;
    while (pos != std::string::npos && pos < head.size()) {
        const size_t next = head.find("\r\n", pos + 2);
        const std::string line = head.substr(pos + 2, next == std::string::npos ? std::string::npos : next - pos - 2);
        if (line.size() > 15) {
            std::string name = line.substr(0, 15);
            for (char& ch : name) ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
            if (name == "content-length:") length = static_cast<size_t>(std::strtoul(line.c_str() + 15, nullptr, 10));
        }
        pos = next;
    }
    if (length > 65536) {
        send_answer(client, {400, "{\"error\":\"the request is too large\"}"});
        return;
    }
    while (data.size() < header_end + 4 + length) {
        const int n = recv(static_cast<SOCKET>(client), chunk, sizeof chunk, 0);
        if (n <= 0) break;
        data.append(chunk, static_cast<size_t>(n));
    }
    const std::string body = data.size() >= header_end + 4 ? data.substr(header_end + 4, length) : std::string();

    auto task = std::make_shared<Task>();
    task->method = method;
    task->path = path;
    task->body = body;
    std::future<ApiAnswer> answer = task->answer.get_future();
    {
        std::lock_guard<std::mutex> guard(shared_->lock);
        shared_->tasks.push_back(task);
    }
    if (answer.wait_for(std::chrono::seconds(5)) != std::future_status::ready) {
        send_answer(client, {503, "{\"error\":\"the order window is busy: try again\"}"});
        return;
    }
    send_answer(client, answer.get());
}

void LocalApi::pump() {
    if (!shared_) return;
    std::deque<std::shared_ptr<Task>> waiting;
    {
        std::lock_guard<std::mutex> guard(shared_->lock);
        waiting.swap(shared_->tasks);
    }
    for (const std::shared_ptr<Task>& task : waiting) {
        ApiAnswer result{404, "{\"error\":\"Not found.\"}"};
        if (handler_) {
            try {
                result = handler_(task->method, task->path, task->body);
            } catch (...) {
                result = {500, "{\"error\":\"the order window could not answer\"}"};
            }
        }
        task->answer.set_value(result);
    }
}

void LocalApi::stop() {
    if (!running_) return;
    running_ = false;
    closesocket(static_cast<SOCKET>(listener_));
    if (thread_) {
        static_cast<std::thread*>(thread_)->join();
        delete static_cast<std::thread*>(thread_);
        thread_ = nullptr;
    }
    delete shared_;
    shared_ = nullptr;
    WSACleanup();
}

}  // namespace g4
