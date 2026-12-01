/*
 * SPDX-License-Identifier: GPL-3.0-only WITH additional permission (below)
 * Copyright (C) the arcane-server contributors
 *
 * This program (cas_jit) is free software: you can redistribute it and/or modify it under the terms of the GNU
 * General Public License as published by the Free Software Foundation, version 3.
 *
 * Additional permission under GNU GPL version 3 section 7: if you modify cas_jit by linking or combining it with
 * the battle engine library shipped in the game client (libcas-battle.so), or a modified version of that library,
 * the licensors of cas_jit grant you additional permission to convey the resulting work. Corresponding Source for a
 * non-source form of such a combination need not include the source code of that library.
 *
 * This permission concerns cas_jit only. It gives you no right to distribute the engine library itself, which
 * belongs to its owners: take it from your own copy of the game client; this project does not distribute it.
 */
/*
 * cas_jit: runs the client's battle engine (libcas-battle.so, Android arm64) on any host as a server-side process.
 * The library's machine code runs in an AArch64 JIT (Dynarmic, third_party/dynarmic) against a small guest C library
 * (guest/shim.c, built into this program) instead of Android's, so no Android system files are needed.
 *
 *   cas_jit [--fixed-time UNIX_SECONDS] ENGINE.so [MAX_BATTLES]
 *   cas_jit --check ENGINE.so      loads the library, prints its engine version and the imports the guest C library
 *                                  lacks (each fails a battle that reaches it, naming itself), exits 0 if it loads
 *
 * Speaks the engine protocol on stdin / stdout (protocol.h). --fixed-time pins the clock the engine reads (it seeds
 * its script engine's random numbers from it): one input then gives the same output on every run and host.
 */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#include "machine.h"
#include "protocol.h"
#include "shim_blob.h"

using namespace cas_jit;

static int usage() {
    std::fprintf(stderr, "usage: cas_jit [--fixed-time UNIX_SECONDS] ENGINE.so [MAX_BATTLES]\n"
                         "       cas_jit --check ENGINE.so\n");
    return 64;
}

int main(int argc, char **argv) {
    MachineOptions options;
    options.log = [](const std::string &s) { std::fprintf(stderr, "[engine] %s\n", s.c_str()); };
    bool check = false;
    int i = 1;
    for (; i < argc && argv[i][0] == '-' && argv[i][1] == '-'; i++) {
        if (!std::strcmp(argv[i], "--fixed-time") && i + 1 < argc) {
            char *end;
            long long t = std::strtoll(argv[++i], &end, 10);
            if (*end) return usage();
            options.fixed_time_us = static_cast<std::int64_t>(t) * 1000000;
        } else if (!std::strcmp(argv[i], "--check")) {
            check = true;
        } else {
            return usage();
        }
    }
    if (i >= argc || argc - i > 2) return usage();
    const char *engine_path = argv[i];
    int max_battles = argc - i > 1 ? std::atoi(argv[i + 1]) : 64;

    std::ifstream f(engine_path, std::ios::binary);
    if (!f) {
        std::fprintf(stderr, "cas_jit: cannot read %s\n", engine_path);
        return 66;
    }
    std::vector<u8> engine((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    try {
        Machine machine(std::vector<u8>(kShim, kShim + kShimSize), engine, options);
        if (check) {
            std::printf("engine version %d\n", static_cast<int>(machine.call("Battle_GetVersion")));
            for (const auto &name : machine.missing_imports()) std::printf("not in the guest C library: %s\n", name.c_str());
            return 0;
        }
        return serve(machine, stdin, stdout, max_battles);
    } catch (const std::exception &e) {
        std::fprintf(stderr, "cas_jit: %s: %s\n", engine_path, e.what());
        return 65;
    }
}
