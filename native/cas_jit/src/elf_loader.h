/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
/* A minimal loader for ELF64 AArch64 shared objects into guest memory at a fixed base: PT_LOAD segments, the
 * relocations an Android arm64 library uses (RELATIVE, ABS64, GLOB_DAT, JUMP_SLOT, and RELR-packed relative ones),
 * DT_INIT / DT_INIT_ARRAY. Imports are resolved through a callback (the machine resolves against the guest C library
 * and gives everything else a stub that names itself when called). */
#pragma once

#include <functional>
#include <map>
#include <string>
#include <vector>

#include "guest_memory.h"

namespace cas_jit {

struct ElfError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

struct LoadedModule {
    u64 base = 0;
    u64 size = 0;                       // the loaded span from base, rounded to GuestMemory::kGranule
    std::map<std::string, u64> exports; // defined dynamic symbols -> guest address
    std::vector<u64> init;              // DT_INIT, then DT_INIT_ARRAY, in order
    u64 phdr = 0;                       // guest address of the program headers (for dl_iterate_phdr)
    u16 phnum = 0;
    std::vector<std::string> imports;   // the undefined symbols resolved through the callback, in order
};

/* `resolve(name)` returns the guest address of an import. Throws ElfError on a malformed or unsupported file, and
 * when the module does not fit in `max_size`. */
LoadedModule load_elf(GuestMemory &mem, u64 base, u64 max_size, const std::vector<u8> &image,
                      const std::function<u64(const std::string &)> &resolve);

}  // namespace cas_jit
