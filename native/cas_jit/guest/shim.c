/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/*
 * The guest C library: a small freestanding AArch64 "libc" that cas_jit loads next to the battle engine library and
 * resolves the engine's imports against. Everything the engine calls in normal operation runs here as guest code;
 * only logging, aborts, the clock, heap growth and libm trap to the host (`svc #0` with the host call number in x8,
 * HOSTCALL_* in ../src/hostcalls.h, which the host side implements).
 *
 * The engine runs on one guest thread, so locks are no-ops; the allocator is deterministic (size classes with free
 * lists over a bump region the host grows on demand), so one input gives one output on every host.
 * An import the engine needs but this file lacks becomes a host trap that names it (cas_jit's loader).
 *
 * Built once for every host platform (build.py guest), as an Android arm64 shared object without any libc:
 *   clang --target=aarch64-linux-android24 -ffreestanding -nostdlib -shared -fPIC
 */
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>

#include "../src/hostcalls.h"

#define EXPORT __attribute__((visibility("default")))
#define STR_(x) #x
#define STR(x) STR_(x)
#define HOSTCALL(name, n) \
    EXPORT __attribute__((naked)) void name(void) { __asm__ volatile("mov x8, #" STR(n) "\n svc #0\n ret"); }

__attribute__((naked)) static void host_log(const char *s) {
    __asm__ volatile("mov x8, #" STR(HOSTCALL_LOG) "\n svc #0\n ret");
}
__attribute__((naked, noreturn)) static void host_abort(const char *s) {
    __asm__ volatile("mov x8, #" STR(HOSTCALL_ABORT) "\n svc #0\n ret");
}
/* Commits at least `need` more bytes after the heap's end; returns the new end, 0 when the heap is full. */
__attribute__((naked)) static uintptr_t host_morecore(uintptr_t end, size_t need) {
    __asm__ volatile("mov x8, #" STR(HOSTCALL_MORECORE) "\n svc #0\n ret");
}

HOSTCALL(gettimeofday, HOSTCALL_GETTIMEOFDAY)
HOSTCALL(sin, HOSTCALL_SIN) HOSTCALL(cos, HOSTCALL_COS) HOSTCALL(tan, HOSTCALL_TAN)
HOSTCALL(asin, HOSTCALL_ASIN) HOSTCALL(acos, HOSTCALL_ACOS) HOSTCALL(atan, HOSTCALL_ATAN)
HOSTCALL(atan2, HOSTCALL_ATAN2) HOSTCALL(exp, HOSTCALL_EXP) HOSTCALL(log, HOSTCALL_LOGARITHM)
HOSTCALL(pow, HOSTCALL_POW) HOSTCALL(fmod, HOSTCALL_FMOD)

/* ---- memory (AArch64 allows unaligned accesses to normal memory) ---- */
typedef uint64_t __attribute__((aligned(1), may_alias)) u64u;
typedef uint32_t __attribute__((aligned(1), may_alias)) u32u;

