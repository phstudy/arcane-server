/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/* The guest C library (guest/shim.c, built by build.py guest), embedded by CMake (CAS_JIT_SHIM). */
#pragma once

#include <cstddef>

extern const unsigned char kShim[];
extern const std::size_t kShimSize;
