/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
#include "machine.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>

#include <dynarmic/interface/A64/a64.h>
#include <dynarmic/interface/A64/config.h>
#include <dynarmic/interface/exclusive_monitor.h>

#include "hostcalls.h"

namespace cas_jit {
namespace {

constexpr u32 movz_x8(u32 imm) { return 0xD2800008u | (imm << 5); }
constexpr u32 kSvc0 = 0xD4000001u, kRet = 0xD65F03C0u;
constexpr u64 kTrapFirst = Machine::kTrap + 0x100;
constexpr u64 kTrapSlots = (GuestMemory::kGranule - 0x100) / 16;
constexpr u64 kDcZvaBytes = 64;  // DCZID_EL0 = 4: blocks of 2^4 words

std::string hex(u64 v) {
    char b[24];
    std::snprintf(b, sizeof b, "%#llx", static_cast<unsigned long long>(v));
    return b;
}

}  // namespace

/* Dynarmic's callbacks. The JIT runs guest loads and stores straight against the reservation (fastmem); these run
 * only for what that cannot do (a faulting access, an exclusive store, a system instruction). Nothing may throw
 * through the JIT's frames: a guest error is recorded, the CPU halted, and Machine::call throws afterwards. */
struct Machine::Cpu final : Dynarmic::A64::UserCallbacks {
    explicit Cpu(Machine &machine) : m(machine) {
        Dynarmic::A64::UserConfig cfg{};
        cfg.callbacks = this;
        cfg.global_monitor = &monitor;
        cfg.tpidr_el0 = &m.tpidr_;
        cfg.tpidrro_el0 = &m.tpidr_;
        cfg.fastmem_pointer = reinterpret_cast<std::uintptr_t>(m.mem_->base());
        cfg.fastmem_address_space_bits = GuestMemory::kAddressBits;
        cfg.silently_mirror_fastmem = false;
        cfg.enable_cycle_counting = false;
        cfg.hook_data_cache_operations = true;  // DC ZVA zeroes memory
        jit = std::make_unique<Dynarmic::A64::Jit>(cfg);
    }

    void fail(const std::string &message) {
        if (!m.error_) m.error_ = message;
        jit->HaltExecution();
    }
    template <class T> T load(u64 a) {
        if (m.error_) return T{};
        if (!m.mem_->mapped(a, sizeof(T))) {
            fail(GuestMemory::fault_message(a, sizeof(T)) + " (read, pc " + hex(jit->GetPC()) + ")");
            return T{};
        }
        T v;
        std::memcpy(&v, m.mem_->base() + a, sizeof v);
        return v;
    }
    template <class T> void store(u64 a, T v) {
        if (m.error_) return;
        if (!m.mem_->mapped(a, sizeof(T))) {
            fail(GuestMemory::fault_message(a, sizeof(T)) + " (write, pc " + hex(jit->GetPC()) + ")");
            return;
        }
        std::memcpy(m.mem_->base() + a, &v, sizeof v);
    }

    std::optional<u32> MemoryReadCode(u64 a) override {
        if (!m.mem_->mapped(a, 4)) return std::nullopt;
        u32 v;
        std::memcpy(&v, m.mem_->base() + a, 4);
        return v;
    }
    u8 MemoryRead8(u64 a) override { return load<u8>(a); }
    u16 MemoryRead16(u64 a) override { return load<u16>(a); }
    u32 MemoryRead32(u64 a) override { return load<u32>(a); }
    u64 MemoryRead64(u64 a) override { return load<u64>(a); }
    Dynarmic::A64::Vector MemoryRead128(u64 a) override { return load<Dynarmic::A64::Vector>(a); }
    void MemoryWrite8(u64 a, u8 v) override { store(a, v); }
    void MemoryWrite16(u64 a, u16 v) override { store(a, v); }
    void MemoryWrite32(u64 a, u32 v) override { store(a, v); }
    void MemoryWrite64(u64 a, u64 v) override { store(a, v); }
    void MemoryWrite128(u64 a, Dynarmic::A64::Vector v) override { store(a, v); }
    // one guest thread: an exclusive store always succeeds
    bool MemoryWriteExclusive8(u64 a, u8 v, u8) override { store(a, v); return true; }
    bool MemoryWriteExclusive16(u64 a, u16 v, u16) override { store(a, v); return true; }
    bool MemoryWriteExclusive32(u64 a, u32 v, u32) override { store(a, v); return true; }
    bool MemoryWriteExclusive64(u64 a, u64 v, u64) override { store(a, v); return true; }
    bool MemoryWriteExclusive128(u64 a, Dynarmic::A64::Vector v, Dynarmic::A64::Vector) override {
        store(a, v);
        return true;
    }
    void InterpreterFallback(u64 pc, size_t) override { fail("unsupported instruction at pc " + hex(pc)); }
    void ExceptionRaised(u64 pc, Dynarmic::A64::Exception e) override {
        if (e == Dynarmic::A64::Exception::Yield || e == Dynarmic::A64::Exception::SendEvent ||
            e == Dynarmic::A64::Exception::SendEventLocal || e == Dynarmic::A64::Exception::WaitForEvent)
            return;
        if (e == Dynarmic::A64::Exception::NoExecuteFault)
            fail("guest jumped to unmapped address " + hex(pc));
        else
            fail("CPU exception " + std::to_string(static_cast<int>(e)) + " at pc " + hex(pc));
    }
    void DataCacheOperationRaised(Dynarmic::A64::DataCacheOperation op, u64 a) override {
        if (op != Dynarmic::A64::DataCacheOperation::ZeroByVA) return;
        a &= ~(kDcZvaBytes - 1);
        for (u64 i = 0; i < kDcZvaBytes; i += 8) store<u64>(a + i, 0);
    }
    void CallSVC(u32) override {
        if (m.error_) return;
        try {
            m.host_call();
        } catch (const std::exception &e) {
            fail(e.what());
        }
    }
    void AddTicks(u64) override {}
    u64 GetTicksRemaining() override { return u64{1} << 40; }
    u64 GetCNTPCT() override { return 0; }

