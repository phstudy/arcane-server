"""The battle script (gamedata `battleScript`: '//$sz' + uncompressed length + zlib stream of minified JS) and the
server's fixes to bugs in it: the ones below break a battle; ability_fixes.py holds the abilities that did not do what
they say.

Each fix replaces one exact snippet of the original script (`FIXES`); one that is missing or appears more than once
fails the startup (`problems`, a content check), so a different gamedata cannot silently skip a fix or patch the
wrong place. The fixed script is compressed at zlib level 9 and written into the gamedata by `write_script`: over
the original in its own slot when it fits (nothing else in the file moves), else as a new vector at the file's end
(4-aligned) with the field pointing to it (the old slot's bytes stay, unreferenced). Who gets it:
- the battle server plays remote battles with it (battle_server/__main__.py);
- a client downloading the whole gamedata gets it (served_gamedata.py);
- the gamedata delta (a server that hands out no client files) keeps the original's script bytes, so it carries none
  of the script and old multiplayer apps get what they got before; the public multiplayer app writes its own fixed
  script into its own copy the same way (the patcher's ScriptFixes, from this list: `fixes_text`).
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from functools import cache

from arcane_server import flatbuf
from arcane_server.ability_fixes import ABILITY_FIXES

SCRIPT_MAGIC = b"//$sz"


def decode(raw: bytes) -> str:
    if not raw.startswith(SCRIPT_MAGIC) or len(raw) < len(SCRIPT_MAGIC) + 4:
        raise RuntimeError("battleScript missing //$sz header")
    expected = struct.unpack_from("<I", raw, len(SCRIPT_MAGIC))[0]
    js = zlib.decompress(raw[len(SCRIPT_MAGIC) + 4:])
    if len(js) != expected:
        raise RuntimeError(f"battleScript uncompressed size mismatch: {len(js)} != {expected}")
    return js.decode("utf-8")


def encode(js: str, level: int = 6) -> bytes:
    raw = js.encode("utf-8")
    return SCRIPT_MAGIC + struct.pack("<I", len(raw)) + zlib.compress(raw, level)


@dataclass(frozen=True)
class Fix:
    name: str
    find: str  # appears once in the original script
    replace: str
    why: str


FIXES: tuple[Fix, ...] = (
    Fix(
        name="donald-cleanse-reentry",
        # Donald Duck's passive (class Ol, Xwt): at full Charged he cleanses his Harmful effects (p8) and sets the
        # once-only flag Jwt (in Zwt) only after the cleanse has run. A removed Harmful effect that inflicts another
        # when it ends ($a -> t4) fires his "Harmful effect received" hook (T0 -> Xwt) inside the cleanse; the flag is
        # still unset, so he cleanses again, which removes that effect again, and so on until the call stack
        # overflows and the battle fails (measured: about 1 battle in 60 of a line-up with him; the original engine
        # fails at the same turn of the same seed). His description: Charged is lost on Empowered and cannot be gained
        # while Empowered, i.e. once per trigger. The flag is now set before the cleanse and reset after it, so Zwt()
        # still decides it as before.
        find="(t=new p8(1,!0),this.ui(this,t,!1),this.Zwt())",
        replace="(this.Jwt=!0,t=new p8(1,!0),this.ui(this,t,!1),this.Jwt=!1,this.Zwt())",
        why="a re-entrant cleanse loop overflows the call stack",
    ),
    Fix(
        name="beast-speed-meter-feedback",
        # The Beast's Master of the Castle (class Hv) records every Speed Meter gain (st) an opponent gets in `lot`;
        # his triggered ability (Rv) then walks `lot` and grants himself a share of each. Facing Genie Jafar's
        # Empowered Hourglass ("Genie Jafar gains Speed Meter if the affected opponent gains Speed Meter"), each share
        # the Beast takes gives Genie Jafar a gain, which is appended to the `lot` being walked: the loop never ends
        # and the battle hangs inside one turn (measured: the original engine never returns from that update). The
        # walk now covers the gains recorded when it starts; later ones were never part of that resolution anyway
        # (the ability fires once until his list is reset).
        find="for(var n=0,i=t.lot;n<i.length;n++)",
        replace="for(var n=0,i=t.lot.slice();n<i.length;n++)",
        why="a feedback loop with Genie Jafar's Empowered Hourglass hangs the battle",
    ),
    Fix(
        name="pooh-special-without-targets",
        # One of Winnie the Pooh's specials (gH) picks a random target from its target list without checking that
        # the list has any: with none it reads a property of undefined and the script throws (measured, original
        # engine: TypeError, the battle fails). It now does nothing, as when it has no caster.
        find="return!(!a||!c||(h=this.g$.Ent,o=this.g$.rNn",
        replace="return!(!a||!a.length||!c||(h=this.g$.Ent,o=this.g$.rNn",
        why="the special throws when it has no target",
    ),
    Fix(
        name="genie-hourglass-copy-loop",
        # Genie Jafar's Empowered Hourglass (C_) gives its caster a copy of every Speed Meter gain (st) the affected
        # opponent gets. A copy that lands on a unit carrying another Hourglass is copied again, and two Hourglasses
        # (Genie Jafar on both sides) pass the gain back and forth until the call stack overflows (measured: the
        # original engine fails at the same turn of the same seed). A copy made by an Hourglass is no longer copied.
        find="n instanceof st&&(t=n.Ru())&&this.Z6&&this.Z6.ui(this.Z6,t)",
        replace="n instanceof st&&!n._hgCopy&&(t=n.Ru())&&this.Z6&&(t._hgCopy=!0,this.Z6.ui(this.Z6,t))",
        why="two Empowered Hourglasses copy a Speed Meter gain back and forth",
    ),
    Fix(
        name="triggers-tower-attack-on-imposter",
        # Trigger's Tower's attack (Ul) keeps its caster and, when the caster has the tower's upgrade, adds the
        # tower's bonus from the caster (awt, a method only the tower class yl has). Pain and Panic's Imposter copies
        # the target's basic attack: an Imposter of the tower runs this attack with Pain and Panic as the caster,
        # whose upgrade check passes (its slot index is undefined) and who has no awt, so the script throws (measured,
        # original engine: TypeError, the battle fails). The bonus is now only added by a caster that has it.
        find="r.on().x2(r.uX)&&(i=r.vwt.awt(),n.Kc(r.on(),i))",
        replace="r.on().x2(r.uX)&&r.vwt.awt&&(i=r.vwt.awt(),n.Kc(r.on(),i))",
        why="an Imposter of Trigger's Tower throws on its attack",
    ),
    Fix(
        name="belle-reflect-walk",
        # Belle's reflect (class Fv records each incoming Harmful effect in `iet`; her ability Wv walks `iet`,
        # reflecting a copy to its caster and granting Speed Meter). Harmful effects she receives during the walk are
        # appended to the `iet` being walked and reflected too (measured: 6 of 7 such battles get one fresh effect
        # appended, and the walk handles it). When each reflection brings another one back (e.g. the Speed Meter she
        # grants sets off an opponent who inflicts a Harmful effect on her), `iet` grows faster than it is walked and
        # the battle hangs inside one turn (measured: the walk at 400 with 614 recorded; the original engine never
        # returns from that update). The walk now covers what was recorded when it starts and at most 64 effects
        # appended during it; the rest stay recorded, as effects recorded after the walk always did.
        find="for(var n=0;n<t.iet.length;n++){var i=t.iet[n].Ru(!0,!0);",
        replace="for(var n=0,e=t.iet.length+64;n<t.iet.length&&n<e;n++){var i=t.iet[n].Ru(!0,!0);",
        why="reflected effects coming back during the walk hang the battle",
    ),
    Fix(
        name="rapunzel-heal-without-allies",
        # Rapunzel's passive (unit class aT, td) heals the ally with the lowest health: it sorts her allies and reads
        # the first without checking there is one. With no ally left it reads a property of undefined and the script
        # throws (measured, original engine: TypeError, the battle fails). The six other copies of this helper in the
        # script check the list first (0<n.length&&n[0]...); hers now does too, so with no ally she heals no one.
        find="n=this.vt.ud(this,!0).sort(function(t,n){return t.s2()-n.s2()});return t=(t=n[0].s2()<1?n[0]:t)",
        replace="n=this.vt.ud(this,!0).sort(function(t,n){return t.s2()-n.s2()});return t=(t=0<n.length&&n[0].s2()<1?n[0]:t)",
        why="her passive throws when she has no ally left",
    ),
    Fix(
        name="baymax-guard-loop",
        # Baymax's second ability puts an effect on an ally that hands Baymax a share of the damage the holder takes
        # (Hu: P6t finds a Baymax among the units the holder counts as allies, ud). On a Baymax himself, or with the
        # two Baymaxes of a mirror match counting each other as allies (a charm), the share handed on is damage to
        # another holder, which hands a share back, and so on until the call stack overflows (measured, original
        # engine: the battle fails; the stock AI never makes the choice that starts it, a player or another AI can).
        # A share handed on while the effect is already handing one on is no longer handed on again (any cycle ends
        # at its first holder; the share already taken off the holder's damage, Du, stays as it was).
        find="s.prototype.Hu=function(t,n){var i;t.r5&&(t=this.P6t())&&(i=1-this.A6t,i=new U(this.T6t).Rc(i),this.rn(t,i))}",
        replace="s.prototype.Hu=function(t,n){var i;t.r5&&!this._hu&&(t=this.P6t())&&(this._hu=!0,i=1-this.A6t,"
                "i=new U(this.T6t).Rc(i),this.rn(t,i),this._hu=!1)}",
        why="his damage share passes damage back and forth forever",
    ),
    Fix(
        name="doc-basic-on-imposter",
        # Doc's basic attack has a chance (from its second level on) to grant Tactics to a random 'The Miners'
        # teammate: it picks one of his living allies with that category, himself included, without checking there
        # is one. Doc himself always counts, so he never meets an empty list; Pain and Panic's Imposter copies the
        # target's basic attack but keeps their own categories, so an Imposter of Doc with no Miner beside it reads a
        # property of undefined and the script throws (measured, original engine: the battle fails; about 1 battle in
        # 10 of Ascension 2-Q against a team with Doc). With no Miner teammate the Tactics now goes to no one.
        find="(t=o.vt.ud(o.on(),!0,!1).filter(function(t){return t.O2(X.YX)}))[tt.Mx(t.length)].ui(o,n)",
        replace="0<(t=o.vt.ud(o.on(),!0,!1).filter(function(t){return t.O2(X.YX)})).length&&t[tt.Mx(t.length)].ui(o,n)",
        why="an Imposter of Doc throws on its basic attack",
    ),
    *(Fix(*f) for f in ABILITY_FIXES),
)


def apply_fixes(js: str) -> str:
    problems = [f"{f.name}: snippet found {js.count(f.find)} times (expected once)" for f in FIXES
                if js.count(f.find) != 1]
    if problems:
        raise RuntimeError("battleScript fixes do not match this gamedata's script:\n  " + "\n  ".join(problems))
    out, done = [], 0  # joined in one pass: a replace of the whole script per fix takes seconds on a phone
    for at, f in sorted(((js.index(f.find), f) for f in FIXES), key=lambda x: x[0]):
        if at < done:
            raise RuntimeError(f"battleScript fix {f.name} changes what the fix before it in the script changes")
        out += js[done:at], f.replace
        done = at + len(f.find)
    return "".join(out) + js[done:]


@cache
def fixed_script(raw: bytes) -> bytes:
    """The gamedata's battleScript with every fix applied, compressed at level 9."""
    return encode(apply_fixes(decode(raw)), 9)


