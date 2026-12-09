"""Daily Reward login calendars: the limited-time calendars next to the monthly DAILY LOGIN one (gamedata dailyReward).

What the v29 client does with them:
- The daily login popup gets one tab per entry of `Player.daily_rewards`, when
  the lockable feature DAILY_REWARD is unlocked: an entry that is `completed` gets none; an entry that is
  `is_preview` (not owned yet) gets one only while `store_item_available_time` is in the future. An OCCASIONAL
  calendar is drawn as a path, the PURCHASABLE ones as a grid. Names,
  pictures and rewards come from the client's own gamedata row.
- A preview's grid shows a BUY button instead of CLAIM: the IAP price when the entry names an IAP product, else
  `store_item_cost_count` of `store_item_cost_item_id`, else FREE (STORE_BUY_FREE_ITEM_BUTTON). Tapping it opens the
  store at the store item `store_item_def`, so that item must be in the served store.
- buy_store_item's response with `daily_reward_id` set makes the client flip that entry's `is_preview` off; from then on
  the tab shows CLAIM, which sends claim_daily_reward (handlers/home.py: one reward a day, 24 h apart, in order; a
  missed day only delays the rest, LOGIN_CALENDAR_INFO_BODY_1/2).
- SpecialOfferDynamicMessage.available_daily_reward_ids drives the NEW badge of previews.

The calendars of the 2023-24 game (official #official-updates messages; the calendar each one names from the
client's data: its name / subtitle text and rewards) are offered every year on the game calendar, from their day
(Pacific, the official schedule's zone) for SALE_DAYS days (or until its mail's "Claim before" date). The paid
"DAILY CALENDAR" ones without a date (gold, energy, Ultimate Chest, gems) are always on sale, EVERGREEN_LIMIT times a
game month each, one run after the other (a new one once the last is complete). Known facts and estimates per calendar: CALENDARS below. Free calendars are free; a calendar the original sold for real money costs
its USD price x GEMS_PER_USD gems, like every real-money item here. Owning one never expires: it is claimed to its
end even after the sale is over (LOGIN_CALENDAR_INFO_BODY_1 "YOU CANNOT MISS A REWARD"). A calendar that comes back
the next year can be taken again once the last one is complete.

The player's entries live in the Player protobuf (daily_rewards: game time, wire_time converts them).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from arcane_server import clock
from arcane_server.clock import zone
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import RpcError, Session
from arcane_server.content_data import client_key

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.gamedata import Gamedata

TZ = "America/Los_Angeles"
DAY = 86400
# How long a calendar can be taken: the free Haunted Calendar of 2022 ran 10/09 - 10/15 (7 days,
# the only known window).
SALE_DAYS = 7
GEMS = 31
GEMS_PER_USD = 100  # inbox_store.GEMS_PER_USD
FEATURE = "DAILY_REWARD"  # the client's gate for the calendar tabs (LockableFeature 36)
PACK_TYPE = 5  # client StorePackType.DailyReward
TAB_ID = 4972750404268093
TAB_SORT_ORDER = 62  # after the special-offer row (special offers 10, Mystic Leap 61)
TAB_ICON = "icons_store/store_tab_calendar"  # the client's calendar store tab icon
STICKER = "LOGIN_CALENDAR_NAME"  # "DAILY CALENDAR", as the 2021 store's calendar cards
NO_LIMIT_TS = 18446744011573954816
# reset_time of a finished calendar. The game opens the daily login popup on every HOME while any taken entry's
# reset_time has passed, completed or not, so a finished one must never pass. Year 3000: within what the game can
# convert to a date (it fails past 9999, so not wire_time.SENTINEL) and still far off after the game-speed conversion
# (which only brings it closer to now).
FINISHED_RESET_TIME = int(datetime(3000, 1, 1, tzinfo=zone("UTC")).timestamp())
LIMIT_GRANULARITY = 3  # per sale, shown like LIFETIME ("1 / 1 AVAILABLE"), as special_offers.OFFER_GRANULARITY
# The always-on calendars' store cards in 2021: "3 / 3 AVAILABLE".
EVERGREEN_LIMIT = 3
STATE_KEY = "login_calendar_buys"  # shop state: "<calendar>:<sale begin>" -> times bought in that sale


@dataclass(frozen=True)
class Calendar:
    key: str
    reward_id: int  # gamedata dailyReward id
    month: int  # first sale day (game calendar, Pacific), every year
    day: int
    name_key: str  # the row's tier name / subtitle (client fields 3 / 4; the flatc JSON shifts them by one)
    subtitle_key: str
    image: str  # store card art "<bundle>/<texture>" (the store look is not known: ours)
    # the client's mail announcing it (subject, body), sent when its sale starts (feature_mail); None: the client has
    # no text for it. Every calendar states it (no default), so a new one cannot forget its mail.
    mail: tuple[str, str] | None
    usd: float = 0.0  # real-money price (0: free)
    days: int = SALE_DAYS  # how long it can be taken (its mail's "Claim before <date>" where it names one)
    evergreen: bool = False  # always on sale (month / day unused): EVERGREEN_LIMIT runs a game month

    @property
    def limit(self) -> int:
        return EVERGREEN_LIMIT if self.evergreen else 1

    @property
    def store_item_id(self) -> int:
        return int(hashlib.sha1(f"login_calendar:{self.key}".encode()).hexdigest()[:13], 16)

    @property
    def price(self) -> int:
        return round(self.usd) * GEMS_PER_USD


CALENDARS = (
    # 2023-01-24: a free T7-T8 gear calendar from Jan 25 on: the T7/T8 one.
    Calendar("free_gear_t7_t8", 8709343198477587, 1, 25, "LOGIN_FREE_GEAR_NAME", "LOGIN_FREE_GEAR_SUBTITLE",
             "store_2x_gear_generic_calendar/2x_gear_generic_calendar", None),
    # 2024-03-07: an outfit calendar from 3/8 for the 4th anniversary; 2024-03-13: a 24-day calendar whose last day
    # unlocks an outfit; free (its subtitle LOGIN_D24_ANNIVERSARY_Y4_SUBTITLE).
    Calendar("anniversary_y4_aladdin", 60821654219632, 3, 8, "LOGIN_D7_ANNIVERSARY_Y1_NAME",
             "LOGIN_D24_ANNIVERSARY_Y4_SUBTITLE", client_key("anniversary_calendar_art"),
             (client_key("anniversary_calendar_mail_subject"), client_key("anniversary_calendar_mail_body")),
             days=23),  # its mail: "Claim before March 31"
    # The 2021-23 free outfit calendars.
    # 2021-03-18 "1-Year Anniversary ... all week long from 3/21 - 3/27"; its text: "TO CELEBRATE THE 1-YEAR
    # ANNIVERSARY ..., CLAIM A FREE EXCLUSIVE ... HADES OUTFIT". Its own first day is not stated:
    # the week's first. No mail: the client has none for it.
    Calendar("anniversary_y1_hades", 4445128484063649, 3, 21, "LOGIN_D7_ANNIVERSARY_Y1_NAME",
             "LOGIN_D7_ANNIVERSARY_Y1_SUBTITLE", client_key("anniversary_y1_calendar_art"),
             None),
    # 2022-03-24 "Content Update 3/23 ... a 14-day Anniversary Celebration calendar ... FREE ... MERIDA
    # OUTFIT" (live the next day, the anniversary flash gifts' first); its mail: "Claim before March 31".
    Calendar("anniversary_y2_merida", 129213603130343, 3, 24, "LOGIN_D14_MERIDA_OUTFIT_NAME",
             "LOGIN_D14_MERIDA_OUTFIT_SUBTITLE",
             client_key("anniversary_y2_calendar_art"),
             (client_key("anniversary_y2_calendar_mail_subject"), client_key("anniversary_y2_calendar_mail_body"))),
    # 2023-03-21 "a special Anniversary Outfit calendar ... all coming this weekend" / 2023-03-07 schedule
    # "03/25 | ... Anniversary - ... Outfit calendar"; its mail: "Claim before March 31".
    Calendar("anniversary_y3_syndrome", 5638842437723047, 3, 25, "LOGIN_D7_ANNIVERSARY_Y1_NAME",
             "LOGIN_D7_ANNIVERSARY_Y3_SUBTITLE",
             client_key("anniversary_y3_calendar_art"),
             (client_key("anniversary_y3_calendar_mail_subject"),
              client_key("anniversary_y3_calendar_mail_body")), days=6),
    # 2021-06-17 "Content Update 6/17 ... FREE Calhoun Wedding Outfit Calendar". No mail: the client has none for it.
    Calendar("calhoun_wedding", 7702423293956477, 6, 17, "LOGIN_D7_CALHOUN_NAME", "LOGIN_D7_CALHOUN_SUBTITLE",
             "store_char_2x_outfit_calhoun/char_2x_outfit_calhoun", None),
    # 2022-06-16 "06/21: 21-Day Cobra Bubbles Outfit"; its mail: "Claim before June 27".
    Calendar("stitch_anniversary_cobra", 937566132555200, 6, 21, "LOGIN_D21_STITCHANNIVERSARY_NAME",
             "LOGIN_D21_STITCHANNIVERSARY_SUBTITLE", "store_char_2x_cobra_bubbles_hawaiian/char_2x_cobra_bubbles_hawaiian",
             ("INBOX_EVENT_202206_STITCHANNIVERSARY_CALENDAR_SUBJECT", "INBOX_EVENT_202206_STITCHANNIVERSARY_CALENDAR_BODY"),
             days=6),
    # 2023-06-20 "6/26 | Stitch Day Celebrations- Free Calendar". No mail: the client's only one
    # (INBOX_EVENT_202106_STITCHDAY_*) also sends players to a Stitch Day Bundle the store does not sell.
    Calendar("stitch_day", 5245510764631995, 6, 26, "LOGIN_D7_STITCH_DAY_NAME", "LOGIN_D7_STITCH_DAY_SUBTITLE",
             "store_char_2x_stitch_calendar/char_2x_stitch_calendar", None),
    # 2022-07-08 "7/10 - 21 Day Calendar for Shark Maui outfit!"; its mail: "Claim before July 17".
    Calendar("shark_maui", 4715322584102071, 7, 10, "LOGIN_D21_SHARKMAUI_NAME", "LOGIN_D21_SHARKMAUI_SUBTITLE",
             "store_char_2x_shark_maui/char_2x_shark_maui",
             ("INBOX_EVENT_202207_SHARK_MAUI_CALENDAR_SUBJECT", "INBOX_EVENT_202207_SHARK_MAUI_CALENDAR_BODY")),
    # 2021-07-15 "Content Update 7/14/2021 ... FREE Bermuda Merlin Calendar!" (its art in the 2021-07-08 announcement:
    # char_2x_outfit_merlin_calendar). No mail: the client has none for it.
    Calendar("bermuda_merlin", 4068741079803382, 7, 15, "LOGIN_D7_MERLIN_NAME", "LOGIN_D7_MERLIN_SUBTITLE",
             "store_char_2x_outfit_merlin_calendar/char_2x_outfit_merlin_calendar", None),
    # 2023-09-19 "9/19 | Pixar Fest - 7-Day login calendar ft. exclusive Spell Tokens"; its text: "PURCHASE TO
    # GUARANTEE". Price not in the sources: $9.99, the one calendar price stated (2021 "Miguel Login Calendar - $10").
    Calendar("pixar_fest", 6308863402409583, 9, 19, "LOGIN_D7_PIXAR_FEST_NAME", "LOGIN_D7_PIXAR_FEST_SUBTITLE",
             "store_spell_2x_bucket_of_soldiers/spell_2x_bucket_of_soldiers",
             ("INBOX_EVENT_202309_PIXARFEST_CALENDAR_SUBJECT", "INBOX_EVENT_202309_PIXARFEST_CALENDAR_BODY"), 9.99),
    # 2023-09 (the week before 10/3): a free calendar that week for the Friendly Brawl launch; no date given, so
    # from the Tuesday of that week, 9/26.
    Calendar("friendly_brawls", 115136912567901, 9, 26, "LOGIN_D7_FRIENDLY_BRAWL_NAME",
             "LOGIN_D7_FRIENDLY_BRAWL_SUBTITLE", "store_coins_2x_m_calendar/coins_2x_m_calendar", None),
    # 2023-10-03: a free 7-day Haunted calendar from 10/8. The client has three Haunted calendars (2021, 2022,
    # 2023): the last row.
    Calendar("haunted", 8519557213811099, 10, 8, "LOGIN_D7_HAUNTED_NAME", "LOGIN_D7_HAUNTED_SUBTITLE",
             "store_cal_haunted_2x/cal_haunted_2x",
             ("INBOX_EVENT_202210_HAUNTED_CALENDAR_SUBJECT", "INBOX_EVENT_202310_HAUNTED_CALENDAR_BODY")),
    # 2021-12-02 "12/01 - FREE 25-Day Winter Calendar: Unlock the Vacation Genie Outfit!". No mail: the client has
    # none for it.
    Calendar("winter_vacation_genie", 1338295903486363, 12, 1, "LOGIN_D25_CHRISTMAS_A_NAME",
             "LOGIN_D7_WINTER_FREE_A_SUBTITLE", "store_char_2x_vacation_genie/char_2x_vacation_genie", None),
    # The Realm of Infinite Desires raid went live 2023-12-19 ("12/19 | The new raid"); this calendar's own text:
    # "TO CELEBRATE THE LAUNCH OF THE REALM OF INFINITE DESIRES RAID - ENJOY A FREE LOGIN CALENDAR ON US!".
    Calendar("jafar_raid", 602179480523585, 12, 19, "LOGIN_FREE_JAFAR_RAID_NAME", "LOGIN_FREE_JAFAR_RAID_SUBTITLE",
             "store_2x_jafar_raid_pack/2x_jafar_raid_pack",
             ("INBOX_EVENT_202312_JAFAR_RAID_CALENDAR_SUBJECT", "INBOX_EVENT_202312_JAFAR_RAID_CALENDAR_BODY"),
             days=13),  # its mail: "Claim before January 01"
    # The client's four free 25-day calendars ("CLAIM TO GUARANTEE 25 DAYS OF REWARDS FOR FREE!", level 7): when the
    # original gave them is not known: once a year, free. Ours: the first of a month with no
    # other dated calendar, one each (February gems, April energy, May runes, August Ultimate Chest). Their texts:
    # the row's name and its LOGIN_D30_*_FREE_DESC (in the client's gamedata, lost by the flatc JSON). No mail: the
    # client has none for them. Store art: the client's calendar cards of the same kind.
    Calendar("free_gems_25", 4136527850704760, 2, 1, "LOGIN_D7_GEMS_A_NAME", "LOGIN_D30_GEMS_FREE_DESC",
             "store_cal_gems_2x_m/cal_gems_2x_m", None),
    Calendar("free_energy_25", 5857179566153286, 4, 1, "LOGIN_D7_ENERGY_A_NAME", "LOGIN_D30_ENERGY_FREE_DESC",
             "store_cal_energy_2x/cal_energy_2x", None),
    Calendar("free_runes_25", 5284963964398904, 5, 1, "LOGIN_D7_ABILITY_MAT_A_NAME", "LOGIN_D30_ABILITY_FREE_DESC",
             "store_cal_runes_2x/cal_runes_2x", None),
    Calendar("free_ultimate_25", 967322964362753, 8, 1, "LOGIN_ULTIMATE_1X_NAME", "LOGIN_D30_CURRENCY_FREE_DESC",
             "store_cal_ultimate_10x/cal_ultimate_10x", None),
    # The undated paid calendars, always on sale, one run after another: the four the store sold in 2021 (card, price
    # and days 1-7 of each match these rows; 2021 official "Purchasable Calendars"). Store art: the client's calendar card of the same name.
    Calendar("gold", 8687178656169164, 1, 1, "LOGIN_D7_GOLD_A_NAME", "LOGIN_D7_GOLD_A_SUBTITLE",
             "store_cal_coins_2x_l/cal_coins_2x_l", None, 3.99, evergreen=True),
    Calendar("energy", 6651547722067279, 1, 1, "LOGIN_D7_ENERGY_A_NAME", "LOGIN_D7_ENERGY_A_SUBTITLE",
             "store_cal_energy_2x/cal_energy_2x", None, 2.99, evergreen=True),
    Calendar("ultimate_chest", 1166933943504857, 1, 1, "LOGIN_ULTIMATE_1X_NAME", "LOGIN_ULTIMATE_1X_SUBTITLE",
             "store_cal_ultimate_1x/cal_ultimate_1x", None, 4.99, evergreen=True),
    Calendar("gems", 1717055146763048, 1, 1, "LOGIN_D7_GEMS_A_NAME", "LOGIN_D7_GEMS_A_SUBTITLE",
             "store_cal_gems_2x_m/cal_gems_2x_m", None, 3.99, evergreen=True),
    # The client's other undated 7-day paid calendars: their prices are not known; estimated
    # from their own "<n>% VALUE" the way the gold and energy ones' prices come out (worth in gems / 118 gems a dollar
    # / value): Ascension energy 1,920 gems at 200% -> $7.99, Inferno energy 2,215 at 150% -> $12.99 (energy at the
    # first gem refill's rate, gamedata energyConstants), runes ~1,450 at 200% (the 2,000-gem rune gacha's 250 / 50 /
    # 25 runes) -> $5.99. The Inferno one has no calendar card art: the Inferno energy launch card.
    Calendar("ascension_energy", 1914504949686365, 1, 1, "LOGIN_D7_ASCENSION_ENERGY_A_NAME",
             "LOGIN_D7_ASCENSION_ENERGY_A_SUBTITLE", "store_cal_ascension_energy_2x/cal_ascension_energy_2x", None,
             7.99, evergreen=True),
    Calendar("inferno_energy", 2722510233562679, 1, 1, "LOGIN_D7_INFERNO_ENERGY_NAME", "LOGIN_D7_INFERNO_ENERGY_SUBTITLE",
             "store_2x_inferno_energy_launch/2x_inferno_energy_launch", None, 12.99, evergreen=True),
    Calendar("ability_runes", 3956576983620751, 1, 1, "LOGIN_D7_ABILITY_MAT_A_NAME", "LOGIN_D7_ABILITY_MAT_A_SUBTITLE",
             "store_cal_runes_2x/cal_runes_2x", None, 5.99, evergreen=True),
)
BY_ITEM = {c.store_item_id: c for c in CALENDARS}
BY_REWARD = {c.reward_id: c for c in CALENDARS}


@dataclass(frozen=True)
class Sale:
    calendar: Calendar
    begin: int  # game time
    end: int  # exclusive


def _now() -> int:
    return clock.now()


def _sale(c: Calendar, year: int, month: int | None = None) -> Sale:
    """The calendar's sale of `year` (an evergreen one: of `month` of `year`, the whole game month)."""
    if c.evergreen:
        first = datetime(year, month or 1, 1, tzinfo=zone(TZ))
        nxt = (first + timedelta(days=32)).replace(day=1)
        return Sale(c, int(first.timestamp()), int(datetime(nxt.year, nxt.month, 1, tzinfo=zone(TZ)).timestamp()))
    first = datetime(year, c.month, c.day, tzinfo=zone(TZ))
    return Sale(c, int(first.timestamp()), int((first + timedelta(days=c.days)).timestamp()))


