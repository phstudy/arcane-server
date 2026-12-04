"""Rule-based AI clubmates and English chat (Toggles.ai_chat).

Designed to run embedded on a phone with zero extra RAM and no blocking on RPCs:
- Every AI player gets a deterministic Persona derived from its player id, club role, and own top heroes (no DB
  migration needed).
- A lightweight rule engine decides *who* speaks, *when*, and *about what* (club chat replies, welcoming new
  human members, greeting when recruited into a newly created club, occasional donation remarks, and low-frequency
  ambient chat when a club has been quiet).
- Text generation goes through a pluggable `ChatBackend` protocol. The default `TemplateChatBackend` is 100%
  offline, English-only, zero-dependency, and deduplicates recent lines per club. A future on-device backend
  can be registered with `set_backend()` and falls back to templates automatically when unavailable.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from arcane_server import loc_text
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.rpc import Session

log = logging.getLogger(__name__)

Archetype = Literal["leader", "veteran", "casual", "newbie", "lurker"]
Tone = Literal["warm", "brief", "playful", "tactical"]

# Real-time pacing, anti-noise & phone resource thresholds (mutable for tests)
REPLY_DELAY_RANGE: tuple[float, float] = (1.5, 4.5)
SECOND_REPLY_DELAY_RANGE: tuple[float, float] = (2.5, 6.0)
SECOND_REPLY_CHANCE: float = 0.20
MEMBER_COOLDOWN_S: float = 90.0  # per-AI cooldown before speaking again
CLUB_REPLY_COOLDOWN_S: float = 15.0  # minimum real seconds between AI reply rounds in a club
CLUB_RATE_WINDOW_S: float = 300.0  # sliding window for club-wide AI message cap
CLUB_MAX_MSGS_PER_WINDOW: int = 6  # max AI messages per club within CLUB_RATE_WINDOW_S
MAX_PENDING_TASKS: int = 4  # hard cap on concurrent background reply tasks (phone resource guard)
MAX_CANDIDATES_SCANNED: int = 12  # cap AI members evaluated per reply (avoids scanning full 50-member rosters)
BACKEND_TIMEOUT_S: float = 4.0  # timeout for custom/on-device ChatBackend before falling back to templates
CLUB_RECENT_TEMPLATES: int = 16
AMBIENT_GAP_S: int = 12 * 3600  # game seconds of silence before backfilling one ambient line
AMBIENT_MAX_CONSECUTIVE_AI: int = 2  # stop posting ambient lines if last N user messages are already AI
RECRUIT_GREET_COOLDOWN_S: int = 12 * 3600  # at most one AI recruit greeting per club per 12 game hours
DONATION_CHAT_CHANCE: float = 0.20
DONATION_CHAT_COOLDOWN_S: int = 3600  # at most one AI donation remark per club per game hour

_CHATTINESS: dict[Archetype, float] = {
    "leader": 0.65,
    "veteran": 0.50,
    "casual": 0.78,
    "newbie": 0.62,
    "lurker": 0.08,
}
_TONES: tuple[Tone, ...] = ("warm", "brief", "playful", "tactical")

# Per-process runtime state (real-time cooldowns, sliding-window counters & bounded caches)
_LAST_SPOKE: dict[tuple[str, str], float] = {}  # (club_id, player_id) -> monotonic seconds
_LAST_CLUB_REPLY: dict[str, float] = {}  # club_id -> monotonic seconds of last scheduled reply round
_CLUB_MSG_TIMES: dict[str, list[float]] = {}  # club_id -> monotonic timestamps within CLUB_RATE_WINDOW_S
_RECENT_LINES: dict[str, list[str]] = {}  # club_id -> recent template keys
_TASKS: set[asyncio.Task[None]] = set()
_UNIT_NAME_CACHE: dict[int, tuple[dict[int, str], list[tuple[str, int, str]]]] = {}


@dataclass(frozen=True)
class Persona:
    player_id: str
    username: str
    archetype: Archetype
    chattiness: float
    tone: Tone
    favorite_units: tuple[str, ...]
    favorite_unit_ids: tuple[int, ...]


@dataclass(frozen=True)
class ChatContext:
    event: Literal["reply", "human_joined", "ai_recruited", "donation", "ambient"]
    club_id: str
    club_name: str
    intent: str = "general"
    speaker_name: str = ""
    player_message: str = ""
    mentioned_hero: str = ""
    mentioned_unit_id: int = 0


class ChatBackend(Protocol):
    async def generate(self, persona: Persona, ctx: ChatContext) -> str | None:
        """Return a short English chat line for `persona` in `ctx`, or None to fall back to templates."""


_BACKEND: ChatBackend | None = None
_RNG: random.Random = random.Random()


def set_backend(backend: ChatBackend | None) -> None:
    """Install a custom ChatBackend; None restores the built-in template backend."""
    global _BACKEND
    _BACKEND = backend


def set_rng(rng: random.Random | None) -> None:
    """Inject a deterministic Random instance (for tests); None restores a fresh default RNG."""
    global _RNG
    _RNG = random.Random() if rng is None else rng


async def drain_tasks() -> None:
    """Await all currently scheduled background AI chat tasks (tests)."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)