EXPORT void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *dp = d;
    const uint8_t *sp = s;
    if (n >= 8) {
        uint8_t *de = dp + n - 8;
        const uint8_t *se = sp + n - 8;
        for (; dp < de; dp += 8, sp += 8) *(u64u *)dp = *(const u64u *)sp;
        *(u64u *)de = *(const u64u *)se;
        return d;
    }
    if (n >= 4) {
        *(u32u *)dp = *(const u32u *)sp;
        *(u32u *)(dp + n - 4) = *(const u32u *)(sp + n - 4);
        return d;
    }
    while (n--) *dp++ = *sp++;
    return d;
}
EXPORT void *memmove(void *d, const void *s, size_t n) {
    uint8_t *dp = d;
    const uint8_t *sp = s;
    if (dp <= sp || dp >= sp + n) {
        for (; n >= 8; n -= 8, dp += 8, sp += 8) *(u64u *)dp = *(const u64u *)sp;
        while (n--) *dp++ = *sp++;
        return d;
    }
    dp += n;
    sp += n;
    for (; n >= 8; n -= 8) {
        dp -= 8;
        sp -= 8;
        *(u64u *)dp = *(const u64u *)sp;
    }
    while (n--) *--dp = *--sp;
    return d;
}
EXPORT void *memset(void *d, int c, size_t n) {
    uint8_t *dp = d;
    uint64_t v = (uint8_t)c;
    v *= 0x0101010101010101ULL;
    if (n >= 8) {
        uint8_t *de = dp + n - 8;
        for (; dp < de; dp += 8) *(u64u *)dp = v;
        *(u64u *)de = v;
        return d;
    }
    while (n--) *dp++ = (uint8_t)c;
    return d;
}
EXPORT int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = a, *y = b;
    for (; n >= 8 && *(const u64u *)x == *(const u64u *)y; n -= 8, x += 8, y += 8) {}
    for (; n; n--, x++, y++)
        if (*x != *y) return *x - *y;
    return 0;
}
EXPORT void *memchr(const void *s, int c, size_t n) {
    const uint8_t *p = s;
    for (; n; n--, p++)
        if (*p == (uint8_t)c) return (void *)p;
    return 0;
}
EXPORT size_t strlen(const char *s) {
    const char *p = s;
    while (*p) p++;
    return (size_t)(p - s);
}
EXPORT int strcmp(const char *a, const char *b) {
    while (*a && *a == *b) a++, b++;
    return (uint8_t)*a - (uint8_t)*b;
}
EXPORT int strncmp(const char *a, const char *b, size_t n) {
    for (; n; n--, a++, b++) {
        if (*a != *b) return (uint8_t)*a - (uint8_t)*b;
        if (!*a) return 0;
    }
    return 0;
}
EXPORT void *__memcpy_chk(void *d, const void *s, size_t n, size_t dl) {
    if (n > dl) host_abort("__memcpy_chk: buffer overflow");
    return memcpy(d, s, n);
}
EXPORT void *__memmove_chk(void *d, const void *s, size_t n, size_t dl) {
    if (n > dl) host_abort("__memmove_chk: buffer overflow");
    return memmove(d, s, n);
}
EXPORT void *__memset_chk(void *d, int c, size_t n, size_t dl) {
    if (n > dl) host_abort("__memset_chk: buffer overflow");
    return memset(d, c, n);
}
EXPORT size_t __strlen_chk(const char *s, size_t n) {
    size_t r = strlen(s);
    if (r >= n) host_abort("__strlen_chk: read overflow");
    return r;
}
EXPORT size_t wcslen(const int *s) {
    const int *p = s;
    while (*p) p++;
    return (size_t)(p - s);
}
EXPORT int *wmemcpy(int *d, const int *s, size_t n) { memcpy(d, s, n * 4); return d; }
EXPORT int *wmemmove(int *d, const int *s, size_t n) { memmove(d, s, n * 4); return d; }
EXPORT int *wmemset(int *d, int c, size_t n) {
    for (size_t i = 0; i < n; i++) d[i] = c;
    return d;
}
EXPORT int wmemcmp(const int *a, const int *b, size_t n) {
    for (; n; n--, a++, b++)
        if (*a != *b) return *a < *b ? -1 : 1;
    return 0;
}
EXPORT int *wmemchr(const int *s, int c, size_t n) {
    for (; n; n--, s++)
        if (*s == c) return (int *)s;
    return 0;
}

/* ---- allocator: size classes with free lists over [__heap_cur, __heap_end), which the host grows on demand ---- */
/* The host sets both before the first call (the heap's start). Each block has a 16-byte header with its class. */
EXPORT uintptr_t __heap_cur, __heap_end;
#define NCLASS 96
#define HEADER 16
static void *g_free[NCLASS];
static size_t class_size(unsigned c) { return c < 64 ? (size_t)(c + 1) * 16 : (size_t)1024 << (c - 63); }
static unsigned size_class(size_t n) {
    if (n <= 1024) return n ? (unsigned)((n + 15) / 16 - 1) : 0;
    unsigned c = 64;
    size_t s = 2048;
    while (s < n) {
        s <<= 1;
        c++;
    }
    return c;
}
EXPORT void *malloc(size_t n) {
    if (n > ((size_t)1 << 40)) return 0;
    unsigned c = size_class(n);
    void *p = g_free[c];
    if (p) {
        g_free[c] = *(void **)p;
        return p;
    }
    size_t sz = class_size(c);
    uintptr_t h = __heap_cur;
    if (h + HEADER + sz > __heap_end) {
        uintptr_t end = host_morecore(__heap_end, h + HEADER + sz - __heap_end);
        if (!end) return 0;
        __heap_end = end;
    }
    __heap_cur = h + HEADER + sz;
    *(uint64_t *)h = c;
    return (void *)(h + HEADER);
}
EXPORT void free(void *p) {
    if (!p) return;
    unsigned c = (unsigned)*(uint64_t *)((uintptr_t)p - HEADER);
    if (c >= NCLASS) host_abort("free: not a heap block");
    *(void **)p = g_free[c];
    g_free[c] = p;
}
EXPORT void *calloc(size_t a, size_t b) {
    if (b && a > (size_t)-1 / b) return 0;
    size_t n = a * b;
    void *p = malloc(n);
    if (p) memset(p, 0, n);
    return p;
}
EXPORT void *realloc(void *p, size_t n) {
    if (!p) return malloc(n);
    unsigned c = (unsigned)*(uint64_t *)((uintptr_t)p - HEADER);
    size_t have = class_size(c);
    if (n <= have) return p;
    void *q = malloc(n);
    if (q) {
        memcpy(q, p, have);
        free(p);
    }
    return q;
}
EXPORT int posix_memalign(void **out, size_t align, size_t n) {
    if (align > HEADER) host_abort("posix_memalign: alignment above 16 is not supported");
    *out = malloc(n);
    return *out ? 0 : 12 /* ENOMEM */;
}