def _sales(c: Calendar, year: int) -> list[Sale]:
    return [_sale(c, year, m) for m in range(1, 13)] if c.evergreen else [_sale(c, year)]


def sales_between(lo: int, hi: int) -> list[Sale]:
    """Every sale that runs at some point of game time [lo, hi), by begin."""
    first = datetime.fromtimestamp(lo, zone(TZ)).year - 1
    last = datetime.fromtimestamp(hi, zone(TZ)).year
    out = [s for y in range(first, last + 1) for c in CALENDARS for s in _sales(c, y) if s.end > lo and s.begin < hi]
    return sorted(out, key=lambda s: (s.begin, s.calendar.key))


def active(now: int) -> list[Sale]:
    return sales_between(now, now + 1)


def _row(gd: "Gamedata", c: Calendar) -> dict:
    return gd.by_id("dailyReward").get(c.reward_id) or {}


def _rewards(gd: "Gamedata", c: Calendar) -> list[dict]:
    tiers = _row(gd, c).get("tiers") or [{}]
    return tiers[0].get("rewards") or []


def _feature_requirement(gd: "Gamedata") -> str:
    for t in gd.table("lockableFeatures"):
        for e in t.get("lockableFeaturesList", []):
            if e.get("feature") == FEATURE:
                return e.get("unlockRequirement", "")
    return ""


