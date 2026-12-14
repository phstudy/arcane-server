"""Game server -> battle server: register a remote battle (multiplayer profile, Settings.battle_server set).

The battle server (arcane_server.battle_server) bootstraps the battle right away and waits for the human players'
RemoteBattleWebsocket connections; the result comes back through `POST /internal/multiplayer_battle_end`
(app.py -> handlers/pvp.report_battle_outcome).
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import aiohttp

from arcane_server.config import Settings
from arcane_server.proto import serverproto_pb2 as pb

log = logging.getLogger(__name__)

SECRET_HEADER = "X-Arcane-Battle-Secret"
# The two servers must run the same code: what a result means changed over time (protocol 2: star_count is the engine's
# stars, as the original's battle server reported them, and the surviving characters moved to SURVIVORS_HEADER; a
# protocol-1 battle server sends the survivors as star_count, which would score up to 5 stars). Every internal call
# carries the sender's PROTOCOL (internal_headers) and the battle server's register reply carries its own: each side
# refuses another protocol (protocol_problem), so a battle server left on old code fails the battle's start, loudly,
# instead of mis-scoring it. Bump PROTOCOL with any such change.
PROTOCOL = 2
PROTOCOL_HEADER = "X-Arcane-Battle-Protocol"
# battle server -> game server, with a battle's result: every unit's end state, as the client reports it in a PvE
# battle end (UnitBattleResult): "<persistent id>:<alive 0|1>:<health percent>,..." (encode_units / decode_units)
UNITS_HEADER = "X-Arcane-Units"
# ... and the surviving squad characters per team, "<team 0>,<team 1>" (encode_counts / decode_counts; Summoner
# Showdown's points). The body's MultiplayerBattleTeamResult.star_count is the engine's star rating.
SURVIVORS_HEADER = "X-Arcane-Survivors"


def internal_headers(secret: str) -> dict[str, str]:
    """The headers of every internal call between the game server and the battle server, either way."""
    return {SECRET_HEADER: secret, PROTOCOL_HEADER: str(PROTOCOL)}


def protocol_problem(headers: Mapping[str, str], other: str) -> str | None:
    """None when the `other` side ("game server" / "battle server") sent this code's PROTOCOL, else what to do."""
    got = headers.get(PROTOCOL_HEADER, "")
    if got == str(PROTOCOL):
        return None
    return (f"the {other} speaks battle protocol {got or '1 (no ' + PROTOCOL_HEADER + ' header)'}, this server "
            f"{PROTOCOL}: the game server and the battle server run different versions. Run both from the same "
            f"release and restart them together; battles are refused until then rather than scored wrong")


def encode_units(units: Iterable[tuple[int, bool, float]]) -> str:
    """(persistent id, alive, health percent) per unit -> the UNITS_HEADER value."""
    return ",".join(f"{int(pid)}:{int(bool(alive))}:{float(hp):.6g}" for pid, alive, hp in units)


def decode_units(header: str) -> list[pb.UnitBattleResult]:
    """A UNITS_HEADER value -> the units' results; missing or malformed -> []."""
    try:
        out = []
        for part in filter(None, header.split(",")):
            pid, alive, hp = part.split(":")
            out.append(pb.UnitBattleResult(persistent_id=int(pid), is_alive=alive == "1", health_percent=float(hp)))
        return out
    except ValueError:
        return []


def encode_counts(counts: Iterable[int]) -> str:
    """A count per team -> the SURVIVORS_HEADER value."""
    return ",".join(str(int(n)) for n in counts)


def decode_counts(header: str) -> list[int] | None:
    """A SURVIVORS_HEADER value -> a count per team; missing or malformed -> None."""
    try:
        return [int(n) for n in header.split(",")] if header else None
    except ValueError:
        return None


class BattleServerUnavailable(Exception):
    pass


@dataclass(frozen=True)
class RemotePlayer:
    player_id: int  # player id in the bootstrap
    token: str  # the player_token the client connects with
    public_id: str


async def register(settings: Settings, battle_id: str, kind: str, bootstrap: bytes, players: list[RemotePlayer],
                   report_token: str, ai_level: str = "original") -> None:
    """`ai_level` (config.AI_LEVELS): how the battle server plays the players the engine plays."""
    body = {"battle_id": battle_id, "kind": kind, "bootstrap": base64.b64encode(bootstrap).decode(),
            "report_token": report_token, "ai_level": ai_level,
            "players": [{"player_id": p.player_id, "token": p.token, "public_id": p.public_id} for p in players]}
    url = f"{settings.battle_server_internal}/internal/battles"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            async with http.post(url, json=body, headers=internal_headers(settings.battle_secret)) as r:
                if r.status != 200:
                    raise BattleServerUnavailable(f"battle server answered {r.status}: {(await r.text())[:400]}")
                if (problem := protocol_problem(r.headers, "battle server")) is not None:
                    raise BattleServerUnavailable(problem)
    except aiohttp.ClientError as e:
        raise BattleServerUnavailable(f"battle server unreachable at {url}: {e}") from e
    log.info("registered %s battle %s with the battle server (%d human players)", kind, battle_id, len(players))
