"""Rank rewards of the leaderboard contests: one table per kind of contest and board.

A table lists its rank bands as (best rank, items as the ranking row shows them, left to right). Rows marked `seen` are
read off players' screenshots of the original boards; the others (`guess`) carry the same columns on down the board.
What the screenshots share is used for the contests that have none:
- the club boards of two damage contests pay the same row at the same rank, and the Passholder contest's 1st place
  continues them upwards: every club board uses it;
- the global damage boards of two contests pay the same Delta and Gamma runes. With no featured character the rest is
  Beta runes (2 per Gamma) and Passholder coins (200 per Gamma) down to rank 5: the bands below keep those ratios;
- the group boards of two character contests pay the same row at the same rank: every character contest uses it.
"""

from __future__ import annotations

from dataclasses import dataclass

Row = tuple[tuple[int, int], ...]
Bands = tuple[tuple[int, Row], ...]

# Placeholders a table's rows may name: the contest's character token and its profile frame (dropped when it has none).
TOKEN, FRAME = -1, -2

GEMS, GOLD, PASSHOLDER_COINS, CLUB_COINS = 31, 13, 7707209185139104, 3058145459290044
ALPHA, BETA, GAMMA, DELTA = 133, 3883066061505188, 6221535176831871, 4010306196179359
GRAND_ENERGY, CAMPAIGN_ENERGY = 5910100625777133, 2694745420183802
MAUI_TOKENS, GRAMMA_TALA_TOKENS, KUZCO_FRAME = 7783817140035183, 5472212811304502, 88267659469912
WARDING_ESSENCE, WIND_ESSENCE = 5554127934867117, 3502828265659883  # T7
VISION_FRAGMENT = 4369788399977460  # T8, every affiliation

GROUP_SIZE = 68  # the contest group: every participant is paid
TOP = 100  # boards that pay their top 100 (2021-03: the top 100 clubs and the top 100 players)
EVERYONE = 10_000  # boards that pay everyone on them (seen: rank 1,916): more ranks than there are players


@dataclass(frozen=True)
class RankTable:
    bands: Bands
    last: int  # the last rank paid

    def row(self, rank: int) -> Row:
        if not 0 < rank <= self.last:
            return ()
        return next(row for best, row in reversed(self.bands) if best <= rank)


def _table(last: int, columns: tuple[int, ...], rows: dict[int, tuple[int, ...]]) -> RankTable:
    """`rows`: best rank of the band -> the count of each column (0: not in this band)."""
    return RankTable(tuple((best, tuple((i, n) for i, n in zip(columns, counts, strict=True) if n))
                           for best, counts in rows.items()), last)


CLUB = _table(TOP, (GRAND_ENERGY, CAMPAIGN_ENERGY, CLUB_COINS), {
    1: (60, 120, 10_000),  # seen
    2: (55, 110, 9500), 3: (50, 100, 9000),  # guess
    4: (45, 90, 8500), 11: (40, 80, 8000),  # seen
    26: (35, 70, 7500), 51: (30, 60, 7000)})  # guess

# Contests for a character: energy spent, or upgrades of the event's characters.
CHARACTER_GROUP = _table(GROUP_SIZE, (FRAME, PASSHOLDER_COINS, BETA, GAMMA, TOKEN), {
    1: (1, 3000, 150, 50, 25), 2: (1, 2000, 100, 40, 20), 3: (1, 1500, 75, 30, 15), 4: (0, 1000, 50, 25, 10),  # seen
    11: (0, 750, 40, 20, 5),  # seen
    26: (0, 500, 30, 15, 3), 51: (0, 250, 20, 10, 2)})  # guess
CHARACTER_GLOBAL = _table(EVERYONE, (FRAME, GEMS, GOLD, TOKEN), {
    1: (1, 500, 5_000_000, 330), 2: (1, 400, 4_000_000, 230), 3: (1, 300, 3_000_000, 145),  # seen (no frame there)
    4: (1, 250, 2_000_000, 80),  # seen
    11: (0, 200, 1_000_000, 60),  # guess
    26: (0, 150, 500_000, 40),  # seen
    101: (0, 100, 250_000, 20)})  # guess