def eligible(gd: "Gamedata", player: pb.Player, c: Calendar) -> bool:
    """The player sees the calendar: the calendar tabs unlocked and the row's own requirement met."""
    from arcane_server.game import requirement_met

    return (requirement_met(gd, player, _feature_requirement(gd))
            and requirement_met(gd, player, _row(gd, c).get("requirement", "")))


def entry(player: pb.Player, reward_id: int) -> pb.DailyReward | None:
    return next((r for r in player.daily_rewards if r.reward_id == reward_id), None)


def owned_this_sale(e: pb.DailyReward | None, s: Sale) -> bool:
    return e is not None and not e.is_preview and e.store_item_available_time == s.end


def _running(e: pb.DailyReward | None) -> bool:
    return e is not None and not e.is_preview and not e.completed


def _state(session: Session) -> dict:
    from arcane_server.handlers.inbox_store import _load_state

    return _load_state(session.game, session.public_id)


def taken(state: dict, e: pb.DailyReward | None, s: Sale) -> int:
    """Times the player took the calendar in sale `s` (a dated one: once at most)."""
    if s.calendar.evergreen:
        return state.get(STATE_KEY, {}).get(f"{s.calendar.key}:{s.begin}", 0)
    return int(owned_this_sale(e, s))


def can_take(state: dict, e: pb.DailyReward | None, s: Sale) -> bool:
    """Not running, and taken fewer times than the sale allows."""
    return not _running(e) and taken(state, e, s) < s.calendar.limit


