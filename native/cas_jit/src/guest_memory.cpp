/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
#include "guest_memory.h"

#include <algorithm>
#include <cstdio>

#ifdef _WIN32
#include <windows.h>
#else
#include <sys/mman.h>
#endif

namespace cas_jit {

GuestMemory::GuestMemory() {
#ifdef _WIN32
    void *p = VirtualAlloc(nullptr, kSize, MEM_RESERVE, PAGE_NOACCESS);
    if (!p) throw std::runtime_error("cannot reserve the guest address space (VirtualAlloc)");
#else
    void *p = mmap(nullptr, kSize, PROT_NONE, MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0);
    if (p == MAP_FAILED) throw std::runtime_error("cannot reserve the guest address space (mmap)");
#endif
    base_ = static_cast<u8 *>(p);
}

GuestMemory::~GuestMemory() {
#ifdef _WIN32
    VirtualFree(base_, 0, MEM_RELEASE);
#else
    munmap(base_, kSize);
#endif
}

void GuestMemory::commit(u64 addr, u64 len) {
    u64 start = addr / kGranule * kGranule;
    u64 end = (addr + len + kGranule - 1) / kGranule * kGranule;
    if (end > kSize || end <= start) throw GuestError(fault_message(addr, len));
#ifdef _WIN32
    if (!VirtualAlloc(base_ + start, end - start, MEM_COMMIT, PAGE_READWRITE))
        throw GuestError("out of memory committing guest memory");
#else
    if (mprotect(base_ + start, end - start, PROT_READ | PROT_WRITE) != 0)
        throw GuestError("out of memory committing guest memory");
#endif
    committed_.emplace_back(start, end);
    std::sort(committed_.begin(), committed_.end());
    std::vector<std::pair<u64, u64>> merged;
    for (auto &r : committed_) {
        if (!merged.empty() && r.first <= merged.back().second)
            merged.back().second = std::max(merged.back().second, r.second);
        else
            merged.push_back(r);
    }
    committed_ = std::move(merged);
}

bool GuestMemory::mapped(u64 addr, u64 len) const {
    if (addr + len < addr) return false;
    auto it = std::upper_bound(committed_.begin(), committed_.end(), std::make_pair(addr, ~u64{0}));
    if (it == committed_.begin()) return false;
    --it;
    return addr >= it->first && addr + len <= it->second;
}

std::string GuestMemory::cstr(u64 addr, u64 max) const {
    std::string s;
    for (u64 i = 0; i < max; i++) {
        char c = static_cast<char>(*ptr(addr + i, 1));
        if (!c) break;
        s.push_back(c);
    }
    return s;
}

std::string GuestMemory::fault_message(u64 addr, u64 len) {
    char b[96];
    std::snprintf(b, sizeof b, "guest memory fault: %llu bytes at %#llx", static_cast<unsigned long long>(len),
                  static_cast<unsigned long long>(addr));
    return b;
}

}  // namespace cas_jit
