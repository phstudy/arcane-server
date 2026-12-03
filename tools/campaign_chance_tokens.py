"""Build content/campaigns/chance_tokens.json: the chance character token of every normal grand / hero / villain
campaign node, as a community wiki lists it per node.

    ARCANE_DATA_DIR=... uv run python tools/campaign_chance_tokens.py WIKI_DIR [--check]

WIKI_DIR holds the wiki's campaign pages as wikitext ("Grand Campaign.wiki", "Heroes Campaign.wiki",
"Villains Campaign.wiki"); they stay outside the repo, only the resolved item ids are written. A node is a
`=== 4-B ===` heading (elite nodes, `=== 4-B ELITE ===`, are skipped); its chance token is the line
`* 1 [[Name]] Token (Chance)`. The node matches the gamedata battle whose nameKey is CAMPAIGNNODE_04_B_NAME, the
name the character whose English unit name (client localization) is Name, the token that character's
promotionMaterial. Names that match no character are written under "unresolved" and change nothing.
Prints, per campaign, how the table differs from the loot served without it (handlers.campaign.node_loot).
--check: exit 1 if the file is not what the wiki pages give.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from arcane_server import loc_text  # noqa: E402
from arcane_server.config import load_settings  # noqa: E402
from arcane_server.content import Content  # noqa: E402
from arcane_server.gamedata import Gamedata  # noqa: E402

OUT = ROOT / "content" / "campaigns" / "chance_tokens.json"
PAGES = {"grand": "Grand Campaign.wiki", "heroes": "Heroes Campaign.wiki", "villains": "Villains Campaign.wiki"}
CAMPAIGN_KEYS = {"grand": "GRANDCAMPAIGN_NAME", "heroes": "HEROCAMPAIGN_NAME", "villains": "VILLAINCAMPAIGN_NAME"}
_HEADING = re.compile(r"^===\s*(?:''')?\s*(\d+)-([A-Z]+)(\s+ELITE)?\s*(?:''')?\s*===\s*$")
_TOKEN = re.compile(r"^\*\s*1\s*\[\[([^\]|]+)(?:\|([^\]]+))?\]\]\s*Token\s*\(Chance\)\s*$")
_NODE_KEY = re.compile(r"^CAMPAIGNNODE_(\d+)_([A-Z]+)_NAME$")


def wiki_tokens(text: str) -> dict[tuple[int, str], tuple[str, ...] | None]:
    """(stage, node letter) -> the chance token's character names (shown name first, then the linked page's; None:
    the node lists none), normal nodes only."""
    out: dict[tuple[int, str], tuple[str, ...] | None] = {}
    node = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("=="):
            m = _HEADING.match(line)
            node = (int(m.group(1)), m.group(2)) if m and not m.group(3) else None
            if node is not None:
                out.setdefault(node, None)
            continue
        if node is not None and (m := _TOKEN.match(line)):
            page = re.sub(r"\s*\(character\)$", "", m.group(1)).strip()
            out[node] = (m.group(2).strip(), page) if m.group(2) else (page,)
    return out


def norm(name: str) -> str:
    name = unicodedata.normalize("NFKD", name).replace("’", "'").upper()
    return re.sub(r"[^A-Z0-9]", "", name)


def character_tokens(gd: Gamedata, english: dict[str, str]) -> dict[str, int]:
    """Normalized English character name -> its token item id: the character's unit name and its token's name
    without " TOKENS" (playable characters only)."""
    out: dict[str, int] = {}
    items = gd.by_id("inventoryItem")
    for u in gd.table("unit"):
        if not (token := int(u.get("promotionMaterial") or 0)):
            continue
        for key in (u.get("nameKey", ""), (items.get(token) or {}).get("nameKey", "")):
            if name := english.get(key):
                out.setdefault(norm(name.removesuffix(" TOKENS")), token)
    return out


def build(gd: Gamedata, english: dict[str, str], wiki_dir: Path) -> dict:
    tokens = character_tokens(gd, english)
    by_key = {c.get("nameKey"): c for c in gd.table("campaign") if c.get("campaignType") == "NORMAL"}
    nodes, unresolved, missing = [], [], []
    for short, page in PAGES.items():
        wiki = wiki_tokens((wiki_dir / page).read_text(encoding="utf-8"))
        camp = by_key[CAMPAIGN_KEYS[short]]
        for mi, m in enumerate(camp.get("maps") or []):
            for ni, n in enumerate(m.get("nodes") or []):
                for bi, b in enumerate(n.get("battles") or []):
                    k = _NODE_KEY.match(b.get("nameKey", ""))
                    where = {"campaign": int(camp["id"]), "map": mi, "node": ni, "battle": bi,
                             "name_key": b.get("nameKey", "")}
                    wnode = (int(k.group(1)), k.group(2)) if k else None
                    if wnode not in wiki:
                        missing.append(where)
                        continue
                    if (names := wiki[wnode]) is None:
                        continue
                    found = {t for n in names if (t := tokens.get(norm(n))) is not None}
                    if len(found) != 1:
                        unresolved.append({**where, "character": names[0]})
                        continue
                    nodes.append({**where, "token": found.pop(), "character": names[0]})
    return {"nodes": nodes, "unresolved": unresolved,
            "_missing": missing}  # not written: reported only


def report(gd: Gamedata, data: dict, english: dict[str, str]) -> None:
    from arcane_server.handlers import campaign

    items = gd.by_id("inventoryItem")
    names = {i: english.get(it.get("nameKey", ""), str(i)).removesuffix(" TOKENS") for i, it in items.items()}
    camps = {c["id"]: c.get("nameKey") for c in gd.table("campaign")}
    table = {(e["campaign"], e["map"], e["node"], e["battle"]): e for e in data["nodes"]}
    rows = []
    for c in gd.table("campaign"):
        if c.get("nameKey") not in CAMPAIGN_KEYS.values():
            continue
        for mi, m in enumerate(c.get("maps") or []):
            for ni, n in enumerate(m.get("nodes") or []):
                for bi, b in enumerate(n.get("battles") or []):
                    ident = (c["id"], mi, ni, bi)
                    served = [r.item_id for r in campaign.node_loot(gd, ident) if not r.guaranteed
                              and items.get(r.item_id, {}).get("type") == "UNIT_PROMOTION_MATERIAL"]
                    e = table.get(ident)
                    rows.append((camps[c["id"]], b.get("nameKey"), [names[i] for i in served],
                                 names[e["token"]] if e else None))
    for r in rows:
        print(*r, sep="\t")
    for u in data["unresolved"]:
        print("UNRESOLVED", camps[u["campaign"]], u["name_key"], u["character"], sep="\t")
    for u in data["_missing"]:
        print("NOT ON WIKI", camps[u["campaign"]], u["name_key"], sep="\t")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("wiki_dir", type=Path)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--report", action="store_true", help="print every node: served token(s) vs the table's")
    args = ap.parse_args()
    s = load_settings()
    gd = Gamedata(s.gamedata_json)
    english = loc_text._table(Content.load(s).localization_path("English"))
    data = build(gd, english, args.wiki_dir)
    if args.report:
        report(gd, data, english)
    out = {k: v for k, v in data.items() if not k.startswith("_")}
    text = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
    if args.check:
        same = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("up to date" if same else f"{OUT.relative_to(ROOT)} differs from the wiki pages")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(out['nodes'])} nodes, {len(out['unresolved'])} unresolved, "
          f"{len(data['_missing'])} not on the wiki")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