def _set_preview(e: pb.DailyReward, s: Sale) -> None:
    c = s.calendar
    e.Clear()
    e.reward_id = c.reward_id
    e.is_preview = True
    e.store_item_def = c.store_item_id
    e.store_item_available_time = s.end
    if c.usd:
        e.store_item_cost_item_id = GEMS
        e.store_item_cost_count = c.price


def roll(session: Session, now: int | None = None) -> bool:
    """Bring the player's calendar entries up to date (before the client sees the player): a preview for every
    calendar on sale that the player can take, previews of past sales dropped, owned calendars kept until done (and,
    done, never claimable again: FINISHED_RESET_TIME).
    Returns whether anything changed (the caller saves)."""
    now = _now() if now is None else now
    p, gd, state = session.player, session.game.gamedata, _state(session)
    before = [r.SerializeToString() for r in p.daily_rewards]
    on_sale = {s.calendar.reward_id: s for s in active(now)}
    keep = []
    for r in p.daily_rewards:
        if r.is_preview and r.reward_id in BY_REWARD and (
                r.reward_id not in on_sale or not eligible(gd, p, BY_REWARD[r.reward_id])):
            continue  # a preview of a sale that is over (or of a calendar the player cannot take)
        c = pb.DailyReward()
        c.CopyFrom(r)
        if c.completed:
            c.reset_time = FINISHED_RESET_TIME  # (also finished on a version that left the last claim's)
        keep.append(c)
    for s in on_sale.values():
        if not eligible(gd, p, s.calendar):
            continue
        e = next((r for r in keep if r.reward_id == s.calendar.reward_id), None)
        if e is None:
            e = pb.DailyReward()
            keep.append(e)
            _set_preview(e, s)
        elif e.is_preview or (e.completed and can_take(state, e, s) and (
                e.store_item_available_time != s.end or s.calendar.evergreen)):
            _set_preview(e, s)  # (a finished calendar can be taken again in a later sale; an evergreen one, again)
    del p.daily_rewards[:]
    p.daily_rewards.extend(keep)
    return [r.SerializeToString() for r in p.daily_rewards] != before