/* ---- setjmp / longjmp (Duktape's error handling); the layout fits bionic's 32-long jmp_buf ---- */
EXPORT __attribute__((naked)) int setjmp(void *b) {
    __asm__ volatile(
        "stp x19, x20, [x0, #0]\n stp x21, x22, [x0, #16]\n stp x23, x24, [x0, #32]\n stp x25, x26, [x0, #48]\n"
        "stp x27, x28, [x0, #64]\n stp x29, x30, [x0, #80]\n mov x2, sp\n str x2, [x0, #96]\n"
        "stp d8, d9, [x0, #104]\n stp d10, d11, [x0, #120]\n stp d12, d13, [x0, #136]\n stp d14, d15, [x0, #152]\n"
        "mov w0, #0\n ret");
}
EXPORT __attribute__((naked)) void longjmp(void *b, int v) {
    __asm__ volatile(
        "ldp x19, x20, [x0, #0]\n ldp x21, x22, [x0, #16]\n ldp x23, x24, [x0, #32]\n ldp x25, x26, [x0, #48]\n"
        "ldp x27, x28, [x0, #64]\n ldp x29, x30, [x0, #80]\n ldr x2, [x0, #96]\n mov sp, x2\n"
        "ldp d8, d9, [x0, #104]\n ldp d10, d11, [x0, #120]\n ldp d12, d13, [x0, #136]\n ldp d14, d15, [x0, #152]\n"
        "cmp w1, #0\n csinc w0, w1, wzr, ne\n ret");
}
EXPORT __attribute__((naked)) int _setjmp(void *b) { __asm__ volatile("b setjmp"); }
EXPORT __attribute__((naked)) void _longjmp(void *b, int v) { __asm__ volatile("b longjmp"); }

/* ---- printf family: enough for the engine's error and debug messages ---- */
/* Integers and strings as C prints them; floating point in fixed notation with the given precision (no %e / %g
 * exponent form: the engine prints numbers through its script engine's own formatter, these only reach logs). */
