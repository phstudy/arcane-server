/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/* The guest machine: guest memory, the guest C library (shim) and one program library loaded into it, and an AArch64
 * CPU (Dynarmic's JIT) to call their functions with. Guest layout:
 *
 *   kTls      the thread pointer (TPIDR_EL0) block; +0x28 is the stack-guard word Android code reads
 *   kTrap     the return stub host-started calls return to, then one stub per unresolved import
 *   kShimBase the guest C library     kLibBase the program library (the battle engine)
 *   kStack    the guest stack         kHeap.. the guest heap, committed on demand (HOSTCALL_MORECORE)
 */
#pragma once

#include <functional>
#include <initializer_list>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include "elf_loader.h"
#include "guest_memory.h"

namespace cas_jit {

struct MachineOptions {
    /* gettimeofday's answer in microseconds since the epoch, fixed for the whole run; unset: the host clock. With it
     * (and the deterministic guest allocator) one input gives the same output on every run and every host. */
    std::optional<std::int64_t> fixed_time_us;
    std::function<void(const std::string &)> log = [](const std::string &) {};
};

class Machine {
public:
    static constexpr u64 kTls = 0x2E000000, kTrap = 0x2F000000, kShimBase = 0x30000000, kLibBase = 0x40000000;
    static constexpr u64 kStack = 0x80000000, kStackSize = 0x800000;
    static constexpr u64 kHeap = 0x100000000, kHeapChunk = 0x4000000;
    static constexpr u64 kStackGuard = 0x5AFEC0DE5AFEC0DEULL;

    /* Loads the shim and the program library, runs both libraries' initialisers. Throws ElfError / GuestError. */
    Machine(const std::vector<u8> &shim, const std::vector<u8> &program, MachineOptions options = {});
    ~Machine();
    Machine(const Machine &) = delete;
    Machine &operator=(const Machine &) = delete;

    /* A defined symbol of the program, else of the shim; GuestError when neither defines it. */
    u64 symbol(const std::string &name) const;
    bool has_symbol(const std::string &name) const;
    /* Calls a guest function (up to 8 integer / pointer and 8 float arguments); returns x0. A guest error during the
     * call (fault, abort, missing import, undefined instruction) throws GuestError after the CPU stopped. */
    u64 call(u64 address, std::initializer_list<u64> ints = {}, std::initializer_list<float> floats = {},
             std::initializer_list<double> doubles = {});
    u64 call(const std::string &name, std::initializer_list<u64> ints = {}, std::initializer_list<float> floats = {},
             std::initializer_list<double> doubles = {}) {
        return call(symbol(name), ints, floats, doubles);
    }
    /* d0 of the last call (a double result). */
    double result_double() const;
    /* s0 of the last call (a float result). */
    float result_float() const;
    /* Copies bytes into a fresh guest malloc block (at least 1 byte); free it with call("free", {p}). */
    u64 put(const void *data, u64 len);

    GuestMemory &memory() { return *mem_; }
    const LoadedModule &shim() const { return shim_; }
    const LoadedModule &program() const { return program_; }
    /* The imports of the program the shim does not define (each a stub that fails the call naming it). */
    const std::vector<std::string> &missing_imports() const { return trap_names_; }

private:
    struct Cpu;
    u64 trap_stub(const std::string &name);
    void host_call();

    MachineOptions options_;
    std::unique_ptr<GuestMemory> mem_;
    std::unique_ptr<Cpu> cpu_;
    LoadedModule shim_, program_;
    std::vector<std::string> trap_names_;
    u64 heap_end_ = kHeap;
    u64 tpidr_ = kTls;
    std::optional<std::string> error_;
};

}  // namespace cas_jit
