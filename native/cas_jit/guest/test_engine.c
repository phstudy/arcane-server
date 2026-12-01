/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/*
 * A synthetic battle engine for cas_jit's tests (no game code): it exports the engine's C API (cas_battle.h's
 * functions, the ones protocol.cpp calls) and drives the guest C library the way an engine does: heap churn and growth,
 * mem* / str* functions, setjmp / longjmp error unwinding, printf formatting, libm, the clock, a constructor, and
 * (built for the guest) the TPIDR_EL0 stack guard, pthread once / keys, and an import the shim lacks.
 *
 * Built twice: as an AArch64 guest library (build.py guest, -DCAS_GUEST) and natively into cas_jit_tests (with every
 * exported name prefixed by CAS_JIT_TEST_ENGINE_PREFIX). With debug = 1 at bootstrap the output depends only on the
 * inputs, so the two builds must answer byte for byte the same; with debug = 0 it also mixes in the clock and a heap
 * address, as a real engine's random seed does, so it is reproducible only with a fixed clock.
 *
 * Messages a test sends to provoke guest errors: "missing" (calls an import the shim lacks), "fault" (writes to an
 * unmapped address), "abort". A bootstrap starting with "fail:" is rejected through longjmp with a fatal error, one
 * starting with "big:" allocates and frees 256 MB first (the guest heap grows on demand).
 */
#ifdef CAS_GUEST
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
typedef _Bool bool;
#define true 1
#define false 0
typedef long jmp_buf[32];
struct timeval { long long tv_sec, tv_usec; };
void *malloc(size_t);
void free(void *);
void *realloc(void *, size_t);
void *calloc(size_t, size_t);
void *memcpy(void *, const void *, size_t);
void *memmove(void *, const void *, size_t);
void *memset(void *, int, size_t);
int memcmp(const void *, const void *, size_t);
size_t strlen(const char *);
int strncmp(const char *, const char *, size_t);
long strtol(const char *, char **, int);
int snprintf(char *, size_t, const char *, ...);
int setjmp(jmp_buf);
void longjmp(jmp_buf, int);
double fmod(double, double);
double sin(double);
int gettimeofday(struct timeval *, void *);
void abort(void);
int pthread_once(int *, void (*)(void));
int pthread_key_create(unsigned *, void (*)(void *));
void *pthread_getspecific(unsigned);
int pthread_setspecific(unsigned, const void *);
void cas_jit_test_missing_import(void);
#define EXPORT __attribute__((visibility("default")))
#define API(name) name
#define CONSTRUCTOR __attribute__((constructor))
#else
#include <math.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <time.h>
struct timeval { long long tv_sec, tv_usec; };
static int gettimeofday(struct timeval *tv, void *tz) {
    struct timespec ts;
    (void)tz;
    timespec_get(&ts, TIME_UTC);
    tv->tv_sec = ts.tv_sec;
    tv->tv_usec = ts.tv_nsec / 1000;
    return 0;
}
#else
#include <sys/time.h>
#endif
#define EXPORT
#define CAT_(a, b) a##b
#define CAT(a, b) CAT_(a, b)
#define API(name) CAT(CAS_JIT_TEST_ENGINE_PREFIX, name)
#define CONSTRUCTOR /* natively the version is not compared */
#endif

#define MAX_BATTLES 16

struct battle {
    bool used, begun, fatal;
    char fatal_message[160];
    uint64_t seed;
    char *out;           /* everything this battle has written (the catch-up buffer) */
    size_t out_len, out_cap, read_from;
    size_t pending_from; /* start of the update result not read yet */
    unsigned updates;
    uint64_t total_mem;
};

static struct battle g_battles[MAX_BATTLES];
static int g_max = MAX_BATTLES;
static int g_ctor_ran;
#ifdef CAS_GUEST
static int g_once;
static unsigned g_key;
static void make_key(void) { pthread_key_create(&g_key, 0); }
#endif

CONSTRUCTOR static void engine_ctor(void) { g_ctor_ran = 1; }