struct out { char *b; size_t cap, n; };
static void out_c(struct out *o, char c) {
    if (o->n + 1 < o->cap) o->b[o->n] = c;
    o->n++;
}
static void out_pad(struct out *o, int count, char c) {
    while (count-- > 0) out_c(o, c);
}
static void out_field(struct out *o, const char *s, size_t len, const char *prefix, int width, int left, char pad) {
    size_t plen = 0;
    while (prefix[plen]) plen++;
    int fill = width - (int)(len + plen);
    if (!left && pad == ' ') out_pad(o, fill, ' ');
    for (size_t i = 0; i < plen; i++) out_c(o, prefix[i]);
    if (!left && pad == '0') out_pad(o, fill, '0');
    for (size_t i = 0; i < len; i++) out_c(o, s[i]);
    if (left) out_pad(o, fill, ' ');
}
static size_t fmt_u(char *t, unsigned long long v, unsigned base, int upper, int prec) {
    const char *dig = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    char r[32];
    size_t i = 0, n = 0;
    while (v) {
        r[i++] = dig[v % base];
        v /= base;
    }
    while ((int)i < prec) r[i++] = '0';
    if (!i && prec != 0) r[i++] = '0';
    while (i) t[n++] = r[--i];
    return n;
}
EXPORT int vsnprintf(char *b, size_t cap, const char *f, va_list ap) {
    struct out o = {b, cap, 0};
    for (; *f; f++) {
        if (*f != '%') {
            out_c(&o, *f);
            continue;
        }
        f++;
        char pad = ' ';
        int width = 0, prec = -1, lng = 0, left = 0, plus = 0, space = 0, alt = 0;
        for (;; f++) {
            if (*f == '-') left = 1;
            else if (*f == '+') plus = 1;
            else if (*f == ' ') space = 1;
            else if (*f == '#') alt = 1;
            else if (*f == '0') pad = '0';
            else break;
        }
        if (*f == '*') {
            width = va_arg(ap, int);
            if (width < 0) left = 1, width = -width;
            f++;
        } else {
            while (*f >= '0' && *f <= '9') width = width * 10 + (*f++ - '0');
        }
        if (*f == '.') {
            f++;
            prec = 0;
            if (*f == '*') {
                prec = va_arg(ap, int);
                f++;
            } else {
                while (*f >= '0' && *f <= '9') prec = prec * 10 + (*f++ - '0');
            }
        }
        while (*f == 'l' || *f == 'z' || *f == 'j' || *f == 't' || *f == 'h' || *f == 'L' || *f == 'q') {
            if (*f != 'h') lng++;
            f++;
        }
        char t[400];
        size_t n = 0;
        const char *prefix = "";
        if (left || prec >= 0) pad = (*f == 'f' || *f == 'F') && !left ? pad : ' ';
        switch (*f) {
        case 'd': case 'i': {
            long long v = lng ? va_arg(ap, long long) : va_arg(ap, int);
            n = fmt_u(t, v < 0 ? -(unsigned long long)v : (unsigned long long)v, 10, 0, prec);
            prefix = v < 0 ? "-" : plus ? "+" : space ? " " : "";
            break;
        }
        case 'u': case 'x': case 'X': case 'o': {
            unsigned long long v = lng ? va_arg(ap, unsigned long long) : va_arg(ap, unsigned);
            n = fmt_u(t, v, *f == 'u' ? 10 : *f == 'o' ? 8 : 16, *f == 'X', prec);
            if (alt && v && (*f == 'x' || *f == 'X')) prefix = *f == 'x' ? "0x" : "0X";
            break;
        }
        case 'p':
            n = fmt_u(t, (uintptr_t)va_arg(ap, void *), 16, 0, 1);
            prefix = "0x";
            break;
        case 's': {
            const char *s = va_arg(ap, const char *);
            if (!s) s = "(null)";
            size_t len = 0;
            while (s[len] && (prec < 0 || len < (size_t)prec)) len++;
            out_field(&o, s, len, "", width, left, ' ');
            continue;
        }
        case 'c':
            t[n++] = (char)va_arg(ap, int);
            break;
        case 'f': case 'F': case 'g': case 'G': case 'e': case 'E': {
            double d = va_arg(ap, double);
            if (d != d) {
                n = 3, t[0] = 'n', t[1] = 'a', t[2] = 'n';
                break;
            }
            int neg = d < 0;
            if (neg) d = -d;
            prefix = neg ? "-" : plus ? "+" : space ? " " : "";
            if (d > 1e18) {
                n = 3, t[0] = 'i', t[1] = 'n', t[2] = 'f';
                if (d < 1e308 * 10) n = 3, t[0] = 'b', t[1] = 'i', t[2] = 'g';
                break;
            }
            if (prec < 0) prec = 6;
            if (prec > 17) prec = 17;
            double scale = 1;
            for (int i = 0; i < prec; i++) scale *= 10;
            unsigned long long ip = (unsigned long long)d;
            unsigned long long fp = (unsigned long long)((d - (double)ip) * scale + 0.5);
            if ((double)fp >= scale) ip++, fp = 0;
            n = fmt_u(t, ip, 10, 0, 1);
            if (prec > 0) {
                t[n++] = '.';
                n += fmt_u(t + n, fp, 10, 0, prec);
            }
            break;
        }
        case '%':
            out_c(&o, '%');
            continue;
        case 'n':
            *va_arg(ap, int *) = (int)o.n;
            continue;
        default:
            out_c(&o, '?');
            continue;
        }
        out_field(&o, t, n, prefix, width, left, pad);
    }
    if (cap) b[o.n < cap ? o.n : cap - 1] = 0;
    return (int)o.n;
}
EXPORT int snprintf(char *b, size_t cap, const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    int r = vsnprintf(b, cap, f, ap);
    va_end(ap);
    return r;
}
EXPORT int __vsnprintf_chk(char *b, size_t cap, int fl, size_t sl, const char *f, va_list ap) {
    (void)fl;
    if (cap > sl) host_abort("__vsnprintf_chk: buffer overflow");
    return vsnprintf(b, cap, f, ap);
}
EXPORT int __vsprintf_chk(char *b, int fl, size_t sl, const char *f, va_list ap) {
    (void)fl;
    return vsnprintf(b, sl, f, ap);
}
EXPORT int vasprintf(char **out, const char *f, va_list ap) {
    va_list ap2;
    va_copy(ap2, ap);
    int n = vsnprintf(0, 0, f, ap2);
    va_end(ap2);
    *out = malloc((size_t)n + 1);
    if (!*out) return -1;
    return vsnprintf(*out, (size_t)n + 1, f, ap);
}
EXPORT char __sF[3 * 152]; /* bionic's stdin / stdout / stderr FILEs: only their addresses are used */
EXPORT int vfprintf(void *fp, const char *f, va_list ap) {
    char t[1024];
    (void)fp;
    int r = vsnprintf(t, sizeof t, f, ap);
    host_log(t);
    return r;
}
EXPORT int fprintf(void *fp, const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    int r = vfprintf(fp, f, ap);
    va_end(ap);
    return r;
}
EXPORT int fputs(const char *s, void *fp) { (void)fp; host_log(s); return 0; }
EXPORT int fputc(int c, void *fp) {
    char t[2] = {(char)c, 0};
    (void)fp;
    host_log(t);
    return c;
}
EXPORT int fflush(void *fp) { (void)fp; return 0; }
EXPORT int __android_log_write(int prio, const char *tag, const char *text) {
    (void)prio;
    (void)tag;
    host_log(text);
    return 1;
}
EXPORT int __android_log_print(int prio, const char *tag, const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    (void)prio;
    (void)tag;
    int r = vfprintf(0, f, ap);
    va_end(ap);
    return r;
}
EXPORT void openlog(const char *a, int b, int c) { (void)a; (void)b; (void)c; }
EXPORT void closelog(void) {}
EXPORT void syslog(int p, const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    (void)p;
    vfprintf(0, f, ap);
    va_end(ap);
}

