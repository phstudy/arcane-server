/*
 * SPDX-License-Identifier: GPL-3.0-only WITH additional permission (see main.cpp)
 * Copyright (C) the arcane-server contributors
 */
/*
 * The engine protocol cas_jit speaks on stdin / stdout (the battle server's EngineProcess,
 * src/arcane_server/battle_server/engine.py, is the other side; a test keeps the op numbers equal).
 * All integers little endian. One process can host many battles.
 *   request : u32 len | u8 op | payload[len-1]
 *   response: u32 len | u8 status (0 ok, 1 error) | payload[len-1]
 * Ops (payload layouts):
 *   OP_VERSION   ()                                   -> i32 version
 *   OP_SCRIPT    (bytes script)                       -> ()            cache the battle script for later bootstraps
 *   OP_INIT      ()                                   -> i32 battle_id
 *   OP_BOOTSTRAP (i32 id, u8 debug, bytes bootstrap)  -> ()            uses the cached script
 *   OP_BEGIN     (i32 id)                             -> ()
 *   OP_MESSAGE   (i32 id, u8 player, bytes msg)       -> ()
 *   OP_FORFEIT   (i32 id, u8 player)                  -> ()
 *   OP_UPDATE    (i32 id, f32 dt, f32 udt, i32 flags, i64 now) -> bytes result (the update result buffer)
 *   OP_CATCHUP   (i32 id)                             -> bytes catch-up buffer
 *   OP_SETVALUE  (i32 id, i32 key, i64 value)         -> ()
 *   OP_SHUTDOWN  (i32 id)                             -> ()
 *   OP_ISV2      (i32 id)                             -> u8
 *   OP_MEM       (i32 id)                             -> u32 total mem
 * Every op that takes a battle id reports the engine's fatal error (status 1, payload = message) if the battle has
 * one after the call. A guest error (the engine faulted, aborted or called a function the guest C library lacks) is
 * answered with status 1 and the message "cas_jit: ...", and the process exits: its guest state is no longer usable.
 */
#pragma once

#include <cstdio>

#include "machine.h"

namespace cas_jit {

enum Op : u8 {
    OP_VERSION = 1, OP_SCRIPT, OP_INIT, OP_BOOTSTRAP, OP_BEGIN, OP_MESSAGE, OP_FORFEIT, OP_UPDATE,
    OP_CATCHUP, OP_SETVALUE, OP_SHUTDOWN, OP_ISV2, OP_MEM,
};

/* Serves requests until `in` ends (returns 0) or a guest error (returns 4, after answering the request with it). */
int serve(Machine &machine, std::FILE *in, std::FILE *out, int max_battles);

}  // namespace cas_jit