def reset_runtime_state() -> None:
    """Clear in-memory cooldowns and recent-line history (tests)."""
    _LAST_SPOKE.clear()
    _LAST_CLUB_REPLY.clear()
    _CLUB_MSG_TIMES.clear()
    _RECENT_LINES.clear()


def _within_club_budget(club_id: str, now_mono: float | None = None) -> bool:
    """True if `club_id` has not hit CLUB_MAX_MSGS_PER_WINDOW in the last CLUB_RATE_WINDOW_S."""
    t = time.monotonic() if now_mono is None else now_mono
    cutoff = t - CLUB_RATE_WINDOW_S
    times = [x for x in _CLUB_MSG_TIMES.get(club_id, ()) if x >= cutoff]
    if times:
        _CLUB_MSG_TIMES[club_id] = times
    else:
        _CLUB_MSG_TIMES.pop(club_id, None)
    return len(times) < CLUB_MAX_MSGS_PER_WINDOW


def _record_club_msg(club_id: str, now_mono: float | None = None) -> None:
    t = time.monotonic() if now_mono is None else now_mono
    cutoff = t - CLUB_RATE_WINDOW_S
    times = [x for x in _CLUB_MSG_TIMES.get(club_id, ()) if x >= cutoff]
    times.append(t)
    _CLUB_MSG_TIMES[club_id] = times
    # Prune stale per-member entries occasionally so memory stays bounded
    if len(_LAST_SPOKE) > 512:
        stale_cutoff = t - MEMBER_COOLDOWN_S * 2
        for k in [k for k, v in _LAST_SPOKE.items() if v < stale_cutoff]:
            _LAST_SPOKE.pop(k, None)


# =====================================================================================
# Unit name index (English) & Persona derivation
# =====================================================================================


def _unit_names(game: Game) -> tuple[dict[int, str], list[tuple[str, int, str]]]:
    """Return (unit_id -> English display name, sorted list of (lower_name, unit_id, display_name) longest-first)."""
    gd = game.gamedata
    hit = _UNIT_NAME_CACHE.get(id(gd))
    if hit is not None:
        return hit
    from arcane_server.game import playable_units

    en = loc_text.english(game)
    by_id: dict[int, str] = {}
    lookup: list[tuple[str, int, str]] = []
    for u in playable_units(gd):
        uid = int(u["id"])
        key = u.get("nameKey", "")
        name = (en.get(key) or "").strip()
        if not name or name == key:
            continue
        by_id[uid] = name
        low = name.lower()
        if len(low) >= 3:
            lookup.append((low, uid, name))
    lookup.sort(key=lambda item: -len(item[0]))
    hit = (by_id, lookup)
    _UNIT_NAME_CACHE[id(gd)] = hit
    return hit


