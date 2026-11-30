"""Remote PvP-style battles are settled when the battle server reports their end, not when the client asks.

The client asks for a remote battle's result (multiplayer_battle_result, koth_battle_result, ...) after it saw the
end. A client that missed the end (it was reloading after a reconnect when the battle ended and the battle server
closed the battle) goes back to the lobby without asking, and the result would never count. So when the battle
server reports the end (handlers/pvp.report_battle_outcome), the server runs each human player's result RPC on their
behalf right away (rpc.run_handler, as if their client had asked) and keeps the response. When the client does ask
later, it gets exactly that response (rpc.REPLAYS), so the result counts once either way.

RESULT_RPC is the single list of which RPC settles which kind of remote battle; handlers/pvp.remember_remote refuses a
kind missing from it, and `problems()` (checked at startup) that each one is a registered RPC with a battle_id.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from arcane_server import rpc, wire_time
from arcane_server.pending_battles import PendingBattles
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game

log = logging.getLogger(__name__)

# kind of remote battle (handlers/pvp.PendingBattle.kind) -> the RPC whose response settles it
RESULT_RPC: dict[str, str] = {
    "pvp": "multiplayer_battle_result",
    "social": "multiplayer_battle_result",  # friendly brawls (handlers/social_pvp.battle_result)
    "koth": "koth_battle_result",
    "lta": "limited_time_arena_battle_result",  # Summoner Showdown
    "club_war": "club_war_battle_result",
}
_RESULT_RPCS = frozenset(RESULT_RPC.values())


@dataclass
class Settled:
    rpc_name: str
    envelope: str  # the ResponseEnvelope (wire form), base64


# (battle id/public id) -> the settled response, until the client asks for it (persisted: survives a restart)
_SETTLED = PendingBattles("settled", Settled)
# settlements running now, by the same key: a client asking meanwhile waits for it instead of settling a second time
_RUNNING: dict[str, asyncio.Future[None]] = {}
_TASKS: set[asyncio.Task] = set()


def problems() -> list[str]:
    out = []
    for kind, name in sorted(RESULT_RPC.items()):
        spec = rpc.REGISTRY.get(name)
        if spec is None:
            out.append(f"remote {kind} battles settle with {name}, which is not a registered RPC")
        elif "battle_id" not in spec.request_type.DESCRIPTOR.fields_by_name:
            out.append(f"{name} (settles remote {kind} battles) has no battle_id in its request")
    return out


def check_kind(kind: str) -> None:
    if kind not in RESULT_RPC:
        raise ValueError(f"remote battle kind {kind!r} has no result RPC: add it to battle_settlement.RESULT_RPC")


def _key(battle_id: str, public_id: str) -> str:
    return f"{battle_id}/{public_id}"


def schedule(game: Game, battle_id: str, players: list[tuple[str, str]]) -> None:
    """Settle a reported battle for each (kind, public id) human in it, in the background (the report must not wait
    for it). Called while the report is handled; without an event loop (tools) nothing is settled."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for kind, public_id in players:
        key = _key(battle_id, public_id)
        if key in _RUNNING:
            continue
        _RUNNING[key] = loop.create_future()  # registered now: a result RPC arriving before the task runs waits
        task = loop.create_task(_settle(game, battle_id, kind, public_id, key))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)


async def _settle(game: Game, battle_id: str, kind: str, public_id: str, key: str) -> None:
    name = RESULT_RPC[kind]
    try:
        session = rpc.Session(public_id=public_id, game=game)
        req = rpc.REGISTRY[name].request_type(battle_id=battle_id)
        env = await rpc.run_handler(session, name, req.SerializeToString())
        if env.response_code != pb.OK:  # e.g. the client asked first: nothing left to settle
            log.warning("%s battle %s: not settled for %s (%s %s)", kind, battle_id, public_id,
                     pb.ResponseCode.Name(env.response_code), env.error_message)
            return
        env.dynamic_messages.extend(wire_time.dynamic_to_client(session.pending_dynamic))
        _SETTLED.put(game, key, Settled(name, base64.b64encode(env.SerializeToString()).decode()))
        log.info("%s battle %s: settled for %s from the battle server's report", kind, battle_id, public_id)
    except Exception:
        log.exception("%s battle %s: settling for %s failed", kind, battle_id, public_id)
    finally:
        _RUNNING.pop(key).set_result(None)


async def replay(session: rpc.Session, rpc_name: str, payload: bytes) -> pb.ResponseEnvelope | None:
    """rpc.REPLAYS: a result RPC for a battle the server already settled gets the settled response (once)."""
    if rpc_name not in _RESULT_RPCS:
        return None
    from arcane_server.handlers.pvp import _battle_id  # imports this module

    try:
        reported = rpc.REGISTRY[rpc_name].request_type.FromString(payload).battle_id
    except Exception:
        return None  # the handler reports the bad request
    key = _key(_battle_id(reported), session.public_id)
    if (running := _RUNNING.get(key)) is not None:
        await running
    settled = _SETTLED.get(session.game, key)
    if settled is None or settled.rpc_name != rpc_name:
        return None
    _SETTLED.pop(session.game, key)
    return pb.ResponseEnvelope.FromString(base64.b64decode(settled.envelope))


rpc.REPLAYS.append(replay)


async def settled_all() -> None:
    """Wait until every settlement started so far is done."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)