static uint64_t fnv(const uint8_t *p, size_t n) {
    uint64_t h = 1469598103934665603ULL;
    for (size_t i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ULL;
    return h;
}

static uint64_t next(struct battle *b) {
    uint64_t x = b->seed;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    return b->seed = x ? x : 0x9E3779B97F4A7C15ULL;
}

static struct battle *get(int id) {
    return id >= 0 && id < g_max && g_battles[id].used ? &g_battles[id] : 0;
}

static void fatal(struct battle *b, const char *what, long long code) {
    b->fatal = true;
    snprintf(b->fatal_message, sizeof b->fatal_message, "%s (code %lld)", what, code);
}

static void out_append(struct battle *b, const char *s, size_t n) {
    if (b->out_len + n + 1 > b->out_cap) {
        size_t cap = b->out_cap ? b->out_cap : 64;
        while (cap < b->out_len + n + 1) cap *= 2;
        b->out = realloc(b->out, cap);
        b->total_mem += cap - b->out_cap;
        b->out_cap = cap;
    }
    memcpy(b->out + b->out_len, s, n);
    b->out_len += n;
    b->out[b->out_len] = 0;
}

static jmp_buf g_jump;
static void reject(int code) { longjmp(g_jump, code); }

EXPORT int API(Battle_GetVersion)(void) { return 7000 + g_ctor_ran; }
EXPORT void API(Battle_SetMaxInstances)(int n) { g_max = n < MAX_BATTLES ? n : MAX_BATTLES; }
EXPORT bool API(Battle_HadFatalError)(int id) {
    struct battle *b = get(id);
    return b && b->fatal;
}
EXPORT const char *API(Battle_GetLastFatalError)(int id) {
    struct battle *b = get(id);
    return b ? b->fatal_message : 0;
}
EXPORT bool API(Battle_Init)(int *out) {
    for (int i = 0; i < g_max; i++) {
        if (g_battles[i].used) continue;
        memset(&g_battles[i], 0, sizeof g_battles[i]);
        g_battles[i].used = true;
        *out = i;
        return true;
    }
    return false;
}
EXPORT void API(Battle_Shutdown)(int id) {
    struct battle *b = get(id);
    if (!b) return;
    free(b->out);
    memset(b, 0, sizeof *b);
}
EXPORT void API(Battle_Bootstrap)(int id, uint8_t *script, size_t script_len, uint8_t *boot, size_t boot_len,
                                  bool debug) {
    struct battle *b = get(id);
    if (!b) return;
#ifdef CAS_GUEST
    pthread_once(&g_once, make_key);
    pthread_setspecific(g_key, b);
    if (pthread_getspecific(g_key) != b) fatal(b, "thread key lost its value", 0);
#endif
    /* the script, copied and shifted by one in place */
    uint8_t *copy = malloc(script_len + 1);
    memcpy(copy, script, script_len);
    if (script_len > 1) {
        memmove(copy + 1, copy, script_len - 1);
        if (memcmp(copy + 1, script, script_len - 1) != 0) fatal(b, "memmove lost bytes", (long long)script_len);
    }
    free(copy);
    int code = setjmp(g_jump);
    if (code) {
        char what[96];
        size_t n = boot_len - 5 < sizeof what - 1 ? boot_len - 5 : sizeof what - 1;
        memcpy(what, boot + 5, n);
        what[n] = 0;
        char line[140];
        snprintf(line, sizeof line, "bootstrap rejected: %s", what);
        fatal(b, line, code);
        return;
    }
    if (boot_len >= 5 && strncmp((const char *)boot, "fail:", 5) == 0) reject(40 + (int)boot_len);
    if (boot_len >= 4 && strncmp((const char *)boot, "big:", 4) == 0) {
        enum { CHUNKS = 256, CHUNK = 1 << 20 };
        static void *chunks[CHUNKS];
        for (int i = 0; i < CHUNKS; i++) {
            chunks[i] = malloc(CHUNK);
            if (!chunks[i]) {
                fatal(b, "out of memory", i);
                return;
            }
            memset(chunks[i], i, CHUNK);
        }
        for (int i = 0; i < CHUNKS; i++) {
            if (((uint8_t *)chunks[i])[CHUNK - 1] != (uint8_t)i) fatal(b, "heap block overwritten", i);
            free(chunks[i]);
        }
    }
    b->seed = fnv(script, script_len) ^ fnv(boot, boot_len) * 31;
    if (!debug) {
        struct timeval tv;
        gettimeofday(&tv, 0);
        b->seed ^= (uint64_t)(tv.tv_sec * 1000 + tv.tv_usec / 1000) ^ (uint64_t)(uintptr_t)b->out ^
                   (uint64_t)(uintptr_t)malloc(1);
    }
    char line[96];
    char *end;
    long long units = strtol((const char *)boot, &end, 10);
    int n = snprintf(line, sizeof line, "bootstrap script=%zu boot=%zu units=%lld|%-6s|%5d|%x\n", script_len,
                     boot_len, units, debug ? "debug" : "live", -42, 0xBEEFu);
    out_append(b, line, (size_t)n);
    b->pending_from = b->read_from = b->out_len;
}
EXPORT void API(Battle_Begin)(int id) {
    struct battle *b = get(id);
    if (b) b->begun = true;
}
EXPORT void API(Battle_HandlePlayerMessage)(int id, uint8_t player, uint8_t *msg, size_t offset, size_t len) {
    struct battle *b = get(id);
    if (!b) return;
    const char *m = (const char *)msg + offset;
#ifdef CAS_GUEST
    if (len == 7 && !strncmp(m, "missing", 7)) cas_jit_test_missing_import();
    if (len == 5 && !strncmp(m, "fault", 5)) *(volatile int *)(uintptr_t)0x10 = 1;
    if (len == 5 && !strncmp(m, "abort", 5)) abort();
#endif
    b->seed ^= fnv((const uint8_t *)m, len) + player;
}
EXPORT void API(Battle_HandlePlayerForfeit)(int id, uint8_t player) {
    struct battle *b = get(id);
    if (b) b->seed += player * 7919u;
}
EXPORT void API(Battle_SetBattleValue)(int id, int32_t key, int64_t value) {
    struct battle *b = get(id);
    if (b) b->seed ^= (uint64_t)value * 2654435761u + (uint32_t)key;
}
EXPORT void API(Battle_UpdateWithFlags)(int id, float dt, float udt, int32_t flags, int64_t now) {
    struct battle *b = get(id);
    if (!b) return;
    if (!b->begun) {
        fatal(b, "update before begin", now);
        return;
    }
    b->updates++;
    if (b->updates % 3 == 0) return; /* an update with nothing to report: an empty result */
    uint64_t r = next(b);
    char line[200];
    int n = snprintf(line, sizeof line, "now=%lld dt=%d udt=%d flags=%d r=%016llx fm=%d s=%d u=%u\n", (long long)now,
                     (int)(dt * 1000), (int)(udt * 1000), (int)flags, (unsigned long long)r,
                     (int)(fmod((double)now, 7.5) * 1000), (int)(sin((double)(r % 1000) / 100.0) * 1e6),
                     b->updates);
    out_append(b, line, (size_t)n);
}
EXPORT uint8_t *API(Battle_GetUpdateResultBuffer)(int id, size_t *len) {
    struct battle *b = get(id);
    if (!b || b->out_len == b->pending_from) {
        *len = 0;
        return 0;
    }
    *len = b->out_len - b->pending_from;
    b->read_from = b->out_len;
    return (uint8_t *)b->out + b->pending_from;
}
EXPORT uint8_t *API(Battle_GetCatchUpBuffer)(int id, size_t *len) {
    struct battle *b = get(id);
    *len = b ? b->out_len : 0;
    return b ? (uint8_t *)b->out : 0;
}
EXPORT void API(Battle_FinishedReadingBuffer)(int id) {
    struct battle *b = get(id);
    if (b) b->pending_from = b->read_from;
}
EXPORT uint32_t API(Battle_GetTotalMem)(int id) {
    struct battle *b = get(id);
    return b ? (uint32_t)b->total_mem : 0;
}
EXPORT bool API(Battle_IsV2)(int id) { return get(id) != 0; }