ENERGY_GROUP = _table(GROUP_SIZE, (ALPHA, BETA, GAMMA, WARDING_ESSENCE, WIND_ESSENCE), {
    1: (150, 75, 50, 50, 50), 2: (100, 50, 20, 45, 45), 3: (75, 35, 5, 40, 40), 4: (50, 25, 0, 35, 35),  # seen
    11: (40, 20, 0, 30, 30), 26: (30, 15, 0, 25, 25), 51: (20, 10, 0, 20, 20)})  # guess


def _damage_group(frame: int = 0) -> RankTable:
    f = int(bool(frame))
    return _table(GROUP_SIZE, (frame, PASSHOLDER_COINS, GAMMA, BETA, ALPHA), {
        1: (f, 5000, 30, 75, 150), 2: (f, 3000, 20, 50, 100),  # seen
        3: (f, 2000, 10, 35, 75), 4: (0, 1000, 5, 25, 50),  # seen
        11: (0, 750, 4, 20, 40), 26: (0, 500, 3, 15, 30), 51: (0, 250, 2, 10, 20)})  # guess


def _damage_global(frame: int = 0) -> RankTable:
    f = int(bool(frame))
    return _table(EVERYONE, (frame, DELTA, GAMMA, BETA, PASSHOLDER_COINS), {
        1: (f, 50, 100, 200, 20_000), 2: (f, 40, 75, 150, 15_000), 3: (f, 30, 50, 100, 10_000),  # seen
        4: (f, 25, 45, 90, 9000),  # seen
        11: (0, 20, 40, 80, 8000), 26: (0, 15, 35, 70, 7000),  # runes seen, the rest by their ratios
        101: (0, 0, 15, 30, 3000)})  # seen


DAMAGE_GROUP, DAMAGE_GLOBAL = _damage_group(), _damage_global()
EMPEROR_GROUP, EMPEROR_GLOBAL = _damage_group(KUZCO_FRAME), _damage_global(KUZCO_FRAME)

OCEANIC_GROUP = _table(GROUP_SIZE, (GAMMA, MAUI_TOKENS, GRAMMA_TALA_TOKENS), {
    1: (30, 25, 60), 2: (20, 15, 40), 3: (10, 10, 30), 4: (5, 5, 20),  # seen
    11: (4, 4, 15), 26: (3, 3, 10), 51: (2, 2, 5)})  # guess
OCEANIC_GLOBAL = _table(EVERYONE, (DELTA, GAMMA, MAUI_TOKENS, GRAMMA_TALA_TOKENS), {
    1: (50, 100, 330, 300), 2: (40, 75, 230, 250), 3: (30, 50, 145, 200), 4: (25, 45, 80, 150),  # seen
    11: (20, 40, 70, 100), 26: (15, 35, 60, 75),  # seen
    101: (0, 15, 20, 25)})  # guess (the runes: the other damage contests')

# The Sensational Six contest led by Platinum Minnie. No screenshot of it: the runes are the group board's of the
# Sensational Six contest before it (seen; its gems and gold make way for the frame and the tokens), the tokens ours.
SIX_GROUP = _table(GROUP_SIZE, (FRAME, TOKEN, GAMMA, BETA, ALPHA), {
    1: (1, 100, 50, 75, 150), 2: (1, 80, 20, 50, 100), 3: (1, 60, 5, 35, 75), 4: (0, 40, 0, 25, 50),
    11: (0, 25, 0, 20, 40), 26: (0, 15, 0, 15, 30), 51: (0, 10, 0, 10, 20)})
SIX_GLOBAL = _table(EVERYONE, (FRAME, DELTA, GAMMA, BETA, PASSHOLDER_COINS), {
    best: ((1 if best <= 4 else 0), *(dict(row).get(i, 0) for i in (DELTA, GAMMA, BETA, PASSHOLDER_COINS)))
    for best, row in DAMAGE_GLOBAL.bands})

# Damage contests of one character (or trio) in the PvP Arena: seen for Maleficent, whose global board gives the T8
# materials of her affiliation; Cruella's and the Tech trio's give those of theirs (guess).
DUEL_GROUP = _table(GROUP_SIZE, (GOLD, PASSHOLDER_COINS, GAMMA, BETA, ALPHA), {
    1: (250_000, 3000, 25, 75, 150), 2: (150_000, 2000, 15, 50, 100), 3: (100_000, 1000, 5, 35, 75),  # seen
    4: (0, 0, 0, 25, 50),  # seen
    11: (0, 0, 0, 20, 40), 26: (0, 0, 0, 15, 30), 51: (0, 0, 0, 10, 20)})  # guess


