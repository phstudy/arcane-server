"""Every store card draws a picture of the shape its slot has, and a sticker that fits its ribbon.

The client stretches whatever texture a card names into the prefab's fixed picture rect (AssetUtil
LoadTextureAssetIntoRawImage only sets RawImage.texture). Which field it draws (StoreItemWidget.SetData,
StoreView.BindStoreItemWidget):
- the special-offer list (size-5 tabs, a Medium widget bound as special offer): `box_back_asset`, square;
- the home popup (SpecialOfferPopupView, an offer with popup placement triggers): `main_image_special_offer_override`,
  else `main_image`, 2:1;
- every other tab (not bound as special offer): `main_image`, of the shape every item of that size the original sent
  has.
Rebuilt offers that named their 2:1 popup art as `box_back_asset` showed it squeezed into the square store list rect
(the same class as the event card fix, tests/test_event_card_images.py).

The sticker ribbon (`Timer/Sticker Root/Sticker`) does not shrink its text: a sticker longer, in any client language,
than the longest one the original sent runs past the card (rebuilt offers used their own name as sticker, 30
letters).
"""

from __future__ import annotations

import functools
import glob
import json
import os

import pytest
import UnityPy

from arcane_server.app import GAME
from arcane_server.config import PROJECT_ROOT, load_settings
from arcane_server.content_data import client_key
from arcane_server.handlers import special_offers as so
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.requires_client_data

SQUARE, WIDE, TALL = "square", "2:1", "1:2"
# the shape every item of the tab's item size the original sent has in the field the client draws there
TAB_SLOT = {
    pb.SPECIAL_OFFER_STORE_ITEM_SIZE: ("box_back_asset", SQUARE),
    pb.MEDIUM_STORE_ITEM_SIZE: ("main_image", SQUARE),
    pb.SQUARE_STORE_ITEM_SIZE: ("main_image", SQUARE),
    pb.VIP_STORE_ITEM_SIZE: ("main_image", SQUARE),
    pb.THIN_STORE_ITEM_SIZE: ("main_image", TALL),
    pb.SHIPMENT_STORE_ITEM_SIZE: ("main_image", TALL),
    pb.HYPER_DRIVE: ("main_image", WIDE),
}
# not checked: MAGIC_LEAP (its widget's picture slot not read), group tabs (their items are not listed), PASSPORT /
# WIDE (no tab served)
FIX = {
    "box_back_asset": "name the character's square store card art (a store_char_2x_* / store_2x_* bundle) as "
                      "box_back_asset; the 2:1 store_special_offer_* art belongs in main_image",
    "main_image": "use art of the slot's shape for this tab's item size (see TAB_SLOT), or sell the item in a tab "
                  "whose slot has the art's shape",
    "popup": "an offer that pops up shows main_image_special_offer_override / main_image in a 2:1 rect: use the "
             "character's 2:1 store_special_offer_* art, or drop its special_offer_vgp_placement_triggers when no such "
             "art exists",
}


@functools.cache
def _textures(bundle: str) -> dict[str, tuple[int, int]]:
    path = load_settings().assets_dir / bundle
    if not path.exists():
        return {}
    out = {}
    for o in UnityPy.load(str(path)).objects:
        if o.type.name == "Texture2D":
            t = o.read()
            out[t.m_Name.lower()] = (t.m_Width, t.m_Height)  # the client loads asset names case-insensitively
    return out


def _shape(ref: str) -> str | None:
    bundle, _, name = ref.partition("/")
    size = _textures(bundle).get(name.lower())
    if size is None:
        return None
    w, h = size
    return SQUARE if w == h else WIDE if w == 2 * h else TALL if h == 2 * w else f"{w}x{h}"


def _check(where: str, ref: str, want: str, fix: str) -> list[str]:
    got = _shape(ref) if ref else None
    if got == want:
        return []
    return [f"{where}: {ref or '(none)'} is {got or 'not in its bundle'}, the slot is {want}: {FIX[fix]}"]


def _popup_problems(where: str, it: pb.StoreItem) -> list[str]:
    if not it.special_offer_vgp_placement_triggers:
        return []
    return _check(where + " popup", it.main_image_special_offer_override or it.main_image, WIDE, "popup")


@functools.cache
def _loc() -> dict[str, dict[str, str]]:
    out = {}
    for path in glob.glob(str(load_settings().content_dir / "localization" / "Loc_*.txt")):
        t = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("|")
                if sep:
                    t[k] = v
        out[os.path.basename(path)[4:-4]] = t
    return out


