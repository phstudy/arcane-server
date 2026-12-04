"""Gift Drops: free inbox gifts during the 2023-24 celebrations ("Daily Gift Drops"), next to the Flash Gifts
(flash_gifts.py, random times) of other weeks.

The 2023-24 schedule and the client's own mail texts give, per celebration, its days and when a gift drops (DROPS):
New Year January 01 - 08 (one a day), Valentine February 09 - 14 (one a day; a "Coming Soon" mail the day before),
anniversary March 10 - 16 and Spring April 18 - 24 (two a day, 7:00 - 9:00 AM and 7:00 - 9:00 PM PT, as their mails
say; "Coming Soon" mails), Paw Party August 14 - 21 (Paw Coins, one a day), Pixar Fest September 05 - 11 (one a day;
"Coming Soon" mail), Haunted Arena October 22 - 31 (Haunted Coins, one a day; the 202310 body with the 202210
subject, the only one) and the Realm of Infinite Desires raid launch December 19 - January 01 (one a day, every year
with the raid's launch calendar).
What a gift held is not known except the Paw Party / Haunted coins: those give 2,500 coins (the 2023-08 Paw Party
flash gifts' amount), the others rotate through flash_gifts.GIFTS (custom). The bonus drops for the top VIP tier
(*_GIFTDROPBONUS / _COUNCIL mails) are not sent.

A drop is a mail that can be claimed from its window's start for the window (a whole day for the daily ones) or
Toggles.flash_gift_ttl_s, whichever is longer (multiplayer: the 2-hour windows as the original); it is delivered when
the inbox is looked at in that time (inbox_store.INBOX_HOOKS), once per drop (message id giftdrop:<key>:<time>).
Days and windows are Pacific time, on the game calendar (clock.py), every year.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from arcane_server import clock
from arcane_server.handlers.flash_gifts import GIFTS, PACIFIC
from arcane_server.rpc import Session

if TYPE_CHECKING:
    from arcane_server.game import Game

DAILY = ((0, 24),)  # one drop a day, claimable all day
TWICE = ((7, 9), (19, 21))  # "between 7:00 AM - 9:00 AM PT and 7:00 PM - 9:00 PM PT"
PAW_COINS, HAUNTED_COINS = 1310606453950184, 2070089223357290  # festivals.FESTIVALS coins
COINS = 2500  # a festival-coin gift drop (the 2023-08 Paw Party flash gifts: 2,500 Paw Coins)


@dataclass(frozen=True)
class GiftDrop:
    key: str
    first: tuple[int, int]  # (month, day), Pacific, every year
    days: int  # how many days in a row (may run into the next year)
    subject_key: str
    body_key: str
    windows: tuple[tuple[int, int], ...]  # (from hour, to hour) Pacific of each drop of a day
    gifts: tuple[tuple[int, int], ...] = ()  # what the drops hold in turn (empty: flash_gifts.GIFTS)
    soon: tuple[str, str] | None = None  # (subject, body) of its "Coming Soon" mail, sent the day before


DROPS: tuple[GiftDrop, ...] = (
    GiftDrop("new_year", (1, 1), 8, "INBOX_EVENT_202201_NEWYEAR_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202201_NEWYEAR_GIFTDROP_BODY", DAILY,
             ((1128830691478701, 1),) + GIFTS),
    GiftDrop("valentine", (2, 9), 6, "INBOX_EVENT_202402_VALENTINE_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202402_VALENTINE_GIFTDROP_BODY", DAILY,
             soon=("INBOX_EVENT_202402_VALENTINE_GIFTDROP_START_SUBJECT", "INBOX_EVENT_202402_VALENTINE_GIFTDROP_START_BODY")),
    GiftDrop("anniversary", (3, 10), 7, "INBOX_EVENT_202303_ANNIVERSARYGIFTDROP_SUBJECT",
             "INBOX_EVENT_202303_ANNIVERSARYGIFTDROP_BODY", TWICE,
             ((8377576622164539, 1), (3958729033504640, 1), (654452277031313, 1), (3118925550489220, 1),
              (2258087071434430, 1), (5338227793574945, 1)) + GIFTS,
             soon=("INBOX_EVENT_202303_ANNIVERSARYGIFTDROPSOON_SUBJECT", "INBOX_EVENT_202303_ANNIVERSARYGIFTDROPSOON_BODY")),
    GiftDrop("spring", (4, 18), 7, "INBOX_EVENT_202304_SPRING_GIFTDROP_SUBJECT", "INBOX_EVENT_202304_SPRING_GIFTDROP_BODY",
             TWICE, ((1539213557090504, 1), (6518912382407990, 1)) + GIFTS,
             soon=("INBOX_EVENT_202304_SPRING_GIFTDROP_COMINGSOON_SUBJECT",
                   "INBOX_EVENT_202304_SPRING_GIFTDROP_COMINGSOON_BODY")),
    GiftDrop("paw_party", (8, 14), 8, "INBOX_EVENT_202308_PAWPARTY_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202308_PAWPARTY_GIFTDROP_BODY", DAILY, ((PAW_COINS, COINS),)),
    GiftDrop("pixar_fest", (9, 5), 7, "INBOX_EVENT_202309_PIXARFEST_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202309_PIXARFEST_GIFTDROP_BODY", DAILY,
             ((2615602684957550, 1), (2868351577676258, 1)) + GIFTS,
             soon=("INBOX_EVENT_202309_PIXARFEST_GIFTDROPSOON_SUBJECT", "INBOX_EVENT_202309_PIXARFEST_GIFTDROPSOON_BODY")),
    GiftDrop("haunted", (10, 22), 10, "INBOX_EVENT_202210_HAUNTED_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202310_HAUNTED_GIFTDROP_BODY", DAILY,
             ((6306206750702501, 1),) + ((HAUNTED_COINS, COINS),) * 9),
    GiftDrop("jafar_raid", (12, 19), 14, "INBOX_EVENT_202312_JAFAR_RAID_GIFTDROP_SUBJECT",
             "INBOX_EVENT_202312_JAFAR_RAID_GIFTDROP_BODY", DAILY),
)


@dataclass(frozen=True)
class Drop:
    drop: GiftDrop
    at: int  # game time the window opens
    until: int  # game time the window closes
    gift: tuple[int, int]


@dataclass(frozen=True)
class Run:
    drop: GiftDrop
    begin: int  # the first day's midnight (game time)
    end: int  # the last window's close


def _now() -> int:
    return clock.now()


def _at(d: date, hour: int) -> int:
    return int((datetime(d.year, d.month, d.day, tzinfo=PACIFIC) + timedelta(hours=hour)).timestamp())


def _first_day(g: GiftDrop, d: date) -> date | None:
    """The first day of the run of `g` that day `d` belongs to, if any."""
    for year in (d.year, d.year - 1):
        first = date(year, *g.first)
        if 0 <= (d - first).days < g.days:
            return first
    return None


def runs_between(lo: int, hi: int) -> list[Run]:
    """Every run that is on at some point of game time [lo, hi)."""
    y0 = datetime.fromtimestamp(lo, PACIFIC).year - 1
    y1 = datetime.fromtimestamp(hi, PACIFIC).year
    out = []
    for year in range(y0, y1 + 1):
        for g in DROPS:
            first = date(year, *g.first)
            last = first + timedelta(days=g.days - 1)
            r = Run(g, _at(first, 0), _at(last, g.windows[-1][1]))
            if r.end > lo and r.begin < hi:
                out.append(r)
    return sorted(out, key=lambda r: (r.begin, r.drop.key))


def drops_on(d: date) -> list[Drop]:
    out = []
    for g in DROPS:
        first = _first_day(g, d)
        if first is None:
            continue
        gifts = g.gifts or GIFTS
        n = (d - first).days * len(g.windows)
        out += [Drop(g, _at(d, a), _at(d, b), gifts[(n + i) % len(gifts)]) for i, (a, b) in enumerate(g.windows)]
    return out


def open_drops(now: int, ttl: int) -> list[Drop]:
    """Drops claimable at game time `now`: from their window's start for max(window, `ttl`)."""
    today = datetime.fromtimestamp(now, PACIFIC).date()
    out = []
    for back in range(ttl // 86400 + 2):
        out += [x for x in drops_on(today - timedelta(days=back)) if x.at <= now < max(x.until, x.at + ttl)]
    return sorted(out, key=lambda x: (x.at, x.drop.key))


def deliver(session: Session) -> None:
    """inbox_store.INBOX_HOOKS: mail every open drop not mailed yet, and the "Coming Soon" mail on the day before."""
    from arcane_server.handlers.inbox_store import send_inbox_message

    now = _now()
    ttl = session.game.settings.toggles.flash_gift_ttl_s
    for x in open_drops(now, ttl):
        send_inbox_message(session.game, session.public_id, subject_key=x.drop.subject_key, body_key=x.drop.body_key,
                           attachments=[x.gift], ttl_s=max(1, max(x.until, x.at + ttl) - now),
                           message_id=f"giftdrop:{x.drop.key}:{x.at}")
    tomorrow = datetime.fromtimestamp(now, PACIFIC).date() + timedelta(days=1)
    for g in DROPS:
        if g.soon is not None and (g.first[0], g.first[1]) == (tomorrow.month, tomorrow.day):
            begin = _at(tomorrow, 0)
            send_inbox_message(session.game, session.public_id, subject_key=g.soon[0], body_key=g.soon[1],
                               ttl_s=max(1, begin - now), message_id=f"giftdrop:{g.key}:soon:{begin}")


def content_problems(game: Game) -> list[str]:
    from arcane_server.handlers.leaderboards import _loc_keys

    keys, items = _loc_keys(game), game.gamedata.by_id("inventoryItem")
    out = []
    for g in DROPS:
        texts = (g.subject_key, g.body_key) + (g.soon or ())
        out += [f"gift drop {g.key}: missing localization {k}" for k in texts if k not in keys]
        out += [f"gift drop {g.key}: unknown item {i}" for i, _ in g.gifts if i not in items]
        if not g.windows or any(not 0 <= a < b <= 24 for a, b in g.windows) or not 1 <= g.days <= 31:
            out.append(f"gift drop {g.key}: bad windows {g.windows} or days {g.days}")
    if len({g.key for g in DROPS}) != len(DROPS):
        out.append("gift drops: duplicate keys")
    return out


def _register() -> None:
    from arcane_server.handlers import inbox_store

    if deliver not in inbox_store.INBOX_HOOKS:
        inbox_store.INBOX_HOOKS.append(deliver)


_register()
