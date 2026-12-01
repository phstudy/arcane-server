/*
 * SPDX-License-Identifier: GPL-3.0-only WITH additional permission (see main.cpp)
 * Copyright (C) the arcane-server contributors
 */
#include "protocol.h"

#include <cstring>
#include <string>
#include <vector>

namespace cas_jit {
namespace {

class Server {
public:
    Server(Machine &m, std::FILE *in, std::FILE *out) : m_(m), in_(in), out_(out) {}

    int run(int max_battles) {
        m_.call("Battle_SetMaxInstances", {static_cast<u64>(static_cast<u32>(max_battles))});
        scratch_ = m_.call("malloc", {64});
        std::vector<u8> buf;
        for (;;) {
            u32 len;
            if (!read_full(&len, 4)) return 0;
            if (len == 0) return 3;
            buf.resize(len);
            if (!read_full(buf.data(), len)) return 0;
            try {
                handle(buf[0], buf.data() + 1, len - 1);
            } catch (const GuestError &e) {
                std::string msg = std::string("cas_jit: ") + e.what();
                reply(1, msg.data(), msg.size());
                return 4;
            }
        }
    }

private:
    bool read_full(void *b, size_t n) { return std::fread(b, 1, n, in_) == n; }
    void write_full(const void *b, size_t n) {
        if (n && std::fwrite(b, 1, n, out_) != n) std::exit(2);
    }
    void reply(u8 status, const void *payload, size_t n) {
        u32 total = static_cast<u32>(n) + 1;
        write_full(&total, 4);
        write_full(&status, 1);
        write_full(payload, n);
        std::fflush(out_);
    }
    void ok() { reply(0, nullptr, 0); }

    static u64 id_arg(std::int32_t id) { return static_cast<u64>(static_cast<u32>(id)); }
    bool fatal(std::int32_t id) {
        if (!(m_.call("Battle_HadFatalError", {id_arg(id)}) & 0xFF)) return false;
        u64 p = m_.call("Battle_GetLastFatalError", {id_arg(id)});
        std::string s = p ? m_.memory().cstr(p) : "fatal error";
        reply(1, s.data(), s.size());
        return true;
    }
    void ok_unless_fatal(std::int32_t id) {
        if (!fatal(id)) ok();
    }
    /* Get*Buffer locks the battle until FinishedReadingBuffer: no other Battle_* call in between. */
    void reply_buffer(std::int32_t id, const char *getter) {
        if (fatal(id)) return;
        u64 p = m_.call(getter, {id_arg(id), scratch_});
        u64 n = m_.memory().read<u64>(scratch_);
        if (p)
            reply(0, m_.memory().ptr(p, n), n);
        else
            ok();
        m_.call("Battle_FinishedReadingBuffer", {id_arg(id)});
    }
    u64 put(const u8 *p, size_t n) { return m_.put(p, n); }

    void handle(u8 op, const u8 *p, size_t n) {
        auto i32 = [&](size_t off) { std::int32_t v; std::memcpy(&v, p + off, 4); return v; };
        static const size_t need[] = {0, 0, 0, 0, 5, 4, 5, 5, 24, 4, 16, 4, 4, 4};
        if (op == 0 || op > OP_MEM) {
            reply(1, "bad op", 6);
            return;
        }
        if (n < need[op]) {
            reply(1, "short request", 13);
            return;
        }
        std::int32_t id = n >= 4 ? i32(0) : -1;
        u64 uid = id_arg(id);
        switch (op) {
        case OP_VERSION: {
            auto v = static_cast<std::int32_t>(m_.call("Battle_GetVersion"));
            reply(0, &v, 4);
            break;
        }
        case OP_SCRIPT:
            if (script_) m_.call("free", {script_});
            script_ = put(p, n);
            script_len_ = n;
            ok();
            break;
        case OP_INIT: {
            u64 out = scratch_ + 16;
            if (!(m_.call("Battle_Init", {out}) & 0xFF)) {
                reply(1, "init failed", 11);
                break;
            }
            reply(0, m_.memory().ptr(out, 4), 4);
            break;
        }
        case OP_BOOTSTRAP: {
            u64 b = put(p + 5, n - 5);
            m_.call("Battle_Bootstrap", {uid, script_, script_len_, b, n - 5, p[4] != 0});
            m_.call("free", {b});
            ok_unless_fatal(id);
            break;
        }
        case OP_BEGIN:
            m_.call("Battle_Begin", {uid});
            ok_unless_fatal(id);
            break;
        case OP_MESSAGE: {
            u64 msg = put(p + 5, n - 5);
            m_.call("Battle_HandlePlayerMessage", {uid, p[4], msg, 0, n - 5});
            m_.call("free", {msg});
            ok_unless_fatal(id);
            break;
        }
        case OP_FORFEIT:
            m_.call("Battle_HandlePlayerForfeit", {uid, p[4]});
            ok_unless_fatal(id);
            break;
        case OP_UPDATE: {
            float dt, udt;
            std::int64_t now;
            std::memcpy(&dt, p + 4, 4);
            std::memcpy(&udt, p + 8, 4);
            std::memcpy(&now, p + 16, 8);
            m_.call("Battle_UpdateWithFlags", {uid, static_cast<u64>(static_cast<u32>(i32(12))),
                                               static_cast<u64>(now)}, {dt, udt});
            reply_buffer(id, "Battle_GetUpdateResultBuffer");
            break;
        }
        case OP_CATCHUP: reply_buffer(id, "Battle_GetCatchUpBuffer"); break;
        case OP_SETVALUE: {
            std::int64_t v;
            std::memcpy(&v, p + 8, 8);
            m_.call("Battle_SetBattleValue", {uid, static_cast<u64>(static_cast<u32>(i32(4))), static_cast<u64>(v)});
            ok_unless_fatal(id);
            break;
        }
        case OP_SHUTDOWN:
            m_.call("Battle_Shutdown", {uid});
            ok();
            break;
        case OP_ISV2: {
            u8 v = m_.call("Battle_IsV2", {uid}) & 0xFF;
            reply(0, &v, 1);
            break;
        }
        case OP_MEM: {
            auto v = static_cast<u32>(m_.call("Battle_GetTotalMem", {uid}));
            reply(0, &v, 4);
            break;
        }
        default: reply(1, "bad op", 6);
        }
    }

    Machine &m_;
    std::FILE *in_, *out_;
    u64 scratch_ = 0, script_ = 0, script_len_ = 0;
};

}  // namespace

int serve(Machine &machine, std::FILE *in, std::FILE *out, int max_battles) {
    Server s(machine, in, out);
    try {
        return s.run(max_battles);
    } catch (const GuestError &e) {
        std::fprintf(stderr, "cas_jit: %s\n", e.what());
        return 4;
    }
}

}  // namespace cas_jit
