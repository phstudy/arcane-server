"""Build content/summoner_showdown/store_packs.json: the Summoner Showdown store's character packs (showdown_store.py).

The client's localization names one pack per character ("<NAME> SHOWDOWN PACK", subtitle "PURCHASE THIS PACK TO
RECEIVE <NAME> TOKENS!"): each pack is matched to the obtainable unit of that display name (NAME_ALIASES where the
two names differ), and given the unit's store card art store_char_2x_<name> (the key's name part; ART where the
bundle is named otherwise, the Showdown pouch where the client has none). The store item id is a stable hash of the
key. Run again after a client update; tests/test_showdown_store.py checks the file is what this builds.

Usage: uv run python tools/showdown_store_packs.py [--check]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from arcane_server.config import load_settings  # noqa: E402
from arcane_server.gamedata import Gamedata  # noqa: E402

OUT = ROOT / "content" / "summoner_showdown" / "store_packs.json"
SUFFIX = " SHOWDOWN PACK"
ID_BASE = 9_300_000_000_000_000  # unused store item id range
# pack name (normalized) -> unit name (normalized), where they differ
NAME_ALIASES = {"CRUELLADEVIL": "CRUELLA", "JANGLES": "JANGLESCLOWN", "WENDYDARLING": "WENDY", "POOH": "WINNIEPOOH",
                "BRUNO": "BRUNOMADRIGAL"}
# key name part -> store_char_2x_* bundle name part, where they differ
ART = {"captain_hook": "hook", "emperor_zurg": "zurg", "esmeralda": "esmerelda", "beast": "the_beast",
       "cheshirecat": "character_cheshire_cat", "cjs": "cursed_jacksparrow", "claude_frollo": "frollo",
       "goliath": "gargoyles_goliath", "huntsman": "eq_huntsman", "lightyear": "eq_captain_lightyear",
       "linguini": "remi_linguini", "madhatter": "character_mad_hatter", "pain_and_panic": "pain_panic",
       "ralph": "eq_ralph", "xanatos": "gargoyles_xanatos", "big_baby": "bigbaby", "jack_jack": "jackjack",
       "king_candy": "kingcandy", "calhoun": "sgt_calhoun", "cobra": "cobra_bubbles", "davy": "davy_jones",
       "minnie_mouse": "minnie", "peter_pan": "peterpan", "sheriff": "sheriff_of_nottingham", "wendy_darling": "wendy",
       "oogie_boogie": "oogie", "queen_of_hearts": "queen", "sa_mickey": "samickey", "scrooge_mcduck": "scrooge",
       "darkwing_duck": "darkwing", "honey_lemon": "honey", "mikewazowski": "mike_wazowski", "maxgoof": "max_goof",
       "marchhare": "march_hare", "whiterabbit": "white_rabbit", "willturner": "will_turner"}
# a second pack key for a character that has one: not sold (the misspelled duplicate of STORE_ITEM_LTA_CALHOUN_NAME)
DUPLICATES = {"STORE_ITEM_LTA_SERGANTHCALHOUN_NAME"}
POUCH = "store_pouch_2x_showdown/pouch_2x_showdown"  # the client's Showdown pack art, for a character without a card


def _norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper().replace("THE ", ""))


def _name_part(key: str) -> str:
    m = (re.match(r"STORE_ITEM_SHOWDOWN_(.+)_PACK_NAME$", key) or re.match(r"STORE_ITEM_LTA_(.+)_NAME$", key)
         or re.match(r"STORE_ITEM_(.+?)_(?:SHOWDOWN|LTA)_NAME$", key))
    if m is None:
        raise ValueError(f"{key}: not a Summoner Showdown pack key")
    return m.group(1).lower()


def build() -> dict:
    s = load_settings()
    loc = dict(line.split("|", 1) for line in (s.localization_dir / "Loc_English.txt").read_text(
        encoding="utf-8").splitlines() if "|" in line)
    gd = Gamedata(s.gamedata_json)
    bundles = {b["bundleName"] for b in json.loads((s.content_dir / "asset_bundle_metadata.json").read_text(encoding="utf-8"))[
        "bundleInfo"]}
    units: dict[str, list[int]] = {}
    for uid, u in gd.by_id("unit").items():
        if u.get("obtainable") and (name := loc.get(u.get("nameKey", ""))):
            units.setdefault(_norm(name), []).append(int(uid))
    packs, problems = [], []
    for key in sorted(k for k, v in loc.items() if k.startswith("STORE_ITEM_") and k.endswith("_NAME")
                      and v.endswith(SUFFIX) and k not in DUPLICATES):
        name = _norm(loc[key][:-len(SUFFIX)])
        match = units.get(NAME_ALIASES.get(name, name), [])
        if len(match) != 1:
            problems.append(f"{key}: {len(match)} units named {loc[key][:-len(SUFFIX)]!r}")
            continue
        part = ART.get(_name_part(key), _name_part(key))
        art = f"store_char_2x_{part}/char_2x_{part}" if f"store_char_2x_{part}" in bundles else POUCH
        subtitle = next((k for k in (key[:-5] + "_SUBTITLE", key[:-5] + "_DESC") if k in loc), "")
        packs.append({"key": key, "subtitle": subtitle, "unit": match[0], "art": art,
                      "id": ID_BASE + int(hashlib.sha256(key.encode()).hexdigest(), 16) % 10**15})
    seen: dict[int, str] = {}
    for p in packs:
        if (other := seen.setdefault(p["unit"], p["key"])) != p["key"]:
            problems.append(f"{p['key']}: unit {p['unit']} already has {other} (add one of them to DUPLICATES)")
    if problems:
        raise SystemExit("\n".join(problems))
    return {"packs": packs}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="fail if the file is not what this builds")
    args = ap.parse_args()
    text = json.dumps(build(), indent=1) + "\n"
    if args.check:
        if OUT.read_text(encoding="utf-8") != text:
            raise SystemExit(f"{OUT} is stale: run tools/showdown_store_packs.py")
        return
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}: {text.count('\"key\"')} packs")


if __name__ == "__main__":
    main()