def preview_ids(player: pb.Player, now: int) -> list[int]:
    """Calendars the player can take now (SpecialOfferDynamicMessage.available_daily_reward_ids: NEW badges)."""
    return sorted(r.reward_id for r in player.daily_rewards if r.is_preview and r.store_item_available_time > now)


# --- store ------------------------------------------------------------------------------------------------------


def _limits(count: int, limit: int) -> pb.PurchaseLimits:
    """Shown "{limit - count} / {limit} AVAILABLE" (special_offers.player_item)."""
    limits = pb.PurchaseLimits(limit_elapsed_timestamp=NO_LIMIT_TS)
    limits.purchase_data.add(granularity=LIMIT_GRANULARITY, count=count, remaining_purchases=limit)
    return limits


def store_item(gd: "Gamedata", s: Sale, count: int = 0) -> pb.StoreItem:
    """The calendar's store card, while it can be taken. Under each highlighted item the client prints that item's
    range in item_counts (an item missing there prints garbage), so every rewarded item is listed with its total over
    the calendar, guaranteed: each day's reward is given."""
    c = s.calendar
    it = pb.StoreItem(id=c.store_item_id, name_key=c.name_key, subtitle_key=c.subtitle_key, main_image=c.image,
                      sticker_key=STICKER, store_pack_type=PACK_TYPE, daily_reward_id=c.reward_id, expiry=s.end)
    totals: dict[int, int] = {}
    for r in reversed(_rewards(gd, c)):
        totals[int(r["itemId"])] = totals.get(int(r["itemId"]), 0) + int(r["count"])
    it.highlighted_items.extend(totals)
    for item, n in totals.items():
        it.item_counts.add(item_id=item, count_min=n, count_max=n, guaranteed=True)
    if c.usd:
        it.cost.CopyFrom(pb.ItemCount(item_id=GEMS, count=c.price))
    else:
        it.is_free = True
    it.purchase_limits.CopyFrom(_limits(count, c.limit))
    return it