def _seed_rng(*parts: object) -> random.Random:
    digest = hashlib.blake2b("|".join(str(p) for p in parts).encode(), digest_size=8).digest()
    return random.Random(int.from_bytes(digest, "big"))


def persona_for(game: Game, player_id: str, role: int = pb.MEMBER_ROLE) -> Persona:
    """Deterministic Persona for an AI player, grounded in its club role and top heroes."""
    from arcane_server.handlers import clubs

    p = clubs.member_player(game, player_id)
    username = p.username if p is not None else player_id
    level = int(p.level) if p is not None else 40
    rng = _seed_rng("persona", player_id)

    if role == pb.LEADER_ROLE:
        archetype: Archetype = "leader"
    elif role == pb.CO_LEADER_ROLE:
        archetype = rng.choice(("leader", "veteran"))
    elif level >= 60:
        archetype = rng.choices(("veteran", "casual", "lurker"), weights=(5, 3, 2))[0]
    elif level < 30:
        archetype = rng.choices(("newbie", "casual", "lurker"), weights=(5, 3, 2))[0]
    else:
        archetype = rng.choices(("casual", "veteran", "newbie", "lurker"), weights=(4, 3, 2, 2))[0]

    base = _CHATTINESS[archetype]
    chattiness = max(0.05, min(0.95, round(base + rng.uniform(-0.12, 0.12), 2)))
    tone = "tactical" if archetype == "veteran" and rng.random() < 0.5 else rng.choice(_TONES)

    fav_ids: list[int] = []
    fav_names: list[str] = []
    if p is not None and p.unit_inventory:
        by_id, _ = _unit_names(game)
        top = sorted(p.unit_inventory, key=lambda u: (-u.power_rating, -u.level, u.definition_id))
        for u in top:
            name = by_id.get(u.definition_id)
            if name and u.definition_id not in fav_ids:
                fav_ids.append(u.definition_id)
                fav_names.append(name)
                if len(fav_ids) >= 3:
                    break
    return Persona(
        player_id=player_id,
        username=username,
        archetype=archetype,
        chattiness=chattiness,
        tone=tone,
        favorite_units=tuple(fav_names),
        favorite_unit_ids=tuple(fav_ids),
    )


# =====================================================================================
# Lightweight English intent & hero detection
# =====================================================================================

_TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("raid", re.compile(r"\b(raid|raids|boss|ticket|tickets|tier|attempt|attempts)\b", re.I)),
    ("conquest", re.compile(r"\b(war|conquest|tower|towers|defend|defense|attack phase|register)\b", re.I)),
    ("donation", re.compile(r"\b(donate|donation|gear|energy|request|spare|shards|help me|need some)\b", re.I)),
    ("team_advice", re.compile(r"\b(team|squad|comp|meta|build|upgrade|who should|best|strong|spell|spells|gear up|farm)\b", re.I)),
    ("gacha", re.compile(r"\b(pull|pulled|chest|pack|packs|lucky|unlucky|rng|drop|drops|gems|summon|unlock|unlocked)\b", re.I)),
)

_SOCIAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("thanks", re.compile(r"\b(thanks|thank you|thx|ty|appreciate|gg|grats|congrats|nice one|awesome)\b", re.I)),
    ("greeting", re.compile(r"\b(hi|hello|hey|yo|sup|howdy|morning|evening|afternoon|welcome|anyone here|anyone on)\b", re.I)),
)


