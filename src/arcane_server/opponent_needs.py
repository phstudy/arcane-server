"""What the generated players must keep to stay opponents: one list, `NEEDS`, of every mode that picks a server-played
opponent by the squad it can field, with what that squad is.

population_growth.py never takes a listed squad away when a player follows a weaker human: its characters are never
dropped and never fall below the need's stars / gear tier (`kept`). So a generated player that could field a mode's
squad when it was generated always can, and every mode finds opponents however weak the human it follows (a new
account on a fresh server). A new mode that picks generated opponents by squad requirements adds its Need here.

Checks: `problems` (a generated population that leaves a variant without anyone able to field it refuses to start:
population.generate); tests/test_opponent_needs.py (a fresh server, one new account, the population following it: every
mode starts a battle; every player keeps every squad it fielded).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arcane_server.gamedata import Gamedata
    from arcane_server.proto import serverproto_pb2 as pb


@dataclass(frozen=True)
class Need:
    mode: str
    variants: Callable[[Gamedata], tuple[str, ...]]  # every variant the mode can ask for (e.g. one per season)
    squads: Callable[[Gamedata, pb.Player], dict[str, tuple[int, ...]]]  # variant -> the characters p fields in it
    floor: Callable[[], tuple[int, int]]  # the lowest (stars, gear tier) a kept character may fall to


def _pvp_variants(_gd: Gamedata) -> tuple[str, ...]:
    return ("attack", "defense")


def _pvp_squads(gd: Gamedata, p: pb.Player) -> dict[str, tuple[int, ...]]:
    """PvP, Sorcerer's Tournament, club war, friendly brawls: a full squad (saved, topped up with the strongest)."""
    from arcane_server.handlers import pvp

    out = {}
    for variant, squad in (("attack", pvp.pvp_squad(gd, p)), ("defense", pvp.defense_squad(gd, p))):
        if len(squad.units) == pvp.SQUAD_SIZE:
            out[variant] = tuple(u.definition_id for u in squad.units)
    return out


def _lta_variants(_gd: Gamedata) -> tuple[str, ...]:
    from arcane_server.handlers import summoner_showdown

    return summoner_showdown.season_codes()


def _lta_squads(gd: Gamedata, p: pb.Player) -> dict[str, tuple[int, ...]]:
    from arcane_server.handlers import summoner_showdown

    return summoner_showdown.server_played_squads(gd, p)


def _lta_floor() -> tuple[int, int]:
    from arcane_server.handlers import summoner_showdown

    return summoner_showdown.MIN_RARITY, summoner_showdown.MIN_GEAR


NEEDS: tuple[Need, ...] = (
    Need("PvP / Sorcerer's Tournament / club war / friendly brawls", _pvp_variants, _pvp_squads, lambda: (1, 1)),
    Need("Summoner Showdown", _lta_variants, _lta_squads, _lta_floor),
)


def kept(gd: Gamedata, p: pb.Player) -> dict[int, tuple[int, int]]:
    """Every character `p` fields in some need's variant -> the lowest (stars, gear tier) it may fall to."""
    out: dict[int, tuple[int, int]] = {}
    for need in NEEDS:
        stars, gear = need.floor()
        for units in need.squads(gd, p).values():
            for uid in units:
                s, g = out.get(uid, (1, 1))
                out[uid] = (max(s, stars), max(g, gear))
    return out


def fielded(gd: Gamedata, p: pb.Player) -> set[tuple[str, str]]:
    """The (mode, variant) pairs `p` can field."""
    return {(need.mode, v) for need in NEEDS for v in need.squads(gd, p)}


def problems(gd: Gamedata, players: list[pb.Player]) -> list[str]:
    """Every (mode, variant) no player of `players` can field (nothing for an empty population)."""
    if not players:
        return []
    seen = set().union(*(fielded(gd, p) for p in players))
    return [f"{need.mode} ({v}): no generated player can field a squad" for need in NEEDS
            for v in need.variants(gd) if (need.mode, v) not in seen]