def items(session: Session, now: int) -> list[pb.StoreItem]:
    """The calendars the player can take now. A taken one leaves the store while it runs and once the sale's limit is
    reached: its days are claimed in the daily login popup, and an OUT OF STOCK card would keep its buy button (the
    client disables it only on a cooldown)."""
    gd, p, state = session.game.gamedata, session.player, _state(session)
    out = []
    for s in active(now):
        e = entry(p, s.calendar.reward_id)
        if eligible(gd, p, s.calendar) and can_take(state, e, s):
            out.append(store_item(gd, s, taken(state, e, s)))
    return out


def is_item(store_item_id: int) -> bool:
    return store_item_id in BY_ITEM


def current_item(session: Session, store_item_id: int) -> pb.StoreItem | None:
    return next((it for it in items(session, _now()) if it.id == store_item_id), None)


def add_store_tab(session: Session, store: pb.StoreResponse) -> None:
    its = items(session, _now())
    if its:
        tab = store.tabs.add(id=TAB_ID, sort_order=TAB_SORT_ORDER, name_key="STORE_TAB_NAME_PACKS", icon=TAB_ICON,
                             item_size=pb.MEDIUM_STORE_ITEM_SIZE)
        tab.items.extend(its)
        from arcane_server.handlers.inbox_store import borrow_showcase

        borrow_showcase(store, tab)