EXPORT void abort(void) { host_abort("abort()"); }
EXPORT void exit(int c) { (void)c; host_abort("exit()"); }
EXPORT void android_set_abort_message(const char *m) { host_log(m); }
EXPORT void __stack_chk_fail(void) { host_abort("stack check failed"); }
static int g_errno;
EXPORT int *__errno(void) { return &g_errno; }
EXPORT int __cxa_atexit(void (*f)(void *), void *a, void *d) { (void)f; (void)a; (void)d; return 0; }
EXPORT void __cxa_finalize(void *d) { (void)d; }
EXPORT long sysconf(int n) { return n == 39 /* _SC_PAGESIZE */ ? 4096 : 1; }
EXPORT int sched_yield(void) { return 0; }
EXPORT int nanosleep(const void *a, void *b) { (void)a; (void)b; return 0; }
EXPORT char *strerror(int e) { (void)e; return "error"; }

/* ---- pthreads: the engine runs on one thread ---- */
EXPORT int pthread_mutex_init(void *m, const void *a) { (void)m; (void)a; return 0; }
EXPORT int pthread_mutex_destroy(void *m) { (void)m; return 0; }
EXPORT int pthread_mutex_lock(void *m) { (void)m; return 0; }
EXPORT int pthread_mutex_trylock(void *m) { (void)m; return 0; }
EXPORT int pthread_mutex_unlock(void *m) { (void)m; return 0; }
EXPORT int pthread_mutexattr_init(void *a) { (void)a; return 0; }
EXPORT int pthread_mutexattr_destroy(void *a) { (void)a; return 0; }
EXPORT int pthread_mutexattr_settype(void *a, int t) { (void)a; (void)t; return 0; }
EXPORT int pthread_cond_broadcast(void *c) { (void)c; return 0; }
EXPORT int pthread_cond_signal(void *c) { (void)c; return 0; }
EXPORT int pthread_cond_destroy(void *c) { (void)c; return 0; }
EXPORT long pthread_self(void) { return 1; }
EXPORT int pthread_equal(long a, long b) { return a == b; }
EXPORT int pthread_once(int *o, void (*f)(void)) {
    if (!*o) {
        *o = 1;
        f();
    }
    return 0;
}
#define NKEYS 128
static void *g_keys[NKEYS];
static unsigned g_nkeys;
EXPORT int pthread_key_create(unsigned *k, void (*d)(void *)) {
    (void)d;
    if (g_nkeys >= NKEYS) return 11 /* EAGAIN */;
    *k = g_nkeys++;
    return 0;
}
EXPORT int pthread_key_delete(unsigned k) { (void)k; return 0; }
EXPORT void *pthread_getspecific(unsigned k) { return k < NKEYS ? g_keys[k] : 0; }
EXPORT int pthread_setspecific(unsigned k, const void *v) {
    if (k >= NKEYS) return 22 /* EINVAL */;
    g_keys[k] = (void *)v;
    return 0;
}