def detect_intent(game: Game, text: str) -> tuple[str, int, str]:
    """Return (intent, mentioned_unit_id, mentioned_hero_name) for an English player message.

    Specific gameplay topics and mentioned heroes take precedence over generic greetings/thanks so a message
    like "Hey everyone ready for raid" is handled as `raid`, not `greeting`.
    """
    low = text.lower()
    mentioned_uid = 0
    mentioned_name = ""
    _, lookup = _unit_names(game)
    for low_name, uid, display in lookup:
        if re.search(rf"(?<!\w){re.escape(low_name)}(?!\w)", low):
            mentioned_uid, mentioned_name = uid, display
            break
    for intent, pat in _TOPIC_PATTERNS:
        if pat.search(text):
            return intent, mentioned_uid, mentioned_name
    if mentioned_uid:
        return "hero_talk", mentioned_uid, mentioned_name
    for intent, pat in _SOCIAL_PATTERNS:
        if pat.search(text):
            return intent, mentioned_uid, mentioned_name
    return "general", 0, ""


# =====================================================================================
# Built-in English TemplateChatBackend (100% offline, 0 extra RAM)
# =====================================================================================

_TEMPLATES: dict[str, list[str]] = {
    "greeting": [
        "Hey {speaker}! Good to see you on.",
        "Heya {speaker}, how's the grind going today?",
        "Yo {speaker}! Ready for some battles?",
        "Welcome back, {speaker}!",
        "Hi {speaker}! Just finished my dailies.",
        "Hey! Anyone farming gear today?",
    ],
    "greeting:leader": [
        "Hey {speaker}! Glad you're here—don't forget your club dailies!",
        "Welcome on, {speaker}! Let us know if you need gear requests filled.",
    ],
    "thanks": [
        "Anytime, {speaker}!",
        "No problem at all!",
        "Happy to help—that's what clubs are for.",
        "GG! Keep it up!",
        "You got it, {speaker}!",
    ],
    "donation": [
        "Just checked the requests tab—I'll toss some gear your way!",
        "Put your request up, {speaker}, I've got spare pieces.",
        "Don't forget to hit the energy support button too, we'll fill it.",
        "I'll donate as soon as my cooldown resets!",
        "Always happy to share gear, keep the requests coming.",
    ],
    "raid": [
        "Let's push this raid tier! Every bit of damage counts.",
        "Make sure to save your strongest squad for the boss phase.",
        "I've been building {my_hero} just for raid damage lately.",
        "Remember to use all your raid attempts before the refresh!",
        "Once we build up more tickets we can launch the next tier.",
    ],
    "raid:leader": [
        "Good call—everyone get your raid hits in when you can!",
        "Keep earning those daily raid tickets, team, we'll launch soon.",
    ],
    "conquest": [
        "Make sure your defense towers are set before attack phase!",
        "Let's focus one tower at a time during Conquest.",
        "I put {my_hero} on defense—hopefully they hold the line.",
        "Conquest rewards are totally worth registering for.",
        "Good luck on your attacks, {speaker}!",
    ],
    "conquest:leader": [
        "Everyone remember to register for Club Conquest and place defenses!",
        "Let's coordinate attacks on the weakest tower first.",
    ],
    "team_advice": [
        "I've been having great results running {my_hero} as my core.",
        "Focus on gearing one main squad first—spreading resources too thin slows you down.",
        "Speed and turn-meter control win a lot of matches in this game.",
        "If you're stuck, check your spells too—upgrading spells makes a huge difference.",
        "{my_hero} has been carrying my PvP and campaign runs lately.",
    ],
    "team_advice:veteran": [
        "Prioritize gear tier over raw level—gear unlocks way more stats and abilities.",
        "Pairing {my_hero} with a solid tank and speed spell is super reliable.",
    ],
    "team_advice:newbie": [
        "I'm still figuring out comps myself, mostly just pouring everything into {my_hero}!",
        "Honestly I just use my highest-star heroes and hope for the best lol.",
    ],
    "gacha": [
        "RNG is brutal sometimes, hang in there {speaker}!",
        "Nice! Hope your next drop is even better.",
        "I've been saving gems all week waiting for a good pack.",
        "Classic drop rates—at least club donations help fill the gaps.",
        "Sending good luck your way for the next pull!",
    ],
    "hero_talk": [
        "Oh nice, {hero} is awesome! Are you gearing them up?",
        "{hero} hits so hard once you get their gear tier up.",
        "I've been thinking about working on {hero} right after {my_hero}.",
        "Facing {hero} in Tournament is always stressful lol.",
        "{hero} is definitely worth investing in!",
    ],
    "hero_talk:owns": [
        "I actually run {hero} on my main squad—super fun to play!",
        "{hero} is one of my favorites too, carried me through so many stages.",
        "Big fan of {hero}! Once you level their abilities they really shine.",
    ],
    "general": [
        "Haha fair point, {speaker}.",
        "Just knocking out my daily quests right now.",
        "Same here—trying to push {my_hero} to the next gear tier today.",
        "Feels good to have an active club chat!",
        "Anyone doing PvP Tournament matches today?",
        "Let me know if you want to try a friendly brawl later, {speaker}!",
    ],
    "human_joined": [
        "Welcome to {club}, {speaker}! Glad to have you with us.",
        "Hey {speaker}, welcome aboard! Feel free to post gear requests anytime.",
        "Welcome {speaker}! Great to have another active player in {club}.",
    ],
    "ai_recruited": [
        "Hey everyone! Saw {club} was recruiting and jumped right in.",
        "Hi all! Happy to join {club}—let's build this place up!",
        "Hello! Just joined {club}, excited to raid and trade gear with everyone.",
        "Hey team! Thanks for having me in {club}.",
    ],
    "donation_remark": [
        "Just sent some gear over, {speaker}!",
        "Got your request covered!",
        "Happy to help out, {speaker}!",
        "Filled your club support—go crush those battles!",
    ],
    "ambient": [
        "Finally got {my_hero} upgraded—ready for the next raid!",
        "Don't forget to grab your free energy and daily quests today, everyone.",
        "Tournament matchmaking was spicy today, barely held my rank.",
        "Anyone else farming gear pieces all morning?",
        "Put up a gear request if you need anything, I've got spares.",
        "Testing out a new squad with {my_hero}, feeling pretty solid so far.",
    ],
}


