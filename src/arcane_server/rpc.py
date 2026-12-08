"""RPC registry: maps the envelope's `rpc_name` to a typed handler.

Handlers are registered with `@rpc("name", RequestType)` and return a response protobuf message
(or an `RpcError`). The registry is the single list of implemented RPCs.
"""

from __future__ import annotations

import logging
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from google.protobuf.message import Message

from google.protobuf import text_format

from arcane_server import wire_time
from arcane_server.clock import player_timezone
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc_catalog import CATALOG

if TYPE_CHECKING:
    from arcane_server.game import Game

log = logging.getLogger(__name__)


class RpcError(Exception):
    def __init__(self, code: int = pb.ERROR, message: str = ""):
        super().__init__(message or pb.ResponseCode.Name(code))
        self.code = code
        self.message = message


@dataclass
class Session:
    """One authenticated client connection."""

    public_id: str
    game: "Game"
    # the host name this client reached the server at (app.client_host): a battle server address without a host
    # (ARCANE_BATTLE_SERVER=":port") is handed out on it
    client_host: str = "127.0.0.1"
    # dynamic messages to carry on the next response
    pending_dynamic: list[pb.DynamicMessage] = field(default_factory=list)
    # per-connection state owned by handlers and AFTER_RPC hooks (e.g. what this client was last told), keyed by module
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def player(self) -> pb.Player:
        return self.game.player(self.public_id)

    def save(self) -> None:
        self.game.save(self.public_id)


def _ensure_inventory_delta(msg: Message) -> None:
    """Responses with an `inventory_delta` field always carry one, empty if nothing changed, as the client
    expects: it passes it straight to its inventory handlers, and its club inventory handler crashes on a missing
    one."""
    field = msg.DESCRIPTOR.fields_by_name.get("inventory_delta")
    if field is not None and field.message_type is not None and not msg.HasField("inventory_delta"):
        msg.inventory_delta.SetInParent()


# Request param is Any: each handler takes its concrete request type (checked against the catalog at startup).
Handler = Callable[[Session, Any], Awaitable[Message]]


@dataclass(frozen=True)
class RpcSpec:
    name: str
    request_type: type[Message]
    handler: Handler


REGISTRY: dict[str, RpcSpec] = {}
# Called after every handled RPC (session, rpc name), successful or not, in the player's timezone, before the
# response goes out: cross-cutting reactions that queue dynamic messages on session.pending_dynamic
# (arcane_server.tutorial: contextual messages, feature unlocks; handlers/special_offers.py: the current offers).
AFTER_RPC: list[Callable[[Session, str], None]] = []
# Watch what a handler changes: each watcher is called before the handler (in the player's timezone) and returns a
# finisher, or None when it has nothing to watch; the finisher gets the response of a successful handler before it is
# reported (conversions, wire time), so it can still add to the response's InventoryDelta. Items granted while the
# handler ran are counted in `inventory.granted()` (handlers/leaderboards.py: the character-upgrade contests).
WATCHERS: list[Callable[[Session], Callable[[Message], None] | None]] = []
# Entered around every handler run (a client's RPC and the server's own answers: battle_settlement.py) and exited
# however it ends (answered, failed, cancelled by a disconnect): what must hold only while an RPC is being answered
# (population_growth: the adjustment waits meanwhile). A start / end pair split over WATCHERS and AFTER_RPC leaked the
# start whenever the end hook did not run.
ANSWERING: list[Callable[[Session], AbstractContextManager[None]]] = []
# Responses the server made before the client asked (battle_settlement.py: a remote battle's result, settled when the
# battle server reported the end): (session, rpc name, request payload) -> that response, or None to run the handler.
# AFTER_RPC hooks and the session's queued dynamic messages still apply to a replayed response.
REPLAYS: list[Callable[[Session, str, bytes], Awaitable[pb.ResponseEnvelope | None]]] = []


# The client's RPCs without a handler, each with why no player reaches it. They answer an empty OK (a default
# message with its inventory_delta), as before; any other RPC without a handler answers ERROR, and a catalog RPC
# that is neither implemented nor listed here fails the start (registry_problems).
UNREACHABLE: dict[str, str] = {
    "auth": "the client's legacy login path; it signs in with auth_token (HTTP)",
    "auth_token": "served over HTTP (app.http_auth_token), not as a socket RPC",
    "meta": "served over HTTP (app.http_meta), not as a socket RPC",
    "cheat": "no caller in the client",
    "claim_chapter_reward": "no caller in the client (its chapter service is unused)",
    "start_chapter": "no caller in the client (its chapter service is unused)",
    "claim_quest_goal_reward": "no caller in the client (its quest service is unused)",
    "claim_all_quest_goal_rewards": "no caller in the client (its quest service is unused)",
    "home_store": "asked only inside `home`, which answers it (handlers/home.py)",
    "home_inbox": "asked only inside `home`, which answers it (handlers/home.py)",
    "home_player_activity": "asked only inside `home`, which answers it (handlers/home.py)",
    "coop_find_match": "co-op squad select: no co-op battle mode is offered",
    "coop_invite_to_match": "co-op squad select: no co-op battle mode is offered",
    "coop_accept_match": "answers a co-op invite push, which is never sent",
    "decline_match": "answers a co-op invite push, which is never sent",
}


def registry_problems() -> list[str]:
    """Handlers whose name/request type disagree with the client's RPC catalog, and catalog RPCs that are neither
    implemented nor listed in UNREACHABLE (checked at startup)."""
    problems = [f"rpc '{name}' has no handler: implement it, or list it in rpc.UNREACHABLE with why no player "
                f"reaches it" for name in sorted(set(CATALOG) - set(REGISTRY) - set(UNREACHABLE))]
    for name, spec in sorted(REGISTRY.items()):
        entry = CATALOG.get(name)
        if entry is None:
            problems.append(f"handler '{name}' is not an RPC the v29 client knows")
        elif spec.request_type.DESCRIPTOR.name != entry[0]:
            problems.append(f"handler '{name}' takes {spec.request_type.DESCRIPTOR.name}, client sends {entry[0]}")
    return problems


