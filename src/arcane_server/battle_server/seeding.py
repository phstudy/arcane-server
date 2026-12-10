"""A battle's randomness from a seed. The original engine seeds Math.random and Duktape's sort pivots from the clock
and its heap address, so the same battle plays differently on every run and every host. A seeded script plays it
the same everywhere: on a hosted battle server, on a phone's own, and in a replay that checks a result.

The seed is keyed by a server secret: a client knows its battle's id (the websocket URL carries it) and has the
script, and with an id-only seed it could compute every die roll ahead and pick the option that crits."""

from __future__ import annotations

import hashlib
import hmac
from functools import cache
from pathlib import Path

JS = Path(__file__).parent / "js"
SORT_SEED_XOR = 0x5BD1E995  # the sort pivots' generator: seeded apart from Math.random's
STRICT = '"use strict";'  # the battle script's first statement: the prefix goes after it, keeping it strict

# mulberry32 (insearch.js draws a try's numbers with the same one). Duktape has no Math.imul, so the 32-bit multiply
# is written out (same results).
_MULBERRY = ("var __im=function(a,b){var h=(a>>>16)&0xffff,l=a&0xffff;return(l*b+(((h*b)&0xffff)<<16))|0};"
             "var __mb=function(seed){var a=seed>>>0;return function(){a=(a+0x6d2b79f5)>>>0;var t=a;"
             "t=__im(t^(t>>>15),t|1);t^=t+__im(t^(t>>>7),t|61);return((t^(t>>>14))>>>0)/4294967296}};")


def battle_seed(battle_id: str, secret: str) -> int:
    """A battle's seed, 1..2^31-1: HMAC-SHA256 of its id under `secret` (the battle server's)."""
    digest = hmac.new(secret.encode(), battle_id.encode(), hashlib.sha256).digest()
    return (int.from_bytes(digest[:4], "little") & 0x7FFFFFFF) or 1


@cache
def _duk_sort() -> str:
    return (JS / "duk_sort.js").read_text(encoding="utf-8")


def prefix(seed: int) -> str:
    """What seeds a script: Math.random and the sort pivots from `seed`, the seed as __battleSeed (the in-script
    search's tries draw from it: insearch.js), and `duk_sort.js`, which replaces Array.prototype.sort with Duktape's
    own algorithm drawing its pivots from the seeded generator."""
    seed = (int(seed) & 0x7FFFFFFF) or 1
    return ("var G=Function('return this')();" + _MULBERRY
            + f"G.__battleSeed={seed};Math.random=__mb({seed});G.__dukSortRandom=__mb(({seed}^{SORT_SEED_XOR})>>>0);\n"
            + _duk_sort())


def seeded_js(js: str, seed: int) -> str:
    """The script text seeded (prefix), after its "use strict" directive when it has one: the script stays strict."""
    if js.startswith(STRICT):
        return STRICT + prefix(seed) + js[len(STRICT):]
    return prefix(seed) + js