# the stickers the original's special offers used (the store's own are read from content/store/store.json)
OFFER_STICKERS = frozenset({
    "EVENT_STICKER_CR", "EVENT_STICKER_EMPEROR", "EVENT_STICKER_KV", "EVENT_STICKER_NO_CAPES",
    "EVENT_STICKER_OH_BOTHER", "EVENT_STICKER_PECULIAR_PARTY", "EVENT_STICKER_PETER_PAN",
    "EVENT_STICKER_RESCUE_RANGERS", "EVENT_STICKER_SNOWWHITE", "MOANA_EVENT_STICKER", "PVP_STEAMBOAT_NAME",
    "S6_EVENT_STICKER", "SPECIAL_OFFER_LIMITED_TIME", "SPECIAL_OFFER_SPRING_ROAR", "STICKER_OCEANIC_BUNDLE",
    "STORE_BH6_EVENT_STICKER", "STORE_ITEM_300_PCT_VALUE", "STORE_ITEM_CW_ALADDIN_PACK_STICKER",
    "STORE_ITEM_CW_GENIE_BUNDLE_STICKER", "STORE_ITEM_CW_JASMINE_BUNDLE_STICKER",
    "STORE_ITEM_CW_MULTI_BUNDLE_STICKER", "STORE_ITEM_DOWNTOWN_VILLAINS_STICKER", "STORE_ITEM_LC_TRIALS_PETE_NAME",
    "STORE_ITEM_LC_TRIALS_QUORRA_NAME", "STORE_ITEM_LC_TRIALS_SHANYU_NAME", "STORE_ITEM_LC_TRIALS_SIMBA_NAME",
    "STORE_ITEM_LC_ULTIMATE_STARTER_A_STICKER", "STORE_ITEM_LC_WILDS_PACK_NAME", "STORE_ITEM_OW_DADMOVES_STICKER",
    "STORE_ITEM_OW_KING_A_STICKER", "STORE_ITEM_OW_MANTICORE_A_STICKER", "STORE_ITEM_SORCERER_STONE_STICKER",
    "STORE_ITEM_SO_STICKER", "STORE_ITEM_SPELL_PACKS_STICKER", "STORE_ITEM_VT_SPECIAL_TRIPLE_STICKER",
    "STORE_STICKER_500_PCT_VALUE", "STORE_STICKER_BONUS_200", "STORE_STICKER_BUNDLE_REFRESH",
    "STORE_STICKER_CHARACTER_REFRESH", "STORE_STITCH_EVENT_STICKER", "STORE_TRITON_EVENT_STICKER",
    "STORE_TS3_EVENT_STICKER", "UNIT_CATEGORY_BEAUTY_AND_THE_BEAST", "UNIT_CATEGORY_COCO",
    "UNIT_CATEGORY_DOWNTOWN_VILLAIN", "UNIT_CATEGORY_DUCKS", "UNIT_CATEGORY_MICKEY_AND_FRIENDS",
    "UNIT_CATEGORY_OCEANIC", "UNIT_CATEGORY_TECH", "UNIT_CATEGORY_WRECK_IT_RALPH",
    client_key("club_war_princess_category"),
})


@functools.cache
def _original_stickers() -> frozenset[str]:
    """Every sticker the original sent: its special offers' and its store's."""
    keys = set(OFFER_STICKERS)

    def walk(x):
        if isinstance(x, dict):
            if x.get("sticker_key"):
                keys.add(x["sticker_key"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(json.loads((PROJECT_ROOT / "content" / "store" / "store.json").read_text(encoding="utf-8")))
    return frozenset(keys)


@functools.cache
def _longest_sticker() -> dict[str, int]:
    return {lang: max(len(t.get(k, k)) for k in _original_stickers()) for lang, t in _loc().items()}


def _sticker_problems(where: str, it: pb.StoreItem) -> list[str]:
    k = it.sticker_key
    if not k or k in _original_stickers():
        return []
    long = [f"{lang} {len(t.get(k, k))} > {_longest_sticker()[lang]}" for lang, t in _loc().items()
            if len(t.get(k, k)) > _longest_sticker()[lang]]
    if not long:
        return []
    return [f"{where}: sticker {k} runs past the card's ribbon ({', '.join(long)} letters, the longest the original "
            f"sent): use a sticker the original used (e.g. SPECIAL_OFFER_LIMITED_TIME), not the item's name"]


def test_every_special_offer_draws_art_of_its_slots_shape():
    """All offers of the rotation, not only the ones on sale today."""
    problems = []
    for o in so.offers():
        where = f"content/store/special_offers.json {o.key}"
        problems += _check(where + " store list", o.item.box_back_asset, SQUARE, "box_back_asset")
        problems += _popup_problems(where, o.item)
        problems += _sticker_problems(where, o.item)
    assert not problems, "\n".join(problems)


async def test_every_served_store_card_draws_art_of_its_slots_shape(client):
    client.http.server.app[GAME].player(client.public_id).level = 70  # every level-gated tab
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    problems = []
    for t in store.tabs:
        slot = TAB_SLOT.get(t.item_size)
        for it in t.items:
            where = f"tab {t.id} ({pb.StoreItemSize.Name(t.item_size)}) {it.name_key} ({it.id})"
            if slot:
                field, want = slot
                problems += _check(where, getattr(it, field), want, field)
            problems += _sticker_problems(where, it)
    assert not problems, "\n".join(problems)