def fixes_version() -> str:
    """Part of the served gamedata's version: clients re-download it when a fix is added, removed or changed."""
    digest = hashlib.sha256("\n".join(f"{f.name}\0{f.find}\0{f.replace}" for f in FIXES).encode()).hexdigest()
    return digest[:16]


def problems(raw: bytes) -> list[str]:
    try:
        fixed_script(raw)
    except RuntimeError as e:
        return [str(e)]
    return []


_F_BATTLE_SCRIPT = flatbuf.field_index("StaticGamedata", "battleScript")


def script_slot(buf: bytes | bytearray) -> tuple[int, int]:
    """(offset, length) of the battleScript vector in a gamedata .bin: its u32 length and its bytes."""
    pos = flatbuf.field(buf, flatbuf.root(buf), _F_BATTLE_SCRIPT)
    if pos is None:
        raise RuntimeError("gamedata has no battleScript")
    vec = flatbuf.deref(buf, pos)
    return vec, 4 + struct.unpack_from("<I", buf, vec)[0]


def write_script(buf: bytearray, script: bytes) -> None:
    """`script` as the gamedata's battleScript, in place: over the current one in its slot when it fits (the vector's
    length becomes the script's; the slot's remaining bytes stay, unreferenced), else appended as a new [ubyte]
    vector at the end (its length 4-aligned, as a flatbuffer vector's) with the field's offset pointing to it (a
    uoffset only points forward: the end is past the field)."""
    vec, size = script_slot(buf)
    if len(script) <= size - 4:
        buf[vec:vec + 4 + len(script)] = struct.pack("<I", len(script)) + script
        return
    pos = flatbuf.field(buf, flatbuf.root(buf), _F_BATTLE_SCRIPT)
    buf += b"\0" * (-len(buf) % 4)
    struct.pack_into("<I", buf, pos, len(buf) - pos)
    buf += struct.pack("<I", len(script)) + script