def response_type(name: str) -> type[Message] | None:
    entry = CATALOG.get(name)
    return getattr(pb, entry[1], None) if entry else None


def describe_request(name: str, payload: bytes) -> str:
    entry = CATALOG.get(name)
    msg_type = getattr(pb, entry[0], None) if entry else None
    if msg_type is None:
        return f"<{len(payload)}B, unknown rpc>"
    try:
        return text_format.MessageToString(msg_type.FromString(payload), as_one_line=True)[:500] or "{}"
    except Exception as e:
        return f"<undecodable {msg_type.__name__}: {e}>"


def rpc(name: str, request_type: type[Message]) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        if name in REGISTRY:
            raise RuntimeError(f"duplicate rpc handler: {name}")
        REGISTRY[name] = RpcSpec(name, request_type, fn)
        return fn

    return deco


async def dispatch(session: Session, req: pb.RequestEnvelope) -> pb.ResponseEnvelope:
    res = None
    for replay in REPLAYS:
        if (res := await replay(session, req.rpc_name, req.payload)) is not None:
            log.info("rpc=%s cid=%d ok (settled before it was asked) %dB", req.rpc_name, req.correlation_id,
                     len(res.payload))
            break
    if res is None:
        res = await run_handler(session, req.rpc_name, req.payload, req.correlation_id)
    res.correlation_id = req.correlation_id
    for hook in AFTER_RPC:
        try:
            with player_timezone(session.game.timezone(session.public_id)):
                hook(session, req.rpc_name)
        except Exception:
            log.exception("after-rpc hook %s failed (rpc=%s)", getattr(hook, "__name__", hook), req.rpc_name)
    # The client processes dynamic messages only on a successful response (on an error it drops them), so they
    # stay queued through an error for the next success.
    if session.pending_dynamic and res.response_code == pb.OK:
        res.dynamic_messages.extend(wire_time.dynamic_to_client(session.pending_dynamic))
        session.pending_dynamic.clear()
    return res


async def run_handler(session: Session, rpc_name: str, payload: bytes, correlation_id: int = -1) -> pb.ResponseEnvelope:
    """One RPC's handler with its WATCHERS, inside its ANSWERING contexts, as `dispatch` runs it, but without the
    AFTER_RPC hooks; the dynamic messages the handler queued stay on session.pending_dynamic. Also for the server
    answering an RPC on a player's behalf before their client asks (battle_settlement.py; correlation id -1 in the
    log)."""
    with ExitStack() as answering:
        for enter in ANSWERING:
            answering.enter_context(enter(session))
        return await _run_handler(session, rpc_name, payload, correlation_id)


async def _run_handler(session: Session, rpc_name: str, payload: bytes, correlation_id: int) -> pb.ResponseEnvelope:
    res = pb.ResponseEnvelope()
    spec = REGISTRY.get(rpc_name)
    if spec is None and rpc_name not in UNREACHABLE:
        log.warning("UNIMPLEMENTED rpc=%s cid=%d req=%s", rpc_name, correlation_id, describe_request(rpc_name, payload))
        session.game.record_unimplemented(rpc_name, payload)
        res.response_code = pb.ERROR
        res.error_message = f"{rpc_name} is not implemented"
        return res
    if spec is None:
        # An RPC no player reaches (UNREACHABLE): an empty payload decodes as a default message of any type.
        # Logged loudly so a call that does arrive is visible.
        log.warning("UNIMPLEMENTED rpc=%s cid=%d req=%s", rpc_name, correlation_id, describe_request(rpc_name, payload))
        session.game.record_unimplemented(rpc_name, payload)
        # ...but a default message still needs its inventory_delta: the client hands it to its inventory handlers
        # (the club inventory handler crashed on buy_expired_daily_login before it was implemented).
        resp_type = response_type(rpc_name)
        if resp_type is not None:
            out = resp_type()
            _ensure_inventory_delta(out)
            res.payload = out.SerializeToString()
        return res
    from arcane_server.inventory import counting_grants, report_conversions

    session.game.take_conversions(session.public_id)  # made outside an RPC (admin): not this response's to report
    try:
        body = spec.request_type.FromString(payload)
        wire_time.from_client(body)  # the client's real timestamps -> game time (handlers work in game time)
        with player_timezone(session.game.timezone(session.public_id)), counting_grants():
            finishers = [f for w in WATCHERS if (f := w(session)) is not None]
            out = await spec.handler(session, body)
            _ensure_inventory_delta(out)
            for finish in finishers:
                finish(out)
        # extra tokens etc. the handler granted were converted when it saved (game.Game.save): report it like the
        # game, in the response's InventoryDelta (the client shows them as CONVERTED)
        report_conversions(out, session.game.take_conversions(session.public_id))
        res.payload = wire_time.payload_to_client(type(out), out.SerializeToString())  # game -> real time
        log.info("rpc=%s cid=%d ok %dB", rpc_name, correlation_id, len(res.payload))
    except RpcError as e:
        res.response_code = e.code
        res.error_message = e.message
        log.warning("rpc=%s cid=%d error=%s %s", rpc_name, correlation_id, e.code, e.message)
    except Exception:
        log.exception("rpc=%s cid=%d crashed", rpc_name, correlation_id)
        res.response_code = pb.ERROR
        res.error_message = "internal error"
    return res