/* ---- locale / ctype: the "C" locale only ---- */
struct lconv_ { char *decimal_point, *thousands_sep, *grouping; };
static struct lconv_ g_lc = {".", "", ""};
EXPORT void *localeconv(void) { return &g_lc; }
EXPORT void *newlocale(int m, const char *n, void *b) { (void)m; (void)n; (void)b; return (void *)&g_lc; }
EXPORT void *uselocale(void *l) { (void)l; return (void *)&g_lc; }
EXPORT void freelocale(void *l) { (void)l; }
EXPORT char *setlocale(int c, const char *n) { (void)c; (void)n; return "C"; }
EXPORT size_t __ctype_get_mb_cur_max(void) { return 1; }
EXPORT int isdigit_l(int c, void *l) { (void)l; return c >= '0' && c <= '9'; }
EXPORT int isxdigit_l(int c, void *l) {
    (void)l;
    return (c >= '0' && c <= '9') || ((c | 32) >= 'a' && (c | 32) <= 'f');
}
EXPORT int islower_l(int c, void *l) { (void)l; return c >= 'a' && c <= 'z'; }
EXPORT int isupper_l(int c, void *l) { (void)l; return c >= 'A' && c <= 'Z'; }
EXPORT int tolower_l(int c, void *l) { (void)l; return c >= 'A' && c <= 'Z' ? c + 32 : c; }
EXPORT int toupper_l(int c, void *l) { (void)l; return c >= 'a' && c <= 'z' ? c - 32 : c; }
EXPORT int towlower_l(int c, void *l) { return tolower_l(c, l); }
EXPORT int towupper_l(int c, void *l) { return toupper_l(c, l); }
EXPORT int iswlower_l(int c, void *l) { return islower_l(c, l); }
EXPORT int iswupper_l(int c, void *l) { return isupper_l(c, l); }
EXPORT int iswdigit_l(int c, void *l) { return isdigit_l(c, l); }
EXPORT int iswxdigit_l(int c, void *l) { return isxdigit_l(c, l); }
EXPORT int iswalpha_l(int c, void *l) { return islower_l(c, l) || isupper_l(c, l); }
EXPORT int iswspace_l(int c, void *l) { (void)l; return c == ' ' || (c >= 9 && c <= 13); }
EXPORT int iswblank_l(int c, void *l) { (void)l; return c == ' ' || c == '\t'; }
EXPORT int iswcntrl_l(int c, void *l) { (void)l; return c < 32 || c == 127; }
EXPORT int iswprint_l(int c, void *l) { (void)l; return c >= 32 && c < 127; }
EXPORT int iswpunct_l(int c, void *l) { return iswprint_l(c, l) && c != ' ' && !iswalpha_l(c, l) && !isdigit_l(c, l); }
EXPORT int btowc(int c) { return c < 128 ? c : -1; }
EXPORT int wctob(int c) { return c < 128 ? c : -1; }
EXPORT size_t mbrtowc(int *pwc, const char *s, size_t n, void *ps) {
    (void)ps;
    if (!s) return 0;
    if (!n) return (size_t)-2;
    if (pwc) *pwc = (uint8_t)*s;
    return *s ? 1 : 0;
}
EXPORT int mbtowc(int *pwc, const char *s, size_t n) { return (int)mbrtowc(pwc, s, n, 0); }
EXPORT size_t mbrlen(const char *s, size_t n, void *ps) { return mbrtowc(0, s, n, ps); }
EXPORT size_t wcrtomb(char *s, int wc, void *ps) {
    (void)ps;
    if (s) *s = (char)wc;
    return 1;
}

/* ---- integer parsing ---- */
static unsigned long long parse_u(const char *s, char **end, int base, int *neg) {
    const char *start = s;
    while (*s == ' ' || (*s >= 9 && *s <= 13)) s++;
    *neg = 0;
    if (*s == '-' || *s == '+') *neg = *s++ == '-';
    if ((base == 0 || base == 16) && s[0] == '0' && (s[1] | 32) == 'x') {
        s += 2;
        base = 16;
    } else if (base == 0) {
        base = s[0] == '0' ? 8 : 10;
    }
    unsigned long long v = 0;
    const char *digits = s;
    for (;; s++) {
        int d = *s >= '0' && *s <= '9' ? *s - '0' : (*s | 32) >= 'a' && (*s | 32) <= 'z' ? (*s | 32) - 'a' + 10 : 99;
        if (d >= base) break;
        v = v * (unsigned)base + (unsigned)d;
    }
    if (end) *end = (char *)(s == digits ? start : s);
    return v;
}
EXPORT long long strtoll(const char *s, char **e, int b) {
    int n;
    unsigned long long v = parse_u(s, e, b, &n);
    return n ? -(long long)v : (long long)v;
}
EXPORT long strtol(const char *s, char **e, int b) { return (long)strtoll(s, e, b); }
EXPORT unsigned long long strtoull(const char *s, char **e, int b) {
    int n;
    unsigned long long v = parse_u(s, e, b, &n);
    return n ? -v : v;
}
EXPORT unsigned long strtoul(const char *s, char **e, int b) { return (unsigned long)strtoull(s, e, b); }
EXPORT long long strtoll_l(const char *s, char **e, int b, void *l) { (void)l; return strtoll(s, e, b); }
EXPORT unsigned long long strtoull_l(const char *s, char **e, int b, void *l) { (void)l; return strtoull(s, e, b); }

/* ---- floating-point parsing: strtod, strtof ----
 * Rounded once, to nearest with ties to even, straight to the target format, as bionic's gdtoa (strtodg) parses:
 * the number is held exactly as num / den * 2^bexp in big integers, long division gives the quotient's top bits and
 * the remainder is the sticky bit. Rounding to double first and then to float rounds twice: when the double lands
 * exactly halfway between two floats, the float comes out one ulp off.
 * Digits past the first MAX_DIGITS significant ones only count as "more than the digits kept": every value where
 * rounding to a double or float changes (representable values and the halfway points between them, multiples of
 * 2^-1075 at the finest) has fewer than 800 significant digits, so the dropped digits can only break a tie. */
#define ERANGE_ 34
#define BIG_WORDS 160 /* 5120 bits: the largest operand (800 hex digits, the divisor shifted to match) needs ~3300 */
#define MAX_DIGITS 800
struct big { uint32_t w[BIG_WORDS]; int n; };
struct float_format { int mant, emin, emax, bits; }; /* stored mantissa bits, exponent range, total width */
static const struct float_format F32 = {23, -126, 127, 32}, F64 = {52, -1022, 1023, 64};

