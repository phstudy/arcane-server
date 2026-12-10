/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/*
 * cas_jit's unit tests: guest memory, the ELF loader, the guest C library's functions run in the JIT (checked against
 * the host's C library), guest errors, and the synthetic engine (guest/test_engine.c) run natively and in the JIT,
 * which must agree byte for byte; with a fixed clock two runs agree too.
 *
 *   cas_jit_tests SHIM.so TEST_ENGINE.so      (build.py test)
 */
#include <cctype>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <iterator>
#include <limits>
#include <memory>
#include <random>
#include <string>
#include <vector>

#include "machine.h"

using namespace cas_jit;

extern "C" {
int native_Battle_GetVersion(void);
void native_Battle_SetMaxInstances(int);
bool native_Battle_HadFatalError(int);
const char *native_Battle_GetLastFatalError(int);
bool native_Battle_Init(int *);
void native_Battle_Shutdown(int);
void native_Battle_Bootstrap(int, uint8_t *, size_t, uint8_t *, size_t, bool);
void native_Battle_Begin(int);
void native_Battle_HandlePlayerMessage(int, uint8_t, uint8_t *, size_t, size_t);
void native_Battle_HandlePlayerForfeit(int, uint8_t);
void native_Battle_SetBattleValue(int, int32_t, int64_t);
void native_Battle_UpdateWithFlags(int, float, float, int32_t, int64_t);
uint8_t *native_Battle_GetUpdateResultBuffer(int, size_t *);
uint8_t *native_Battle_GetCatchUpBuffer(int, size_t *);
void native_Battle_FinishedReadingBuffer(int);
uint32_t native_Battle_GetTotalMem(int);
bool native_Battle_IsV2(int);
}

static std::vector<u8> g_shim, g_engine;
static int g_failures, g_checks;

