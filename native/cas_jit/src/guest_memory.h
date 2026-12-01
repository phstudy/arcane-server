/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/* The guest's address space: one host reservation of 2^kAddressBits bytes, guest address = offset into it (the JIT's
 * fastmem base). Nothing is accessible until committed, so a stray guest access faults instead of reading zeros; the
 * JIT then falls back to the checked accessors below, which report it. */
#pragma once

#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace cas_jit {

using u8 = std::uint8_t;
using u16 = std::uint16_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;

/* An error of the guest program (a bad access, an abort, a missing import): the battle engine cannot go on. */
struct GuestError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

class GuestMemory {
public:
    static constexpr int kAddressBits = 33;
    static constexpr u64 kSize = u64{1} << kAddressBits;
    static constexpr u64 kGranule = 0x10000;  // commit granularity: a multiple of every host's page size

    GuestMemory();
    ~GuestMemory();
    GuestMemory(const GuestMemory &) = delete;
    GuestMemory &operator=(const GuestMemory &) = delete;

    u8 *base() const { return base_; }
    /* Makes [addr, addr + len) readable and writable (zero-filled), rounded out to kGranule. Throws GuestError. */
    void commit(u64 addr, u64 len);
    bool mapped(u64 addr, u64 len) const;

    /* Checked accessors: GuestError on an address outside the committed ranges. */
    u8 *ptr(u64 addr, u64 len) const {
        if (!mapped(addr, len)) throw GuestError(fault_message(addr, len));
        return base_ + addr;
    }
    template <class T> T read(u64 addr) const {
        T v;
        std::memcpy(&v, ptr(addr, sizeof v), sizeof v);
        return v;
    }
    template <class T> void write(u64 addr, T v) { std::memcpy(ptr(addr, sizeof v), &v, sizeof v); }
    void write_bytes(u64 addr, const void *data, u64 len) {
        if (len) std::memcpy(ptr(addr, len), data, len);
    }
    /* A NUL-terminated guest string, at most `max` bytes. */
    std::string cstr(u64 addr, u64 max = 4096) const;

    static std::string fault_message(u64 addr, u64 len);

private:
    u8 *base_ = nullptr;
    std::vector<std::pair<u64, u64>> committed_;  // [start, end), sorted, disjoint
};

}  // namespace cas_jit