class TemplateChatBackend:
    """Zero-RAM, 100% offline English chat generator with per-club deduplication."""

    def render(self, persona: Persona, ctx: ChatContext, rng: random.Random | None = None) -> str | None:
        pool: list[str] = []
        if ctx.event == "reply":
            if ctx.intent == "hero_talk" and ctx.mentioned_unit_id in persona.favorite_unit_ids:
                pool.extend(_TEMPLATES.get("hero_talk:owns", ()))
            pool.extend(_TEMPLATES.get(f"{ctx.intent}:{persona.archetype}", ()))
            pool.extend(_TEMPLATES.get(ctx.intent, ()))
            if not pool:
                pool.extend(_TEMPLATES["general"])
        elif ctx.event == "human_joined":
            pool.extend(_TEMPLATES["human_joined"])
        elif ctx.event == "ai_recruited":
            pool.extend(_TEMPLATES["ai_recruited"])
        elif ctx.event == "donation":
            pool.extend(_TEMPLATES["donation_remark"])
        elif ctx.event == "ambient":
            pool.extend(_TEMPLATES["ambient"])
        if not pool:
            return None

        recent = _RECENT_LINES.setdefault(ctx.club_id, [])
        fresh = [line for line in pool if line not in recent] or pool
        my_hero = persona.favorite_units[0] if persona.favorite_units else "my main squad"
        chosen = (_RNG if rng is None else rng).choice(fresh)
        recent.append(chosen)
        if len(recent) > CLUB_RECENT_TEMPLATES:
            del recent[:-CLUB_RECENT_TEMPLATES]
        return chosen.format(
            speaker=ctx.speaker_name or "there",
            club=ctx.club_name or "the club",
            hero=ctx.mentioned_hero or my_hero,
            my_hero=my_hero,
        )

    async def generate(self, persona: Persona, ctx: ChatContext) -> str | None:
        return self.render(persona, ctx)


_DEFAULT_BACKEND = TemplateChatBackend()