async def buy(session: Session, req: pb.BuyStoreItemRequest) -> pb.BuyStoreItemResponse:
    """buy_store_item for a calendar (inbox_store delegates here): pay its price (free ones cost nothing) and own it.
    Nothing is granted now: the days are claimed in the daily login popup (claim_daily_reward)."""
    from arcane_server.handlers import inbox_store as st

    now = _now()
    c = BY_ITEM[req.store_item_id]
    s = next((s for s in active(now) if s.calendar is c), None)
    p, gd = session.player, session.game.gamedata
    if s is None or not eligible(gd, p, c):
        raise RpcError(pb.BAD_REQUEST, f"login calendar {c.key} is not offered")
    roll(session, now)
    e, state = entry(p, c.reward_id), _state(session)
    if _running(e):
        raise RpcError(pb.BAD_REQUEST, f"login calendar {c.key} is still running")
    if not can_take(state, e, s):
        raise RpcError(pb.BAD_REQUEST, f"login calendar {c.key} already taken")
    res = pb.BuyStoreItemResponse(daily_reward_id=c.reward_id)
    if c.usd:
        st._pay(p, res.inventory_delta, [(GEMS, c.price)])
    if e is None:
        e = p.daily_rewards.add()
    _set_preview(e, s)
    e.is_preview = False
    count = taken(state, e, s)  # (a dated one: 1 now that it is owned)
    if c.evergreen:
        count += 1
        buys = {k: n for k, n in state.get(STATE_KEY, {}).items() if not k.startswith(f"{c.key}:")}  # (past sales)
        state[STATE_KEY] = {**buys, f"{c.key}:{s.begin}": count}
        st._save_state(session.game, session.public_id, state)
    session.save()
    res.purchase_limits.CopyFrom(_limits(count, c.limit))
    res.next_free_store_item_timestamp = p.next_free_store_item_timestamp
    res.refreshed_store.CopyFrom(st.player_store(session, now))
    return res