static void big_trim(struct big *b) {
    while (b->n && !b->w[b->n - 1]) b->n--;
}
static void big_muladd(struct big *b, uint32_t m, uint32_t a) {
    uint64_t c = a;
    for (int i = 0; i < b->n; i++) {
        c += (uint64_t)b->w[i] * m;
        b->w[i] = (uint32_t)c;
        c >>= 32;
    }
    if (c) b->w[b->n++] = (uint32_t)c;
}
static void big_shl(struct big *b, long bits) {
    if (!b->n || !bits) return;
    int words = (int)(bits / 32), r = (int)(bits % 32), n = b->n + words + 1;
    if (n > BIG_WORDS) host_abort("strtod: number out of the parser's range");
    for (int i = n - 1; i >= words; i--) {
        int j = i - words;
        uint32_t hi = j < b->n ? b->w[j] : 0, lo = j > 0 && j - 1 < b->n ? b->w[j - 1] : 0;
        b->w[i] = r ? hi << r | lo >> (32 - r) : hi;
    }
    for (int i = 0; i < words; i++) b->w[i] = 0;
    b->n = n;
    big_trim(b);
}
static void big_shr1(struct big *b) {
    for (int i = 0; i < b->n; i++) b->w[i] = b->w[i] >> 1 | (i + 1 < b->n ? b->w[i + 1] << 31 : 0);
    big_trim(b);
}
static int big_cmp(const struct big *a, const struct big *b) {
    if (a->n != b->n) return a->n < b->n ? -1 : 1;
    for (int i = a->n - 1; i >= 0; i--)
        if (a->w[i] != b->w[i]) return a->w[i] < b->w[i] ? -1 : 1;
    return 0;
}
static void big_sub(struct big *a, const struct big *b) { /* a >= b */
    uint64_t borrow = 0;
    for (int i = 0; i < a->n; i++) {
        uint64_t v = (uint64_t)a->w[i] - (i < b->n ? b->w[i] : 0) - borrow;
        a->w[i] = (uint32_t)v;
        borrow = v >> 63;
    }
    big_trim(a);
}
static long big_bits(const struct big *b) { return b->n ? 32L * b->n - __builtin_clz(b->w[b->n - 1]) : 0; }

/* The format's bits (sign clear) of num / den * 2^bexp (num, den > 0) rounded once; `sticky`: the number is a little
 * more than that (digits dropped). Sets errno to ERANGE on overflow and on an inexact result below the normal range
 * (zero included), as gdtoa does. */
static uint64_t round_ratio(struct big *num, struct big *den, long bexp, int sticky, const struct float_format *f) {
    const int P = f->mant + 1, T = P + 2; /* quotient bits: the mantissa, a half bit and one more below it */
    long s = T - 1 - (big_bits(num) - big_bits(den)); /* num * 2^s / den is in (2^(T-2), 2^T) */
    if (s > 0) big_shl(num, s);
    else big_shl(den, -s);
    big_shl(den, T - 1);
    if (big_cmp(num, den) < 0) big_shl(num, 1), s++; /* now in [2^(T-1), 2^T) */
    uint64_t q = 0;
    for (int i = T - 1; i >= 0; i--) {
        if (big_cmp(num, den) >= 0) big_sub(num, den), q |= 1ULL << i;
        if (i) big_shr1(den); /* exact: den was shifted left by T - 1 */
    }
    sticky |= num->n != 0;
    long e2 = bexp - s + T - 1; /* the exponent of q's top bit */
    int drop = T - P;           /* bits below the mantissa: 2, more below the normal range */
    if (e2 < f->emin) drop += f->emin - e2 > 62 ? 62 : (int)(f->emin - e2);
    uint64_t kept = drop < 64 ? q >> drop : 0, half = q >> (drop - 1) & 1;
    int rest = sticky || (q & ((1ULL << (drop - 1)) - 1)) != 0;
    if (half && (rest || (kept & 1))) kept++;
    uint64_t hidden = 1ULL << f->mant;
    if (e2 < f->emin) { /* below the normal range: kept counts units of the smallest subnormal */
        if ((half || rest) && kept < hidden) g_errno = ERANGE_;
        return kept; /* kept == hidden is the smallest normal number */
    }
    if (kept >> P) kept >>= 1, e2++;
    if (e2 > f->emax) {
        g_errno = ERANGE_;
        return (uint64_t)(2 * f->emax + 1) << f->mant;
    }
    return (uint64_t)(e2 + f->emax) << f->mant | (kept & (hidden - 1));
}