async def _generate_line(persona: Persona, ctx: ChatContext) -> str | None:
    if _BACKEND is not None:
        try:
            text = await asyncio.wait_for(_BACKEND.generate(persona, ctx), timeout=BACKEND_TIMEOUT_S)
            if text and text.strip():
                return text.strip()[:240]
        except Exception:
            log.exception("ai_social: custom backend failed or timed out; falling back to templates")
    return await _DEFAULT_BACKEND.generate(persona, ctx)


# =====================================================================================
# Posting & speaker selection
# =====================================================================================


def _enabled(game: Game) -> bool:
    t = game.settings.toggles
    return bool(t.ai_chat and t.server_played_club_members)


def _build_ai_message(game: Game, club_id: str, player_id: str, text: str, ts: int) -> pb.ChatMessage | None:
    from arcane_server.game import shown_avatar
    from arcane_server.handlers import clubs

    p = clubs.member_player(game, player_id)
    if p is None:
        return None
    return pb.ChatMessage(
        message_type=pb.USER_CHAT_MESSAGE,
        message=text,
        channel_type=pb.CLUB_CHANNEL,
        channel_name=club_id,
        player_id=p.id,
        player_username=p.username,
        avatar_id=shown_avatar(p),
        profile_frame_id=p.profile_frame_id,
        timestamp=ts,
        message_id=str(uuid.uuid4()),
    )


def post_ai_message(game: Game, club_id: str, player_id: str, text: str, ts: int | None = None,
                    push: bool = True) -> pb.ChatMessage | None:
    """Persist an AI club chat message and optionally push it live to online human clubmates."""
    from arcane_server.handlers import clubs

    msg = _build_ai_message(game, club_id, player_id, text, clubs.now_s() if ts is None else ts)
    if msg is None:
        return None
    clubs.add_chat_message(game, club_id, msg)
    now_mono = time.monotonic()
    _LAST_SPOKE[(club_id, player_id)] = now_mono
    if push:
        _record_club_msg(club_id, now_mono)
        dm = clubs._chat_dynamic(msg)
        for m in clubs.club_members(game, club_id):
            if not clubs._is_ai(game, m.public_id) and game.is_online(m.public_id):
                game.push_soon(m.public_id, [dm])
    return msg


def _ai_members(game: Game, club_id: str) -> list[tuple[str, int]]:
    from arcane_server.handlers import clubs

    return [(m.public_id, m.role) for m in clubs.club_members(game, club_id) if clubs._is_ai(game, m.public_id)]


def _pick_responders(game: Game, club_id: str, intent: str, mentioned_uid: int,
                     max_count: int = 2) -> list[Persona]:
    now_mono = time.monotonic()
    eligible = [(pid, role) for pid, role in _ai_members(game, club_id)
                if not (_LAST_SPOKE.get((club_id, pid), 0.0)
                        and now_mono - _LAST_SPOKE[(club_id, pid)] < MEMBER_COOLDOWN_S)]
    if not eligible:
        return []
    if len(eligible) > MAX_CANDIDATES_SCANNED:
        eligible = _RNG.sample(eligible, MAX_CANDIDATES_SCANNED)
    candidates: list[tuple[Persona, float]] = []
    for pid, role in eligible:
        persona = persona_for(game, pid, role)
        weight = persona.chattiness
        if mentioned_uid and mentioned_uid in persona.favorite_unit_ids:
            weight += 1.2
        if intent in ("raid", "conquest") and persona.archetype == "leader":
            weight += 0.6
        if intent == "team_advice" and persona.archetype == "veteran":
            weight += 0.5
        candidates.append((persona, weight))
    if not candidates:
        return []
    count = 1
    if max_count >= 2 and len(candidates) >= 3 and intent in ("greeting", "raid", "conquest", "general"):
        if _RNG.random() < SECOND_REPLY_CHANCE:
            count = 2
    picked: list[Persona] = []
    remaining = list(candidates)
    for _ in range(min(count, len(remaining))):
        total = sum(w for _, w in remaining)
        r = _RNG.uniform(0, total)
        acc = 0.0
        idx = 0
        for i, (_, w) in enumerate(remaining):
            acc += w
            if acc >= r:
                idx = i
                break
        picked.append(remaining.pop(idx)[0])
    return picked