    Machine &m;
    Dynarmic::ExclusiveMonitor monitor{1};
    std::unique_ptr<Dynarmic::A64::Jit> jit;
};

Machine::Machine(const std::vector<u8> &shim, const std::vector<u8> &program, MachineOptions options)
    : options_(std::move(options)), mem_(std::make_unique<GuestMemory>()) {
    mem_->commit(kTls, GuestMemory::kGranule);
    mem_->write<u64>(kTls + 0x28, kStackGuard);
    mem_->commit(kTrap, GuestMemory::kGranule);
    mem_->write<u32>(kTrap, movz_x8(HOSTCALL_RETURN));
    mem_->write<u32>(kTrap + 4, kSvc0);
    mem_->commit(kStack, kStackSize);

    shim_ = load_elf(*mem_, kShimBase, kLibBase - kShimBase, shim, [](const std::string &name) -> u64 {
        throw ElfError("the guest C library must not import anything, but imports " + name);
    });
    program_ = load_elf(*mem_, kLibBase, kStack - kLibBase, program, [this](const std::string &name) {
        auto it = shim_.exports.find(name);
        return it != shim_.exports.end() ? it->second : trap_stub(name);
    });
    for (const char *needed : {"__heap_cur", "__heap_end", "__engine_phdr_info", "malloc", "free"})
        if (!shim_.exports.count(needed)) throw ElfError(std::string("the guest C library lacks ") + needed);
    mem_->write<u64>(shim_.exports.at("__heap_cur"), kHeap);
    mem_->write<u64>(shim_.exports.at("__heap_end"), kHeap);
    u64 info = shim_.exports.at("__engine_phdr_info");
    mem_->write<u64>(info, kLibBase);
    mem_->write<u64>(info + 8, 0);
    mem_->write<u64>(info + 16, program_.phdr);
    mem_->write<u16>(info + 24, program_.phnum);

    cpu_ = std::make_unique<Cpu>(*this);
    for (u64 f : shim_.init) call(f);
    for (u64 f : program_.init) call(f);
}

Machine::~Machine() = default;

u64 Machine::trap_stub(const std::string &name) {
    u64 i = trap_names_.size();
    if (i >= kTrapSlots) throw ElfError("too many unresolved imports");
    u64 a = kTrapFirst + i * 16;
    mem_->write<u32>(a, movz_x8(static_cast<u32>(HOSTCALL_MISSING_IMPORT + i)));
    mem_->write<u32>(a + 4, kSvc0);
    mem_->write<u32>(a + 8, kRet);
    trap_names_.push_back(name);
    return a;
}

bool Machine::has_symbol(const std::string &name) const {
    return program_.exports.count(name) || shim_.exports.count(name);
}

u64 Machine::symbol(const std::string &name) const {
    if (auto it = program_.exports.find(name); it != program_.exports.end()) return it->second;
    if (auto it = shim_.exports.find(name); it != shim_.exports.end()) return it->second;
    throw GuestError("no symbol " + name + " in the program library");
}

u64 Machine::call(u64 address, std::initializer_list<u64> ints, std::initializer_list<float> floats,
                  std::initializer_list<double> doubles) {
    auto &jit = *cpu_->jit;
    if (ints.size() > 8 || floats.size() + doubles.size() > 8) throw GuestError("too many arguments");
    size_t i = 0;
    for (u64 v : ints) jit.SetRegister(i++, v);
    i = 0;
    for (float f : floats) {
        u32 b;
        std::memcpy(&b, &f, 4);
        jit.SetVector(i++, {b, 0});
    }
    for (double dv : doubles) {
        u64 b;
        std::memcpy(&b, &dv, 8);
        jit.SetVector(i++, {b, 0});
    }
    jit.SetSP(kStack + kStackSize - 0x100);
    jit.SetRegister(30, kTrap);
    jit.SetPC(address);
    error_.reset();
    jit.Run();
    if (error_) {
        std::string e = *error_;
        error_.reset();
        throw GuestError(e);
    }
    return jit.GetRegister(0);
}

double Machine::result_double() const {
    u64 b = cpu_->jit->GetVector(0)[0];
    double d;
    std::memcpy(&d, &b, 8);
    return d;
}

float Machine::result_float() const {
    u32 b = static_cast<u32>(cpu_->jit->GetVector(0)[0]);
    float f;
    std::memcpy(&f, &b, 4);
    return f;
}

u64 Machine::put(const void *data, u64 len) {
    u64 p = call("malloc", {len ? len : 1});
    if (!p) throw GuestError("guest heap exhausted");
    mem_->write_bytes(p, data, len);
    return p;
}

void Machine::host_call() {
    auto &jit = *cpu_->jit;
    u64 n = jit.GetRegister(8), x0 = jit.GetRegister(0), x1 = jit.GetRegister(1);
    auto d = [&](size_t r) {
        u64 b = jit.GetVector(r)[0];
        double v;
        std::memcpy(&v, &b, 8);
        return v;
    };
    auto ret_d = [&](double v) {
        u64 b;
        std::memcpy(&b, &v, 8);
        jit.SetVector(0, {b, 0});
    };
    switch (n) {
    case HOSTCALL_RETURN: jit.HaltExecution(); return;
    case HOSTCALL_LOG: options_.log(mem_->cstr(x0)); return;
    case HOSTCALL_ABORT: throw GuestError("engine abort: " + mem_->cstr(x0));
    case HOSTCALL_GETTIMEOFDAY: {
        std::int64_t us = options_.fixed_time_us
                              ? *options_.fixed_time_us
                              : std::chrono::duration_cast<std::chrono::microseconds>(
                                    std::chrono::system_clock::now().time_since_epoch()).count();
        if (x0) {
            mem_->write<std::int64_t>(x0, us / 1000000);
            mem_->write<std::int64_t>(x0 + 8, us % 1000000);
        }
        jit.SetRegister(0, 0);
        return;
    }
    case HOSTCALL_MORECORE: {
        u64 end = (std::max(x0, heap_end_) + std::max(x1, kHeapChunk) + GuestMemory::kGranule - 1) /
                  GuestMemory::kGranule * GuestMemory::kGranule;
        if (x0 != heap_end_ || end > GuestMemory::kSize) {
            jit.SetRegister(0, 0);
            return;
        }
        mem_->commit(heap_end_, end - heap_end_);
        heap_end_ = end;
        jit.SetRegister(0, end);
        return;
    }
    case HOSTCALL_SIN: ret_d(std::sin(d(0))); return;
    case HOSTCALL_COS: ret_d(std::cos(d(0))); return;
    case HOSTCALL_TAN: ret_d(std::tan(d(0))); return;
    case HOSTCALL_ASIN: ret_d(std::asin(d(0))); return;
    case HOSTCALL_ACOS: ret_d(std::acos(d(0))); return;
    case HOSTCALL_ATAN: ret_d(std::atan(d(0))); return;
    case HOSTCALL_ATAN2: ret_d(std::atan2(d(0), d(1))); return;
    case HOSTCALL_EXP: ret_d(std::exp(d(0))); return;
    case HOSTCALL_LOGARITHM: ret_d(std::log(d(0))); return;
    case HOSTCALL_POW: ret_d(std::pow(d(0), d(1))); return;
    case HOSTCALL_FMOD: ret_d(std::fmod(d(0), d(1))); return;
    default: break;
    }
    if (n >= HOSTCALL_MISSING_IMPORT && n - HOSTCALL_MISSING_IMPORT < trap_names_.size())
        throw GuestError("the engine called " + trap_names_[n - HOSTCALL_MISSING_IMPORT] +
                         ", which cas_jit's guest C library (native/cas_jit/guest/shim.c) does not provide");
    throw GuestError("unknown host call " + std::to_string(n));
}

}  // namespace cas_jit