# --- mail ------------------------------------------------------------------------------------------------------


def _due_mail(session: Session, now: int) -> list:
    """The announcing mail of every calendar on sale that the player can take, until its sale ends."""
    from arcane_server.handlers.feature_mail import Mail

    gd, p = session.game.gamedata, session.player
    return [Mail(f"login_calendar:{s.calendar.key}:{s.begin}", *s.calendar.mail, s.end) for s in active(now)
            if s.calendar.mail is not None and eligible(gd, p, s.calendar)]


def _mail_keys(game: "Game") -> list[tuple[str, str, int]]:
    return [(*c.mail, 0) for c in CALENDARS if c.mail is not None]


def _register_mail() -> None:
    from arcane_server.handlers import feature_mail, home

    feature_mail.register("login_calendar", _due_mail, _mail_keys, feature=FEATURE)
    # The monthly DAILY LOGIN calendar's announcements: a calendar with one (home.calendar_mail: the client's
    # "October Daily Login Calendar - Classic Mr. Incredible Outfit", "November ... Stork Robin Hood Outfit") is
    # announced all its month to the players it is served to (an owner of the outfit gets another calendar and no
    # mail). December's #official-updates 2023-11-29 "12/01 | Daily login calendar featuring the Santa Jack outfit"
    # is in the inbox every December although December serves the usual calendar (its days are not known; Santa
    # Jack is in the store).
    feature_mail.register("daily_login_calendar", _due_month_mail,
                          lambda game: [(*k, 0) for k in home.calendar_mails()], feature="DAILY_LOGIN",
                          dated=True)
    feature_mail.register_dated("daily_login_calendar_dated", (
        feature_mail.Dated("DAILY_LOGIN_INBOX_OUTFIT_SANTA_JACK", (12, 1), (12, 31)),
    ), feature="DAILY_LOGIN")


def _due_month_mail(session: Session, now: int) -> list:
    """This month's calendar's mail, if it has one and is the one the player is served."""
    from arcane_server.handlers import feature_mail, home

    key = home.calendar_key_at(session, now)
    keys = home.calendar_mail(key)
    if keys is None:
        return []
    year, month = home.game_month(now)  # the calendar's month (the player's timezone)
    return [feature_mail.Mail(f"daily_login_calendar:{key}:{year}-{month:02d}", *keys, home.month_window(now)[1])]


_register_mail()


def content_problems(game: "Game") -> list[str]:
    """Every calendar: a PURCHASABLE dailyReward row, its texts, its store art, a store card listing what it highlights."""
    from arcane_server.handlers.leaderboards import _loc_keys

    problems = []
    keys, bundles, gd = _loc_keys(game), game.content.bundle_sizes, game.gamedata
    items_ = gd.by_id("inventoryItem")
    for c in CALENDARS:
        row = _row(gd, c)
        if row.get("type") != "PURCHASABLE":
            problems.append(f"login calendar {c.key}: dailyReward {c.reward_id} is not a PURCHASABLE row")
        rewards = _rewards(gd, c)
        if not rewards:
            problems.append(f"login calendar {c.key}: no rewards")
        problems += [f"login calendar {c.key}: unknown item {r.get('itemId')}" for r in rewards
                     if int(r.get("itemId", 0)) not in items_]
        for k in (c.name_key, c.subtitle_key):
            if k not in keys:
                problems.append(f"login calendar {c.key}: missing localization {k}")
        if c.image.split("/")[0] not in bundles:
            problems.append(f"login calendar {c.key}: asset bundle of {c.image} is not served")
        if rewards:
            from arcane_server.handlers.inbox_store import unlisted_highlights

            problems += [f"login calendar {c.key}: {m}" for m in unlisted_highlights(store_item(gd, _sale(c, 2023)))]
    for k in (STICKER,):
        if k not in keys:
            problems.append(f"login calendars: missing localization {k}")
    if TAB_ICON.split("/")[0] not in bundles:
        problems.append(f"login calendars: asset bundle of {TAB_ICON} is not served")
    if len(BY_ITEM) != len(CALENDARS) or len(BY_REWARD) != len(CALENDARS):
        problems.append("login calendars: duplicate ids")
    return problems