def _spawn(coro) -> bool:
    if len(_TASKS) >= MAX_PENDING_TASKS:
        coro.close()
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return False
    task: asyncio.Task[None] = loop.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return True


# =====================================================================================
# Public hooks (called from handlers/clubs.py)
# =====================================================================================


def on_player_chat(session: Session, msg: pb.ChatMessage) -> None:
    """Schedule 1-2 AI clubmates to reply when a human posts in club chat (subject to rate limits)."""
    game = session.game
    if not _enabled(game) or msg.channel_type != pb.CLUB_CHANNEL:
        return
    from arcane_server.handlers import clubs

    club_id = msg.channel_name
    if not club_id:
        return
    now_mono = time.monotonic()
    last_round = _LAST_CLUB_REPLY.get(club_id, 0.0)
    if last_round and now_mono - last_round < CLUB_REPLY_COOLDOWN_S:
        return
    if not _within_club_budget(club_id, now_mono):
        return
    club = clubs.load_club(game, club_id)
    if club is None:
        return
    intent, uid, hero = detect_intent(game, msg.message)
    responders = _pick_responders(game, club_id, intent, uid)
    if not responders:
        return
    ctx = ChatContext(
        event="reply",
        club_id=club_id,
        club_name=club.name,
        intent=intent,
        speaker_name=session.player.username,
        player_message=msg.message,
        mentioned_hero=hero,
        mentioned_unit_id=uid,
    )

    async def _run() -> None:
        lo, hi = REPLY_DELAY_RANGE
        for i, persona in enumerate(responders):
            delay = _RNG.uniform(lo, hi) if i == 0 else _RNG.uniform(*SECOND_REPLY_DELAY_RANGE)
            if delay > 0:
                await asyncio.sleep(delay)
            if not _within_club_budget(club_id):
                break
            # Re-verify the AI is still in the club (could have been kicked meanwhile)
            if not any(m.public_id == persona.player_id for m in clubs.club_members(game, club_id)):
                continue
            line = await _generate_line(persona, ctx)
            if line:
                post_ai_message(game, club_id, persona.player_id, line)

    if _spawn(_run()):
        _LAST_CLUB_REPLY[club_id] = now_mono


def _post_event_line(game: Game, persona: Persona, ctx: ChatContext, ts: int, *, delay: bool = False) -> None:
    """Unified posting path for event-triggered AI lines: routes through `_generate_line` (so custom
    ChatBackends work for every event) when an event loop is running, or renders synchronously otherwise."""
    async def _run() -> None:
        if delay:
            lo, hi = REPLY_DELAY_RANGE
            if hi > 0:
                await asyncio.sleep(_RNG.uniform(lo, hi))
        if not _within_club_budget(ctx.club_id):
            return
        line = await _generate_line(persona, ctx)
        if line:
            post_ai_message(game, ctx.club_id, persona.player_id, line, ts=ts if not delay else None)

    if _BACKEND is None and not delay:
        line = _DEFAULT_BACKEND.render(persona, ctx)
        if line:
            post_ai_message(game, ctx.club_id, persona.player_id, line, ts=ts)
        return
    if not _spawn(_run()) and not delay:
        line = _DEFAULT_BACKEND.render(persona, ctx)
        if line:
            post_ai_message(game, ctx.club_id, persona.player_id, line, ts=ts)