def duel_global(mirage: int, common: int) -> RankTable:
    return _table(EVERYONE, (DELTA, VISION_FRAGMENT, mirage, common), {
        1: (50, 480, 240, 240), 2: (40, 360, 180, 180), 3: (30, 240, 120, 120), 4: (25, 120, 60, 60),  # seen
        11: (20, 100, 50, 50), 26: (15, 80, 40, 40), 101: (0, 40, 20, 20)})  # guess


# T8 Mirage and common material per affiliation
KINGDOM_T8 = (1888778738265051, 688058347776208)
DOWNTOWN_VILLAIN_T8 = (1470570542306690, 4358575851543797)
DOWNTOWN_HERO_T8 = (850208742744554, 2315083388706788)

PASSHOLDER_GROUP = _table(GROUP_SIZE, (ALPHA, BETA, GAMMA, PASSHOLDER_COINS), {
    1: (250, 75, 50, 5000), 2: (150, 50, 20, 4000), 3: (100, 35, 5, 3000), 4: (50, 25, 0, 2000),  # seen
    11: (40, 20, 0, 1500), 26: (30, 15, 0, 1000), 51: (20, 10, 0, 500)})  # guess
PASSHOLDER_GLOBAL = _table(EVERYONE, (PASSHOLDER_COINS, GEMS, GOLD), {
    1: (10_000, 1000, 5_000_000), 2: (7500, 750, 4_000_000), 3: (5000, 500, 3_000_000),  # seen
    4: (4000, 400, 2_000_000),  # seen
    11: (3000, 300, 1_000_000), 26: (2000, 200, 500_000), 101: (1000, 100, 250_000)})  # guess

# No screenshot of these boards: ours.
GOLD_GROUP = _table(GROUP_SIZE, (GOLD,), {1: (500_000,), 2: (400_000,), 3: (300_000,), 4: (200_000,), 11: (150_000,),
                                          26: (100_000,), 51: (50_000,)})
GEMS_GLOBAL = _table(TOP, (GEMS,), {1: (1000,), 2: (750,), 3: (500,), 4: (300,), 11: (200,), 51: (100,)})
CATALYST_COUNTS = {1: 6, 2: 5, 3: 4, 4: 3, 11: 2, 26: 1}  # different catalysts of the contest's tier, one of each

# Kind.reward -> (the contest group's table, the global board's)
PROFILES: dict[str, tuple[RankTable, RankTable]] = {
    "character": (CHARACTER_GROUP, CHARACTER_GLOBAL),
    "energy": (ENERGY_GROUP, GEMS_GLOBAL),
    "damage": (DAMAGE_GROUP, DAMAGE_GLOBAL),
    "emperor": (EMPEROR_GROUP, EMPEROR_GLOBAL),
    "oceanic": (OCEANIC_GROUP, OCEANIC_GLOBAL),
    "sensational_six": (SIX_GROUP, SIX_GLOBAL),
    "duel_kingdom": (DUEL_GROUP, duel_global(*KINGDOM_T8)),
    "duel_downtown_villain": (DUEL_GROUP, duel_global(*DOWNTOWN_VILLAIN_T8)),
    "duel_downtown_hero": (DUEL_GROUP, duel_global(*DOWNTOWN_HERO_T8)),
    "gold": (GOLD_GROUP, GEMS_GLOBAL),
    "passholder": (PASSHOLDER_GROUP, PASSHOLDER_GLOBAL),
}


def catalyst_table(catalysts: tuple[int, ...]) -> RankTable:
    """The Inferno / Ascension energy contests' group board: the first CATALYST_COUNTS of `catalysts`."""
    return RankTable(tuple((best, tuple((i, 1) for i in catalysts[:n])) for best, n in CATALYST_COUNTS.items()), GROUP_SIZE)


def resolved(table: RankTable, token: int, frame: int) -> RankTable:
    """`table` with its placeholders filled in (0: the contest has none)."""
    names = {TOKEN: token, FRAME: frame}
    return RankTable(tuple((best, tuple((names.get(i, i), n) for i, n in row if names.get(i, i)))
                           for best, row in table.bands), table.last)
