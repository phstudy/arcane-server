/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/* The host calls the guest C library (guest/shim.c) makes with `svc #0`, the number in x8. Arguments and results
 * follow the AArch64 procedure call standard (x0.. / d0..). guest_cpu.cpp implements each one; the loader's trap
 * stubs for missing imports use HOSTCALL_MISSING_IMPORT + their index. Shared by the guest and the host build, so
 * plain #defines only. */
#ifndef CAS_JIT_HOSTCALLS_H
#define CAS_JIT_HOSTCALLS_H

#define HOSTCALL_LOG 1          /* (const char *message) */
#define HOSTCALL_ABORT 2        /* (const char *reason): no return */
#define HOSTCALL_GETTIMEOFDAY 3 /* (struct timeval *, void *): 0 */
#define HOSTCALL_MORECORE 4     /* (uintptr_t heap_end, size_t need): the new heap end, 0 when the heap is full */
#define HOSTCALL_SIN 10
#define HOSTCALL_COS 11
#define HOSTCALL_TAN 12
#define HOSTCALL_ASIN 13
#define HOSTCALL_ACOS 14
#define HOSTCALL_ATAN 15
#define HOSTCALL_ATAN2 16
#define HOSTCALL_EXP 17
#define HOSTCALL_LOGARITHM 18
#define HOSTCALL_POW 19
#define HOSTCALL_FMOD 20
#define HOSTCALL_RETURN 999           /* the return address of a host-started guest call: stop the CPU */
#define HOSTCALL_MISSING_IMPORT 1000  /* + index: an import neither the shim nor the engine defines */

#endif