def on_human_joined(game: Game, club: pb.Club, human: pb.Player, now: int) -> None:
    """One AI member (preferring an officer) welcomes a human who joined the club."""
    if not _enabled(game) or not _within_club_budget(club.id):
        return
    members = _ai_members(game, club.id)
    if not members:
        return
    officers = [(pid, role) for pid, role in members if role in (pb.LEADER_ROLE, pb.CO_LEADER_ROLE)]
    pid, role = _RNG.choice(officers or members)
    persona = persona_for(game, pid, role)
    ctx = ChatContext(event="human_joined", club_id=club.id, club_name=club.name, speaker_name=human.username)
    _post_event_line(game, persona, ctx, now, delay=True)


def on_ai_recruited(game: Game, club: pb.Club, recruited_ids: list[str], now: int) -> None:
    """When free-agent AI members join a human's club, at most one says hello (rate-limited)."""
    if not _enabled(game) or not recruited_ids or not _within_club_budget(club.id):
        return
    from arcane_server.handlers import clubs

    last = int(clubs.kv_get_json(game, club.id, "ai_recruit_greet_at", 0))
    if last and now - last < RECRUIT_GREET_COOLDOWN_S:
        return
    pid = recruited_ids[0]
    persona = persona_for(game, pid, pb.MEMBER_ROLE)
    ctx = ChatContext(event="ai_recruited", club_id=club.id, club_name=club.name)
    clubs.kv_put_json(game, club.id, "ai_recruit_greet_at", now)
    _post_event_line(game, persona, ctx, now)


def on_ai_donated(game: Game, club: pb.Club, donor_id: str, recipient_name: str, now: int) -> None:
    """Occasionally drop a brief friendly line when an AI fulfils a human's donation or support request."""
    if not _enabled(game) or not _within_club_budget(club.id):
        return
    from arcane_server.handlers import clubs

    last = int(clubs.kv_get_json(game, club.id, "ai_donation_chat_at", 0))
    if last and now - last < DONATION_CHAT_COOLDOWN_S:
        return
    if _RNG.random() > DONATION_CHAT_CHANCE:
        return
    clubs.kv_put_json(game, club.id, "ai_donation_chat_at", now)
    persona = persona_for(game, donor_id, pb.MEMBER_ROLE)
    ctx = ChatContext(event="donation", club_id=club.id, club_name=club.name, speaker_name=recipient_name)
    _post_event_line(game, persona, ctx, now)


def maybe_ambient_chat(game: Game, club: pb.Club, now: int) -> None:
    """If a club with humans and AI has been quiet for AMBIENT_GAP_S, backfill 1 past ambient line,
    stopping once the last AMBIENT_MAX_CONSECUTIVE_AI chat lines are already from AI."""
    if not _enabled(game):
        return
    from arcane_server.handlers import clubs

    if not clubs.has_humans(game, club.id):
        return
    members = _ai_members(game, club.id)
    if not members:
        return
    history = clubs._decode_chat(clubs.kv_get(game, club.id, clubs._chat_key()) or b"")
    recent_user = [m for m in history if m.message_type == pb.USER_CHAT_MESSAGE][-AMBIENT_MAX_CONSECUTIVE_AI:]
    if len(recent_user) >= AMBIENT_MAX_CONSECUTIVE_AI and all(clubs._is_ai(game, m.player_id) for m in recent_user):
        return
    last_ts = max((m.timestamp for m in history), default=0)
    last_ambient = int(clubs.kv_get_json(game, club.id, "ai_ambient_at", 0))
    if now - max(last_ts, last_ambient) < AMBIENT_GAP_S:
        return
    rng = clubs._rng(club.id, "ambient", now // AMBIENT_GAP_S)
    pid, role = rng.choice(members)
    persona = persona_for(game, pid, role)
    ctx = ChatContext(event="ambient", club_id=club.id, club_name=club.name)
    text = _DEFAULT_BACKEND.render(persona, ctx, rng=rng)
    if not text:
        return
    back_ts = max(last_ts + 60, now - rng.randint(600, 5400))
    post_ai_message(game, club.id, pid, text, ts=back_ts, push=False)
    clubs.kv_put_json(game, club.id, "ai_ambient_at", now)