#define CHECK(cond)                                                                       \
    do {                                                                                  \
        g_checks++;                                                                       \
        if (!(cond)) {                                                                    \
            g_failures++;                                                                 \
            std::fprintf(stderr, "  FAILED %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
        }                                                                                 \
    } while (0)
#define CHECK_EQ(a, b)                                                                                   \
    do {                                                                                                 \
        g_checks++;                                                                                      \
        auto va_ = (a);                                                                                  \
        auto vb_ = (b);                                                                                  \
        if (!(va_ == vb_)) {                                                                             \
            g_failures++;                                                                                \
            std::fprintf(stderr, "  FAILED %s:%d: %s == %s\n", __FILE__, __LINE__, #a, #b);              \
        }                                                                                                \
    } while (0)

template <class E, class F> static std::string error_of(F f) {
    try {
        f();
    } catch (const E &e) {
        return e.what();
    }
    return "";
}

static bool contains(const std::string &s, const std::string &part) { return s.find(part) != std::string::npos; }

static std::vector<u8> read_file(const char *path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) {
        std::fprintf(stderr, "cannot read %s\n", path);
        std::exit(2);
    }
    return {std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
}

static std::unique_ptr<Machine> machine(std::optional<std::int64_t> fixed_time_us = 1'700'000'000'000'000) {
    MachineOptions o;
    o.fixed_time_us = fixed_time_us;
    return std::make_unique<Machine>(g_shim, g_engine, o);
}

// ---- guest memory -----------------------------------------------------------------------------------------------

static void test_guest_memory() {
    GuestMemory mem;
    CHECK(!mem.mapped(0x10000, 1));
    mem.commit(0x10010, 4);  // rounds out to whole granules
    CHECK(mem.mapped(0x10000, GuestMemory::kGranule));
    CHECK(!mem.mapped(0x10000, GuestMemory::kGranule + 1));
    CHECK(!mem.mapped(0, 1));
    mem.commit(0x20000, GuestMemory::kGranule);  // adjacent ranges merge
    CHECK(mem.mapped(0x1FFF0, 0x20));
    mem.write<u64>(0x10008, 0x1122334455667788ULL);
    CHECK_EQ(mem.read<u64>(0x10008), 0x1122334455667788ULL);
    CHECK(contains(error_of<GuestError>([&] { mem.read<u32>(0x40000); }), "guest memory fault: 4 bytes at 0x40000"));
    CHECK(!error_of<GuestError>([&] { mem.commit(GuestMemory::kSize - 8, 16); }).empty());
    mem.write_bytes(0x10100, "abc", 4);
    CHECK_EQ(mem.cstr(0x10100), std::string("abc"));
}

// ---- ELF loader -------------------------------------------------------------------------------------------------

static void test_loader_rejects_bad_files() {
    auto load = [](std::vector<u8> image) {
        return error_of<ElfError>([&] {
            GuestMemory mem;
            load_elf(mem, 0x40000000, 0x40000000, image, [](const std::string &) { return u64{0}; });
        });
    };
    CHECK_EQ(load({'n', 'o', 'p', 'e'}), std::string("not an ELF file"));
    auto wrong_machine = g_shim;
    wrong_machine[18] = 62;  // EM_X86_64
    CHECK(contains(load(wrong_machine), "not an AArch64"));
    auto exec = g_shim;
    exec[16] = 2;  // ET_EXEC
    CHECK(contains(load(exec), "not a shared object"));
    CHECK(contains(load(std::vector<u8>(g_shim.begin(), g_shim.begin() + 100)), "truncated"));
    CHECK(contains(load(std::vector<u8>(g_shim.begin(), g_shim.begin() + g_shim.size() / 2)), "PT_LOAD"));
    // a library that does not fit its region
    CHECK(contains(error_of<ElfError>([&] {
                       GuestMemory mem;
                       load_elf(mem, 0x40000000, 0x1000, g_engine, [](const std::string &) { return u64{0}; });
                   }), "does not fit"));
}

static void test_loader_links_the_engine_against_the_shim() {
    auto m = machine();
    CHECK(m->program().exports.count("Battle_UpdateWithFlags"));
    CHECK(m->program().exports.count("Battle_GetVersion"));
    CHECK(!m->program().exports.count("malloc"));
    CHECK(m->shim().exports.count("malloc"));
    bool imports_malloc = false;
    for (auto &n : m->program().imports) imports_malloc |= n == "malloc";
    CHECK(imports_malloc);
    // the one import the shim lacks is a stub that names itself
    CHECK_EQ(m->missing_imports(), std::vector<std::string>{"cas_jit_test_missing_import"});
    // the engine's constructor (DT_INIT_ARRAY) ran
    CHECK_EQ(static_cast<int>(m->call("Battle_GetVersion")), 7001);
    CHECK(m->program().phnum > 0 && m->program().phdr == Machine::kLibBase + 64);  // right after the ELF header
    // the stack guard the engine's functions check lives at TPIDR_EL0 + 0x28
    CHECK_EQ(m->memory().read<u64>(Machine::kTls + 0x28), Machine::kStackGuard);
}

// ---- the guest C library, run in the JIT --------------------------------------------------------------------------

static void test_shim_memory_functions() {
    auto m = machine();
    const u64 n = 300;
    u64 a = m->call("malloc", {n}), b = m->call("malloc", {n});
    std::vector<u8> src(n), host(n);
    for (u64 i = 0; i < n; i++) src[i] = static_cast<u8>(i * 7 + 3);
    for (u64 len : {0, 1, 3, 4, 7, 8, 9, 15, 16, 17, 64, 255}) {
        for (u64 off : {0, 1, 5}) {
            // memcpy
            m->memory().write_bytes(a, src.data(), n);
            m->memory().write_bytes(b, std::vector<u8>(n, 0xEE).data(), n);
            m->call("memcpy", {b + off, a, len});
            host.assign(n, 0xEE);
            std::memcpy(host.data() + off, src.data(), len);
            CHECK(std::memcmp(m->memory().ptr(b, n), host.data(), n) == 0);
            // memmove, overlapping both ways
            for (int dir : {1, -1}) {
                m->memory().write_bytes(a, src.data(), n);
                host = src;
                u64 from = dir > 0 ? 10 : 10 + off, to = dir > 0 ? 10 + off : 10;
                m->call("memmove", {a + to, a + from, len});
                std::memmove(host.data() + to, host.data() + from, len);
                CHECK(std::memcmp(m->memory().ptr(a, n), host.data(), n) == 0);
            }
            // memset
            m->memory().write_bytes(a, src.data(), n);
            host = src;
            m->call("memset", {a + off, 0x1AB, len});
            std::memset(host.data() + off, 0x1AB, len);
            CHECK(std::memcmp(m->memory().ptr(a, n), host.data(), n) == 0);
            // memcmp: equal, and a difference at the end
            m->memory().write_bytes(a, src.data(), n);
            m->memory().write_bytes(b, src.data(), n);
            CHECK_EQ(m->call("memcmp", {a, b, len}) & 0xFFFFFFFF, 0u);
            if (len) {
                m->memory().write<u8>(b + len - 1, static_cast<u8>(src[len - 1] + 1));
                CHECK(static_cast<std::int32_t>(m->call("memcmp", {a, b, len})) < 0);
            }
        }
    }
    u64 s = m->put("hello\0", 6), t = m->put("help\0", 5);
    CHECK_EQ(m->call("strlen", {s}), 5u);
    CHECK(static_cast<std::int32_t>(m->call("strcmp", {s, t})) < 0);
    CHECK_EQ(static_cast<std::int32_t>(m->call("strncmp", {s, t, 3})), 0);
    CHECK_EQ(m->call("memchr", {s, 'l', 5}), s + 2);
    CHECK_EQ(m->call("memchr", {s, 'z', 5}), 0u);
}

static void test_shim_allocator() {
    auto m = machine();
    u64 a = m->call("malloc", {40});
    CHECK(a % 16 == 0);
    m->call("free", {a});
    CHECK_EQ(m->call("malloc", {33}), a);  // same size class: the freed block comes back
    u64 b = m->call("malloc", {10});
    m->memory().write_bytes(b, "0123456789", 10);
    u64 c = m->call("realloc", {b, 5000});
    CHECK(c != b);
    CHECK(std::memcmp(m->memory().ptr(c, 10), "0123456789", 10) == 0);
    u64 z = m->call("calloc", {100, 3});
    bool zero = true;
    for (u64 i = 0; i < 300; i++) zero &= m->memory().read<u8>(z + i) == 0;
    CHECK(zero);
    CHECK_EQ(m->call("calloc", {~u64{0} / 2, 4}), 0u);  // overflow
    // heap growth: more than one host chunk at once
    u64 big = m->call("malloc", {3 * Machine::kHeapChunk});
    CHECK(big != 0);
    m->memory().write<u8>(big + 3 * Machine::kHeapChunk - 1, 1);
    // the heap ends at the guest address space's end
    CHECK_EQ(m->call("malloc", {u64{8} << 30}), 0u);
}

static std::string guest_format(Machine &m, const char *fmt, std::initializer_list<u64> ints,
                                std::initializer_list<double> doubles = {}) {
    u64 buf = m.call("malloc", {256}), f = m.put(fmt, std::strlen(fmt) + 1);
    std::vector<u64> args{buf, 256, f};
    args.insert(args.end(), ints.begin(), ints.end());
    u64 n = 0;
    switch (args.size()) {
    case 3: n = m.call("snprintf", {args[0], args[1], args[2]}, {}, doubles); break;
    case 4: n = m.call("snprintf", {args[0], args[1], args[2], args[3]}, {}, doubles); break;
    case 5: n = m.call("snprintf", {args[0], args[1], args[2], args[3], args[4]}, {}, doubles); break;
    case 6: n = m.call("snprintf", {args[0], args[1], args[2], args[3], args[4], args[5]}, {}, doubles); break;
    default: n = m.call("snprintf", {args[0], args[1], args[2], args[3], args[4], args[5], args[6]}, {}, doubles);
    }
    std::string s = m.memory().cstr(buf);
    CHECK_EQ(static_cast<size_t>(n), s.size());
    return s;
}

static std::string host_format(const char *fmt, ...) {
    char b[256];
    va_list ap;
    va_start(ap, fmt);
    std::vsnprintf(b, sizeof b, fmt, ap);
    va_end(ap);
    return b;
}

static void test_shim_printf() {
    auto m = machine();
    CHECK_EQ(guest_format(*m, "%d|%5d|%-5d|%05d", {u64(-42), 42, 42, 42}),
             host_format("%d|%5d|%-5d|%05d", -42, 42, 42, 42));
    CHECK_EQ(guest_format(*m, "%x|%X|%#x|%u", {0xbeef, 0xbeef, 0xbeef, 4000000000u}),
             host_format("%x|%X|%#x|%u", 0xbeef, 0xbeef, 0xbeef, 4000000000u));
    CHECK_EQ(guest_format(*m, "%lld|%llu|%zu", {u64(-1234567890123LL), 18446744073709551615ULL, 77}),
             host_format("%lld|%llu|%zu", -1234567890123LL, 18446744073709551615ULL, size_t{77}));
    u64 s = m->put("battle", 7);
    CHECK_EQ(guest_format(*m, "[%s|%.3s|%-8s|%8s]", {s, s, s, s}), "[battle|bat|battle  |  battle]");
    CHECK_EQ(guest_format(*m, "%c%c|%%|%+d|% d", {'o', 'k', 5, 5}), "ok|%|+5| 5");
    CHECK_EQ(guest_format(*m, "%.2f|%f|%.0f", {}, {3.14159, -2.5, 7.6}), host_format("%.2f|%f|%.0f", 3.14159, -2.5, 7.6));
    // the result is cut to the buffer, the return value is the full length
    u64 buf = m->call("malloc", {8}), f = m->put("%s-%s", 6);
    CHECK_EQ(m->call("snprintf", {buf, 4, f, s, s}), 13u);
    CHECK_EQ(m->memory().cstr(buf), std::string("bat"));
}

static void test_shim_parsing_and_clock() {
    auto m = machine(1'234'567'890'123'456);
    u64 end = m->call("malloc", {8});
    u64 s = m->put("  -0x1Fz", 9);
    CHECK_EQ(static_cast<std::int64_t>(m->call("strtol", {s, end, 0})), -31);
    CHECK_EQ(m->memory().read<u64>(end), s + 7);
    s = m->put("0755", 5);
    CHECK_EQ(m->call("strtol", {s, end, 0}), 493u);
    s = m->put("abc", 4);
    CHECK_EQ(m->call("strtoul", {s, end, 10}), 0u);
    CHECK_EQ(m->memory().read<u64>(end), s);  // nothing parsed: end is the start
    s = m->put("2.5e3xyz", 9);
    m->call("strtod", {s, end});
    CHECK_EQ(m->result_double(), 2500.0);
    CHECK_EQ(m->memory().read<u64>(end), s + 5);
    // libm comes from the host
    m->call("fmod", {}, {}, {10.5, 3.0});
    CHECK_EQ(m->result_double(), std::fmod(10.5, 3.0));
    m->call("atan2", {}, {}, {1.0, -2.0});
    CHECK_EQ(m->result_double(), std::atan2(1.0, -2.0));
    // the fixed clock
    u64 tv = m->call("malloc", {16});
    CHECK_EQ(m->call("gettimeofday", {tv, 0}), 0u);
    CHECK_EQ(m->memory().read<std::int64_t>(tv), 1'234'567'890);
    CHECK_EQ(m->memory().read<std::int64_t>(tv + 8), 123'456);
    // pthread_once runs its function once
    u64 once = m->call("calloc", {1, 4});
    u64 key = m->call("calloc", {1, 4});
    CHECK_EQ(m->call("pthread_key_create", {key, 0}), 0u);
    u32 k = m->memory().read<u32>(key);
    CHECK_EQ(m->call("pthread_setspecific", {k, 0x1234}), 0u);
    CHECK_EQ(m->call("pthread_getspecific", {k}), 0x1234u);
    (void)once;
}

// ---- strtod / strtof: correctly rounded, as the original engine's C library (bionic, gdtoa) parses ----------------

// The exact decimal of mantissa * 2^exp2 (mantissa odd): "<digits>e<exp10>".
static std::string exact_decimal(u64 mantissa, int exp2) {
    std::vector<int> d;  // little-endian decimal digits
    for (u64 v = mantissa; v; v /= 10) d.push_back(static_cast<int>(v % 10));
    auto mul = [&](int k) {
        int carry = 0;
        for (int &x : d) {
            int v = x * k + carry;
            x = v % 10;
            carry = v / 10;
        }
        for (; carry; carry /= 10) d.push_back(carry % 10);
    };
    for (int i = 0; i < (exp2 < 0 ? -exp2 : exp2); i++) mul(exp2 < 0 ? 5 : 2);
    std::string s;
    for (auto it = d.rbegin(); it != d.rend(); ++it) s += static_cast<char>('0' + *it);
    return s + "e" + std::to_string(exp2 < 0 ? exp2 : 0);
}

// Decimal strings exactly halfway between two neighbouring floats / doubles, and a hair above and below: the inputs a
// parser that rounds to double first and then to float gets wrong (the double is the halfway point itself).
template <class F> static std::vector<std::string> halfway_strings(std::mt19937_64 &rng, int count) {
    constexpr int kMant = std::numeric_limits<F>::digits - 1;
    constexpr int kExpBits = sizeof(F) * 8 - 1 - kMant;
    std::vector<std::string> out;
    for (int i = 0; i < count; i++) {
        u64 bits = rng() & ((u64{1} << (kMant + kExpBits)) - 1);
        u64 field = bits >> kMant;
        if (field == (u64{1} << kExpBits) - 1) continue;  // inf / nan
        u64 mant = bits & ((u64{1} << kMant) - 1);
        int bias = (1 << (kExpBits - 1)) - 1;
        // value = sig * 2^e; the halfway point to the next value up is (2 sig + 1) * 2^(e-1)
        u64 sig = field ? mant | (u64{1} << kMant) : mant;
        int e = (field ? static_cast<int>(field) : 1) - bias - kMant;
        std::string half = exact_decimal(2 * sig + 1, e - 1);
        size_t epos = half.find('e');
        std::string digits = half.substr(0, epos);
        int exp10 = std::stoi(half.substr(epos + 1));
        std::string below = digits;
        below.back() = static_cast<char>(below.back() - 1);  // odd, so no borrow
        out.push_back(half);
        out.push_back(digits + "1e" + std::to_string(exp10 - 1));
        out.push_back(below + "9e" + std::to_string(exp10 - 1));
        out.push_back(digits + std::string(40, '0') + "1e" + std::to_string(exp10 - 41));
    }
    return out;
}

static std::vector<std::string> random_number_strings(std::mt19937_64 &rng, int count, int max_exp) {
    std::vector<std::string> out;
    auto digits = [&](int n) {
        std::string s;
        for (int i = 0; i < n; i++) s += static_cast<char>('0' + rng() % 10);
        return s;
    };
    for (int i = 0; i < count; i++) {
        std::string s;
        if (rng() % 8 == 0) s += " \t\n"[rng() % 3];
        if (rng() % 3 == 0) s += "+-"[rng() % 2];
        bool longer = rng() % 50 == 0;  // past the digits a correct parse needs (bionic reads them all)
        s += digits(static_cast<int>(rng() % (longer ? 900 : 22)));
        if (rng() % 2) s += "." + digits(static_cast<int>(rng() % (longer ? 900 : 22)));
        if (rng() % 3) s += std::string(1, "eE"[rng() % 2]) + std::to_string(static_cast<int>(rng() % (2 * max_exp + 1)) - max_exp);
        if (rng() % 4 == 0) s += "x";
        out.push_back(s);
    }
    return out;
}

// The host's reading of `in`: how far strtod / strtof parse (the syntax) and the correctly rounded value. The Windows C
// runtime's strtod / strtof round some inputs the wrong way (halfway cases, long digit strings); its from_chars rounds
// correctly, so there the value comes from from_chars over the same characters.
template <class F> static F host_parse(const char *in, char **end) {
    F want = sizeof(F) == 4 ? static_cast<F>(std::strtof(in, end)) : static_cast<F>(std::strtod(in, end));
#ifdef _MSC_VER
    const char *p = in;
    while (std::isspace(static_cast<unsigned char>(*p))) p++;
    bool negative = *p == '-';
    if (*p == '+' || *p == '-') p++;
    auto format = std::chars_format::general;
    if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X') && p + 2 < *end) {
        p += 2;
        format = std::chars_format::hex;
    }
    F value{};
    if (p < *end && std::from_chars(p, *end, value, format).ec == std::errc{}) want = negative ? -value : value;
#endif
#ifdef __ANDROID__
    // Android's C library (bionic) strtof differs in two ways, both measured on x86_64 Android 14 (its strtod matched):
    // it gives -0 when a '-' has no number after it, where C says zero and glibc, macOS and Windows give +0; and it
    // truncates a hex subnormal instead of rounding it (0x1.0000001p-150 gives 0, not 2^-149). Its strtod reads hex
    // exactly, so for a hex float whose digits fit a double, the float of that double is the correctly rounded value.
    if (*end == in) {
        want = 0;
    } else if (sizeof(F) == 4) {
        const char *p = in;
        while (std::isspace(static_cast<unsigned char>(*p))) p++;
        if (*p == '+' || *p == '-') p++;
        if (p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) {
            std::string digits;  // the significant hex digits: no leading or trailing zeros
            for (p += 2; p < *end && *p != 'p' && *p != 'P'; p++)
                if (*p != '.' && !(digits.empty() && *p == '0')) digits += *p;
            while (!digits.empty() && digits.back() == '0') digits.pop_back();
            if (digits.size() <= 13) want = static_cast<F>(std::strtod(in, nullptr));  // 13 hex digits: <= 52 bits
        }
    }
#endif
    return want;
}

template <class F> static void check_parse_matches_host(Machine &m, const std::vector<std::string> &inputs, int &mismatches) {
    const char *fn = sizeof(F) == 4 ? "strtof" : "strtod";
    u64 end = m.call("malloc", {8});
    for (const std::string &in : inputs) {
        u64 s = m.put(in.c_str(), in.size() + 1);
        m.call(fn, {s, end});
        F got = sizeof(F) == 4 ? static_cast<F>(m.result_float()) : static_cast<F>(m.result_double());
        char *host_end = nullptr;
        F want = host_parse<F>(in.c_str(), &host_end);
        bool same = std::isnan(want) ? std::isnan(got) : std::memcmp(&got, &want, sizeof(F)) == 0;
        same = same && m.memory().read<u64>(end) - s == static_cast<u64>(host_end - in.c_str());
        if (!same && mismatches++ < 10)
            std::fprintf(stderr, "  %s(\"%.80s\") = %a, the host's %a\n", fn, in.c_str(), static_cast<double>(got),
                         static_cast<double>(want));
        m.call("free", {s});
    }
    m.call("free", {end});
}

static void test_shim_float_parsing() {
    auto m = machine();
    std::mt19937_64 rng(20261130);
    // halfway between 1 and the next float (2^-24 above 1) and between 1 + 2^-23 and 1 + 2^-22, then a hair off: the
    // double of each is the halfway point, so a parse through double rounds them the wrong way
    u64 s = m->put("1.000000059604644775390625000001", 33);
    m->call("strtof", {s, 0});
    CHECK_EQ(m->result_float(), 1.0f + 0x1p-23f);
    s = m->put("1.000000178813934326171874999999", 33);
    m->call("strtof", {s, 0});
    CHECK_EQ(m->result_float(), 1.0f + 0x1p-23f);
    s = m->put("0x1.0000010000000000001p0", 26);  // hex digits past a double's 53 bits
    m->call("strtof", {s, 0});
    CHECK_EQ(m->result_float(), 1.0f + 0x1p-23f);
    s = m->put("0x1.000001p0", 13);  // exactly halfway: to even
    m->call("strtof", {s, 0});
    CHECK_EQ(m->result_float(), 1.0f);
    // the syntax: whitespace, signs, missing digits, hex, inf / nan, exponents far out of range
    std::vector<std::string> edge = {"", "   ", ".", "-.", "+", "1e", "1e+", "1.e5", ".5", "-.5E-3x", "0x", "0x.p1",
                                     "0x1p", "0x1.8p1", "0X1P-149", "0x1p-150", "0x1.0000001p-150", "0xAbC.dEfP+3",
                                     "inf", "-Infinity", "INFINITE", "infx", "nan", "-nan", "nan(abc_1)", "nan(", "+0",
                                     "-0", "-0.0e5", "0e999999999999", "1e999999999999999999", "1e-999999999999999999",
                                     "000000000000000000000000000000000001.5", "  \t\n+12.5e-1x", "4.9406564584124654e-324",
                                     "2.4703282292062327e-324", "2.4703282292062328e-324", "1.7976931348623158e308",
                                     "1.7976931348623159e308", "3.4028235677973366e38", "3.4028235677973367e38",
                                     "7.006492321624085e-46", "7.0064923216240862e-46", "1.1754942e-38",
                                     "1.17549421069244107548702944484928734882705242874589333385717453057158887e-38"};
    int mismatches = 0;
    check_parse_matches_host<float>(*m, edge, mismatches);
    check_parse_matches_host<double>(*m, edge, mismatches);
    check_parse_matches_host<float>(*m, halfway_strings<float>(rng, 3000), mismatches);
    check_parse_matches_host<double>(*m, halfway_strings<double>(rng, 1500), mismatches);
    check_parse_matches_host<float>(*m, random_number_strings(rng, 10000, 50), mismatches);
    check_parse_matches_host<double>(*m, random_number_strings(rng, 10000, 330), mismatches);
    CHECK_EQ(mismatches, 0);
    // errno: ERANGE when the result overflows or is tiny and inexact (gdtoa's strtodg), else untouched
    u64 err = m->call("__errno");
    auto parse_errno = [&](const char *fn, const char *in) {
        m->memory().write<u32>(err, 0);
        u64 p = m->put(in, std::strlen(in) + 1);
        m->call(fn, {p, 0});
        m->call("free", {p});
        return static_cast<int>(m->memory().read<u32>(err));
    };
    CHECK_EQ(parse_errno("strtof", "1e39"), ERANGE);
    CHECK_EQ(parse_errno("strtof", "-1e-50"), ERANGE);
    CHECK_EQ(parse_errno("strtof", "1e-40"), ERANGE);
    CHECK_EQ(parse_errno("strtof", "0x1p-149"), 0);
    CHECK_EQ(parse_errno("strtof", "1.5"), 0);
    CHECK_EQ(parse_errno("strtod", "1e309"), ERANGE);
    CHECK_EQ(parse_errno("strtod", "1e-400"), ERANGE);
    CHECK_EQ(parse_errno("strtod", "0"), 0);
}

static void test_guest_errors_name_their_cause() {
    auto run = [](const char *msg) {
        auto m = machine();
        u64 id = m->call("malloc", {4});
        m->call("Battle_Init", {id});
        u64 bid = m->memory().read<u32>(id);
        u64 p = m->put(msg, std::strlen(msg));
        return error_of<GuestError>([&] { m->call("Battle_HandlePlayerMessage", {bid, 1, p, 0, std::strlen(msg)}); });
    };
    CHECK(contains(run("missing"), "the engine called cas_jit_test_missing_import, which cas_jit's guest C library"));
    CHECK(contains(run("fault"), "guest memory fault: 4 bytes at 0x10 (write"));
    CHECK_EQ(run("abort"), std::string("engine abort: abort()"));
    CHECK_EQ(run("ok"), std::string());
    auto m = machine();
    CHECK(contains(error_of<GuestError>([&] { m->call(u64{0x7000}); }), "unmapped address 0x7000"));
    CHECK(contains(error_of<GuestError>([&] { m->call("no_such_function"); }), "no symbol no_such_function"));
    // the machine keeps working after a guest error was reported
    CHECK_EQ(static_cast<int>(m->call("Battle_GetVersion")), 7001);
}

// ---- the synthetic engine: natively and in the JIT -----------------------------------------------------------------

struct EngineApi {
    virtual ~EngineApi() = default;
    virtual int init() = 0;
    virtual void bootstrap(int id, const std::string &script, const std::string &boot, bool debug) = 0;
    virtual void begin(int id) = 0;
    virtual void message(int id, int player, const std::string &msg) = 0;
    virtual void forfeit(int id, int player) = 0;
    virtual void set_value(int id, int key, std::int64_t v) = 0;
    virtual std::string update(int id, float dt, float udt, int flags, std::int64_t now) = 0;
    virtual std::string catch_up(int id) = 0;
    virtual std::string fatal(int id) = 0;
    virtual void shutdown(int id) = 0;
};

struct NativeEngine final : EngineApi {
    NativeEngine() { native_Battle_SetMaxInstances(16); }
    int init() override {
        int id = -1;
        native_Battle_Init(&id);
        return id;
    }
    void bootstrap(int id, const std::string &script, const std::string &boot, bool debug) override {
        std::string s = script, b = boot;
        native_Battle_Bootstrap(id, (uint8_t *)s.data(), s.size(), (uint8_t *)b.data(), b.size(), debug);
    }
    void begin(int id) override { native_Battle_Begin(id); }
    void message(int id, int player, const std::string &msg) override {
        std::string m = msg;
        native_Battle_HandlePlayerMessage(id, static_cast<uint8_t>(player), (uint8_t *)m.data(), 0, m.size());
    }
    void forfeit(int id, int player) override { native_Battle_HandlePlayerForfeit(id, static_cast<uint8_t>(player)); }
    void set_value(int id, int key, std::int64_t v) override { native_Battle_SetBattleValue(id, key, v); }
    std::string update(int id, float dt, float udt, int flags, std::int64_t now) override {
        native_Battle_UpdateWithFlags(id, dt, udt, flags, now);
        size_t n = 0;
        uint8_t *p = native_Battle_GetUpdateResultBuffer(id, &n);
        std::string r(p ? reinterpret_cast<char *>(p) : "", p ? n : 0);
        native_Battle_FinishedReadingBuffer(id);
        return r;
    }
    std::string catch_up(int id) override {
        size_t n = 0;
        uint8_t *p = native_Battle_GetCatchUpBuffer(id, &n);
        std::string r(p ? reinterpret_cast<char *>(p) : "", p ? n : 0);
        native_Battle_FinishedReadingBuffer(id);
        return r;
    }
    std::string fatal(int id) override {
        return native_Battle_HadFatalError(id) ? native_Battle_GetLastFatalError(id) : "";
    }
    void shutdown(int id) override { native_Battle_Shutdown(id); }
};

struct JitEngine final : EngineApi {
    explicit JitEngine(std::optional<std::int64_t> fixed_time_us) : m(machine(fixed_time_us)) {
        m->call("Battle_SetMaxInstances", {16});
        scratch = m->call("malloc", {16});
    }
    static u64 u(int v) { return static_cast<u64>(static_cast<u32>(v)); }
    int init() override {
        m->call("Battle_Init", {scratch});
        return m->memory().read<std::int32_t>(scratch);
    }
    void bootstrap(int id, const std::string &script, const std::string &boot, bool debug) override {
        u64 s = m->put(script.data(), script.size()), b = m->put(boot.data(), boot.size());
        m->call("Battle_Bootstrap", {u(id), s, script.size(), b, boot.size(), debug});
        m->call("free", {s});
        m->call("free", {b});
    }
    void begin(int id) override { m->call("Battle_Begin", {u(id)}); }
    void message(int id, int player, const std::string &msg) override {
        u64 p = m->put(msg.data(), msg.size());
        m->call("Battle_HandlePlayerMessage", {u(id), u(player), p, 0, msg.size()});
        m->call("free", {p});
    }
    void forfeit(int id, int player) override { m->call("Battle_HandlePlayerForfeit", {u(id), u(player)}); }
    void set_value(int id, int key, std::int64_t v) override {
        m->call("Battle_SetBattleValue", {u(id), u(key), static_cast<u64>(v)});
    }
    std::string buffer(int id, const char *getter) {
        u64 p = m->call(getter, {u(id), scratch});
        u64 n = m->memory().read<u64>(scratch);
        std::string r = p ? std::string(reinterpret_cast<char *>(m->memory().ptr(p, n)), n) : "";
        m->call("Battle_FinishedReadingBuffer", {u(id)});
        return r;
    }
    std::string update(int id, float dt, float udt, int flags, std::int64_t now) override {
        m->call("Battle_UpdateWithFlags", {u(id), u(flags), static_cast<u64>(now)}, {dt, udt});
        return buffer(id, "Battle_GetUpdateResultBuffer");
    }
    std::string catch_up(int id) override { return buffer(id, "Battle_GetCatchUpBuffer"); }
    std::string fatal(int id) override {
        if (!(m->call("Battle_HadFatalError", {u(id)}) & 0xFF)) return "";
        return m->memory().cstr(m->call("Battle_GetLastFatalError", {u(id)}));
    }
    void shutdown(int id) override { m->call("Battle_Shutdown", {u(id)}); }
    std::unique_ptr<Machine> m;
    u64 scratch;
};

/* Two battles interleaved, every API function, a rejected bootstrap and one that grows the heap: the whole log. */
static std::string scenario(EngineApi &e, bool debug) {
    std::string log, script(5000, 's');
    for (size_t i = 0; i < script.size(); i++) script[i] = static_cast<char>('a' + i * 31 % 26);
    int a = e.init(), b = e.init();
    e.bootstrap(a, script, "3 units", debug);
    e.bootstrap(b, script, "big: grows the heap", debug);
    log += "fatal a: " + e.fatal(a) + "\nfatal b: " + e.fatal(b) + "\n";
    e.begin(a);
    e.begin(b);
    e.message(a, 1, "auto on");
    e.set_value(b, 4, -77);
    for (int i = 0; i < 12; i++) {
        log += "a" + std::to_string(i) + ": " + e.update(a, 0.4f, 0.1f, i & 1, 1'700'000'000 + i);
        log += "b" + std::to_string(i) + ": " + e.update(b, 0.25f * i, 0.1f, 0, 1'700'000'100 + i * 3);
    }
    e.forfeit(b, 2);
    log += "b: " + e.update(b, 0.4f, 0.1f, 0, 1'700'000'999);
    log += "catch-up a: " + e.catch_up(a);
    e.shutdown(a);
    e.shutdown(b);
    int c = e.init();
    e.bootstrap(c, script, "fail: no such squad", debug);
    log += "fatal c: " + e.fatal(c) + "\n";
    int d = e.init();
    e.bootstrap(d, script, "1", debug);
    std::string early = e.update(d, 0.4f, 0.1f, 0, 5);  // before reading the fatal error it causes
    log += "not begun: " + early + e.fatal(d) + "\n";
    e.shutdown(c);
    e.shutdown(d);
    return log;
}

static void test_engine_jit_matches_native() {
    NativeEngine native;
    JitEngine jit(std::nullopt);  // debug bootstraps ignore the clock
    std::string n = scenario(native, true), j = scenario(jit, true);
    CHECK_EQ(j, n);
    CHECK(contains(n, "fatal c: bootstrap rejected:  no such squad (code 59)"));
    CHECK(contains(n, "fatal b: \n"));
    CHECK(contains(n, "update before begin (code 5)"));
    if (j != n) std::fprintf(stderr, "--- native\n%s--- jit\n%s", n.c_str(), j.c_str());
}

static void test_engine_is_reproducible_with_a_fixed_clock() {
    JitEngine one(1'700'000'000'000'000), two(1'700'000'000'000'000), later(1'700'000'000'500'000);
    std::string a = scenario(one, false), b = scenario(two, false), c = scenario(later, false);
    CHECK_EQ(a, b);
    CHECK(a != c);  // the clock does reach the output, as a real engine's random seed does
}

int main(int argc, char **argv) {
    if (argc != 3) {
        std::fprintf(stderr, "usage: cas_jit_tests SHIM.so TEST_ENGINE.so\n");
        return 64;
    }
    g_shim = read_file(argv[1]);
    g_engine = read_file(argv[2]);
    struct {
        const char *name;
        void (*fn)();
    } tests[] = {
        {"guest memory", test_guest_memory},
        {"loader rejects bad files", test_loader_rejects_bad_files},
        {"loader links the engine against the shim", test_loader_links_the_engine_against_the_shim},
        {"shim memory functions", test_shim_memory_functions},
        {"shim allocator", test_shim_allocator},
        {"shim printf", test_shim_printf},
        {"shim parsing, libm, clock, keys", test_shim_parsing_and_clock},
        {"shim strtod / strtof: correctly rounded", test_shim_float_parsing},
        {"guest errors name their cause", test_guest_errors_name_their_cause},
        {"engine: JIT matches native", test_engine_jit_matches_native},
        {"engine: reproducible with a fixed clock", test_engine_is_reproducible_with_a_fixed_clock},
    };
    for (auto &t : tests) {
        int before = g_failures;
        try {
            t.fn();
        } catch (const std::exception &e) {
            g_failures++;
            std::fprintf(stderr, "  FAILED with exception: %s\n", e.what());
        }
        std::printf("%s %s\n", g_failures == before ? "ok  " : "FAIL", t.name);
    }
    std::printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures ? 1 : 0;
}