static int digit_of(char c, int base) {
    int d = c >= '0' && c <= '9' ? c - '0' : (c | 32) >= 'a' && (c | 32) <= 'f' ? (c | 32) - 'a' + 10 : 99;
    return d < base ? d : -1;
}
static int starts_with_ci(const char *s, const char *word) {
    for (; *word; s++, word++)
        if ((*s | 32) != *word) return 0;
    return 1;
}
/* strtod / strtof (C locale): decimal, hex (0x...p...), inf / infinity, nan / nan(chars); the format's bits. */
static uint64_t parse_float(const char *s, char **end, const struct float_format *f) {
    const char *p = s;
    while (*p == ' ' || (*p >= 9 && *p <= 13)) p++;
    uint64_t sign = 0, inf = (uint64_t)(2 * f->emax + 1) << f->mant;
    if (*p == '-' || *p == '+') sign = (uint64_t)(*p++ == '-') << (f->bits - 1);
    if (starts_with_ci(p, "inf")) {
        *end = (char *)(p + (starts_with_ci(p, "infinity") ? 8 : 3));
        return sign | inf;
    }
    if (starts_with_ci(p, "nan")) {
        p += 3;
        if (*p == '(') {
            const char *q = p + 1;
            while (digit_of(*q, 10) >= 0 || ((*q | 32) >= 'a' && (*q | 32) <= 'z') || *q == '_') q++;
            if (*q == ')') p = q + 1;
        }
        *end = (char *)p;
        return sign | inf | 1ULL << (f->mant - 1);
    }
    int base = p[0] == '0' && (p[1] | 32) == 'x' && (digit_of(p[2], 16) >= 0 || (p[2] == '.' && digit_of(p[3], 16) >= 0))
                   ? 16 : 10;
    if (base == 16) p += 2;
    struct big num = {.n = 0}, den = {.w = {1}, .n = 1};
    int kept = 0, any = 0, point = 0, sticky = 0;
    long dexp = 0; /* the number is num * base^dexp (times 2^ or 10^ the exponent part) */
    for (;; p++) {
        if (*p == '.' && !point) {
            point = 1;
            continue;
        }
        int d = digit_of(*p, base);
        if (d < 0) break;
        any = 1;
        if (kept < MAX_DIGITS) {
            if (kept || d) big_muladd(&num, (uint32_t)base, (uint32_t)d), kept++;
            dexp -= point;
        } else {
            sticky |= d != 0;
            dexp += !point;
        }
    }
    if (!any) {
        *end = (char *)s;
        return 0;
    }
    long exp = 0;
    if ((*p | 32) == (base == 16 ? 'p' : 'e')) {
        const char *e = p + 1;
        int neg = *e == '-';
        if (*e == '-' || *e == '+') e++;
        if (digit_of(*e, 10) >= 0) {
            for (; digit_of(*e, 10) >= 0; e++)
                if (exp < 100000000) exp = exp * 10 + (*e - '0');
            if (neg) exp = -exp;
            p = e;
        }
    }
    *end = (char *)p;
    if (!num.n) return sign;
    long bexp;
    if (base == 16) {
        bexp = 4 * dexp + exp;
        long magnitude = 4 * (kept + dexp) + exp; /* the number is below 2^magnitude */
        if (magnitude > 1100) return g_errno = ERANGE_, sign | inf;
        if (magnitude < -1200) return g_errno = ERANGE_, sign;
    } else {
        long e10 = dexp + exp, magnitude = kept + e10; /* the number is below 10^magnitude */
        if (magnitude > 310) return g_errno = ERANGE_, sign | inf;
        if (magnitude < -330) return g_errno = ERANGE_, sign;
        static const uint32_t pow10[] = {1, 10, 100, 1000, 10000, 100000, 1000000, 10000000, 100000000, 1000000000};
        for (long i = e10; i > 0; i -= i > 9 ? 9 : i) big_muladd(&num, pow10[i > 9 ? 9 : i], 0);
        for (long i = -e10; i > 0; i -= i > 13 ? 13 : 1) big_muladd(&den, i > 13 ? 1220703125u /* 5^13 */ : 5, 0);
        bexp = e10 < 0 ? e10 : 0; /* 10^-k = 5^-k * 2^-k */
    }
    return sign | round_ratio(&num, &den, bexp, sticky, f);
}
EXPORT double strtod(const char *s, char **e) {
    char *end;
    union { uint64_t u; double d; } v = {parse_float(s, &end, &F64)};
    if (e) *e = end;
    return v.d;
}
EXPORT float strtof(const char *s, char **e) {
    char *end;
    union { uint32_t u; float f; } v = {(uint32_t)parse_float(s, &end, &F32)};
    if (e) *e = end;
    return v.f;
}

/* ---- C++ exception unwinding: dl_iterate_phdr over the engine library only (the host fills this in) ---- */
struct dl_phdr_info_ { uintptr_t addr; const char *name; const void *phdr; uint16_t phnum; };
EXPORT struct dl_phdr_info_ __engine_phdr_info;
EXPORT int dl_iterate_phdr(int (*cb)(struct dl_phdr_info_ *, size_t, void *), void *data) {
    return cb(&__engine_phdr_info, sizeof __engine_phdr_info, data);
}