def serve_fixed_script(buf: bytearray) -> None:
    """The fixed script written into the gamedata (write_script)."""
    vec, size = script_slot(buf)
    write_script(buf, fixed_script(bytes(buf[vec + 4:vec + size])))


def without_fixed_script(served: bytes, original: bytes) -> bytes:
    """`served` with the original's script back where it was (what a gamedata delta describes:
    served_gamedata.delta_for): its slot's bytes, and when write_script appended the script, the field's offset and
    the file without the appended vector (what other serving steps added before it stays, its alignment too: the
    app's own write_script appends at the same place)."""
    vec, size = script_slot(original)
    out = bytearray(served)
    at, n = script_slot(served)
    if at != vec:
        if at < len(original) or at % 4 or at + n != len(served):
            raise RuntimeError("the served gamedata's battleScript is neither in the original's slot nor appended")
        pos = flatbuf.field(original, flatbuf.root(original), _F_BATTLE_SCRIPT)
        del out[at:]
        out[pos:pos + 4] = original[pos:pos + 4]
    out[vec:vec + size] = original[vec:vec + size]
    return bytes(out)


def fixes_text() -> str:
    """The fix list the public multiplayer app reads (GET /gamedata/{version}/battle-script-fixes.txt; the patcher's
    ScriptFixes.java has the format): one line per field, so no snippet may hold a line break."""
    lines = ["arcane-battle-script-fixes 1", f"field {_F_BATTLE_SCRIPT}"]
    for f in FIXES:
        lines += [f"fix {f.name}", f"find {f.find}", f"replace {f.replace}"]
    return "\n".join(lines) + "\n"
