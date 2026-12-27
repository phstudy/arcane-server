"""A simulated player over weeks of game time: what a player does on every visit, and what must hold on each of them.

The bugs players reported were states that need days to come about (a payout time passed while away, a calendar claimed
to its end before the month was), which a test of one request never reaches. `LongPlay` opens the app (a new server on
the same database: the offline app's server stops with it), does a daily round through the client's own requests, and
keeps its own books of what the player is owed. A difference is a `Problem`; a run collects them all, so one run shows
everything that is wrong, with the game date it happened on.

The books are kept from the rules, never from the server's answer:
- login calendar: one claim per game day visited, from 1 at every new game month; with nothing claimable HOME does not
  open it (client_model.home_opens_daily_login);
- tournament: one mail per payout hour passed since the last visit, at most kothNumAggregatePayouts;
- Club Conquest: one chest for every war registered for that is over, none without, however many wars later it is
  opened; wars start Monday and Thursday;
- events and Summoner Challenges: a tier won today leaves one attempt less until the daily reset or the event's next
  run, its stars stay for the whole run, and the window shown does not move while it runs;
- towers: the floors climbed are still climbed at the next visit, a tower event starts over only with its next run;
- daily quests: a full set without progress every game day, what was done claimable once;
- inbox: what is attached can be claimed once;
- every request of the round is answered OK, nothing logs an error, no stored count is negative, and every countdown
  shown lies ahead.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta

import time_machine
from client_model import home_opens_daily_login, koth_day_ended
from conftest import GameClient, fielded_squad, tower_squad
from google.protobuf.message import Message

from arcane_server import account_picker, accounts, clock, scenarios
from arcane_server.app import GAME, create_app
from arcane_server.handlers import inbox_store
from arcane_server.handlers.events import STANDARD_TOWER_ID, TRIAL_GROUPS
from arcane_server.inventory import grant_item
from arcane_server.proto import serverproto_pb2 as pb

DAY = 86400
PAYOUT_HOUR = 21  # never changed in Time Settings: 9 pm local (gamedata kothLocalDayEndTimeSeconds); UTC here
SPELL_LEVEL = 7
PAYOUTS_KEPT = 3  # gamedata kothNumAggregatePayouts
KOTH_MAIL = "KOTH_INBOXMESSAGE_SHARED_SUBJECT"
# the sections the client asks HOME for (HomeRequest fields whose requests are empty)
HOME = ("home_daily_events", "home_scheduled_events", "home_tower_status", "home_club_dungeon_status",
        "home_club_donations", "home_store", "home_inbox", "home_player_activity", "home_koth", "home_club_war",
        "home_pvp", "home_friends", "home_battle_select", "home_raid_statuses_request", "home_quest_status_request")


@dataclasses.dataclass(frozen=True)
class Problem:
    when: str  # game date and time
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.when} [{self.rule}] {self.detail}"


class _Errors(logging.Handler):
    def __init__(self, play: "LongPlay"):
        super().__init__(logging.ERROR)
        self.play = play

    def emit(self, record: logging.LogRecord) -> None:
        self.play.problem("error log", record.getMessage()[:300])


class LongPlay:
    """One player's life. Use as `async with LongPlay(aiohttp_client, settings, ...) as play: await play.days(...)`."""

    def __init__(self, aiohttp_client, settings, *, epoch: datetime, speed: int = 1, level: int = 90,
                 restart_every: int = 5):
        toggles = dataclasses.replace(settings.toggles, game_speed=speed)
        self.settings = dataclasses.replace(settings, game_epoch=int(epoch.timestamp()), toggles=toggles)
        self.http, self.speed, self.level, self.restart_every = aiohttp_client, speed, level, restart_every
        self.problems: list[Problem] = []
        self.seen: Counter[str] = Counter()  # what the run went through: a run that never got a reward proves nothing
        self.anon_id = "long-play"
        self.c: GameClient | None = None
        # the books
        self.claimed_on: set[tuple[int, int, int]] = set()  # game dates with a calendar claim
        self.month_claims = 0
        self.month: tuple[int, int] | None = None
        self.last_payout_visit: datetime | None = None
        self.registered: set[str] = set()  # war ids
        self.chests: set[str] = set()  # war ids whose chest was opened
        self.war_starts: set[int] = set()  # game times
        self.wins: Counter[tuple] = Counter()  # (event, its run, game day) -> battles won
        self.won: set[tuple] = set()  # (event, its run) with a tier won
        self.windows: dict[int, tuple[int, int]] = {}  # event or tower event -> the window last shown (game time)
        self.floors: Counter[tuple] = Counter()  # (tower, map, its run) -> floors climbed
        self.completed: Counter[tuple] = Counter()  # the same -> times its top was reached
        self.quest_day: tuple | None = None
        self.quests_claimed: set[int] = set()  # today
        self.opens_chests = True  # False: leaves the chests of won wars for later

    async def __aenter__(self) -> "LongPlay":
        self._time = time_machine.travel(datetime.now(UTC).replace(microsecond=0), tick=False)
        self._clock = self._time.start()
        self._errors = _Errors(self)
        logging.getLogger("arcane_server").addHandler(self._errors)
        return self

    async def __aexit__(self, *exc) -> None:
        logging.getLogger("arcane_server").removeHandler(self._errors)
        await self.close()
        self._time.stop()

    # --- time ---

    def now(self) -> datetime:
        """The game calendar, in the player's timezone (tests: UTC)."""
        return datetime.fromtimestamp(clock.now(), UTC)

    @property
    def today(self) -> tuple[int, int, int]:
        t = self.now()
        return t.year, t.month, t.day

    def wait(self, game: timedelta) -> None:
        """`game` time passes (real time / speed)."""
        self._clock.shift(-(-int(game.total_seconds()) // self.speed))

    # --- plumbing ---

    def problem(self, rule: str, detail: str) -> None:
        self.problems.append(Problem(self.now().strftime("%Y-%m-%d %H:%M"), rule, detail))

    def expect(self, ok: bool, rule: str, detail: str) -> bool:
        if not ok:
            self.problem(rule, detail)
        return ok

    async def ask[M: Message](self, rpc: str, req: Message, response: type[M]) -> M:
        """A request of the round: a refusal is a problem, and the round goes on with an empty answer."""
        res = await self.c.call_raw(rpc, req)
        if not self.expect(res.response_code == pb.OK, "refused", f"{rpc}: {res.response_code} {res.error_message}"):
            return response()
        return response.FromString(res.payload)

    @property
    def game(self):
        return self.c.http.app[GAME]

    @property
    def stored(self) -> pb.Player:
        return self.game.player(self.c.public_id)

    async def player(self) -> pb.Player:
        return (await self.ask("player", pb.PlayerRequest(), pb.PlayerResponse)).player

    # --- the app ---

    async def open(self) -> None:
        """The app opened: on a new server when the last one stopped (`restart_every` visits: starting one takes about
        half of a visit's time), else logged in again on the running one."""
        first = self.c is None
        running = not first and not self.c.http.server.closed
        server = self.c.http if running else await self.http(create_app(self.settings))
        self.c = await GameClient(server, self.anon_id).login()
        if first:
            scenarios.apply(self.game, self.c.public_id, f"player-level:level={self.level}")
            scenarios._club(self.game, self.stored)
            for sp in self.stored.spell_inventory:  # some events ask for a spell at a level
                sp.level = max(sp.level, SPELL_LEVEL)
            self.game.save(self.c.public_id)

    async def close(self, stop: bool = True) -> None:
        if self.c is not None and self.c.ws is not None:
            await self.c.ws.close()
            if stop:
                await self.c.http.close()

    async def set_speed(self, speed: int) -> None:
        """The game speed changed in the setup screen: the server starts again at the new one."""
        await self.close()
        self.speed = speed
        self.settings = dataclasses.replace(
            self.settings, toggles=dataclasses.replace(self.settings.toggles, game_speed=speed))

    async def reinstall(self, db_path) -> None:
        """Export, a new install (whose game calendar starts at the epoch again), import."""
        await self.open()
        name, raw = account_picker.export(self.game, self.c.public_id)
        await self.close()
        self.settings = dataclasses.replace(self.settings, db_path=db_path)
        server = await self.http(create_app(self.settings))
        self.c = await GameClient(server, self.anon_id).login()  # the new install's own account
        await self.c.ws.close()
        account_picker.import_file(self.game, name, raw)
        self.c = GameClient(server, self.anon_id)
        accounts.bind_device(self.game.db, json.loads(raw)["player"]["id"], self.anon_id)
        await self.c.login()
        await self.close()
        # the books that follow the calendar start again with it; what was claimed this month stays claimed
        self.claimed_on.clear()
        self.month = None
        self.last_payout_visit = None
        self.registered.clear()
        self.chests.clear()
        self.war_starts.clear()
        self.windows.clear()  # another calendar: other windows, and run keys that meant another run
        self.wins.clear()
        self.won.clear()
        self.floors.clear()
        self.completed.clear()
        self.quest_day = None

    # --- a visit ---

    async def visit(self) -> None:
        await self.open()
        await self.home()
        await self.new_quests()
        await self.calendar()
        await self.tournament()
        await self.club_war()
        await self.events()
        await self.towers()
        await self.claim_quests()
        await self.inbox()
        await self.screens()
        await self.home()
        self.books()
        self.seen["visits"] += 1
        await self.close(stop=self.seen["visits"] % self.restart_every == 0)

    async def days(self, n: int, every: timedelta = timedelta(days=1)) -> None:
        """Visits `every` game time over `n` game days."""
        if self.c is None:
            await self.visit()
        end = self.now() + timedelta(days=n)
        while self.now() < end:
            self.wait(every)
            await self.visit()

    async def home(self) -> pb.HomeResponse:
        req = pb.HomeRequest()
        for f in HOME:
            getattr(req, f).SetInParent()
        return await self.ask("home", req, pb.HomeResponse)

    async def calendar(self) -> None:
        real, today = clock.real_now(), self.now().date()
        p = await self.player()
        month = (today.year, today.month)
        if month != self.month:
            # a new install keeps the days claimed of a month of the same number: only a month seen before resets
            self.month_claims = 0 if self.month is not None else p.daily_login_status.days_claimed_this_month
            self.month = month
        day = (today.year, today.month, today.day)
        left = self.month_claims < _month_days(today)
        shown = home_opens_daily_login(p, real)
        self.expect(p.daily_login_status.days_claimed_this_month == self.month_claims, "calendar",
                    f"shows {p.daily_login_status.days_claimed_this_month} days claimed, the player claimed "
                    f"{self.month_claims}")
        if day in self.claimed_on or not left:
            self.expect(not shown, "calendar popup", "opens on HOME with nothing left to claim today")
            return
        self.expect(shown, "calendar popup", "does not open with today's reward unclaimed")
        await self.ask("claim_daily_login", pb.ClaimDailyLoginRequest(), pb.ClaimDailyLoginResponse)
        self.claimed_on.add(day)
        self.month_claims += 1
        self.seen["calendar claims"] += 1
        self.expect(not home_opens_daily_login(await self.player(), real), "calendar popup",
                    "opens on HOME again right after the claim")

    async def tournament(self) -> None:
        """The client asks for the payout when the time it was given has passed, and only then."""
        before = await self.koth_mails()
        now = self.now()
        if koth_day_ended(await self.player(), clock.real_now()):
            await self.ask("koth_send_payout", pb.KothSendPayoutRequest(), pb.KothSendPayoutResponse)
        got = await self.koth_mails() - before
        if self.last_payout_visit is not None:
            due = min(PAYOUTS_KEPT, _payouts(self.last_payout_visit, now))
            self.expect(got == due, "tournament reward", f"{got} mails, {due} due since {self.last_payout_visit:%m-%d %H:%M}")
            self.seen["tournament rewards"] += got
        self.last_payout_visit = now
        ends = (await self.player()).koth_payout_timestamp
        self.expect(0 <= ends - clock.real_now() <= DAY // self.speed + 1, "countdown",
                    f"next tournament payout in {ends - clock.real_now()} s of real time")

    async def koth_mails(self) -> int:
        box = await self.ask("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        return sum(m.subject_key == KOTH_MAIL for m in box.messages)

    async def club_war(self) -> None:
        war = (await self.ask("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)).war
        home = (await self.ask("home", _home("home_club_war"), pb.HomeResponse)).home_club_war
        self.war_starts.add(clock.to_game(war.war_start_time))
        if home.current_phase == 0:
            self.expect(war.phase_end_time > clock.real_now(), "countdown", "Club Conquest registration ended already")
        await self.open_chests()
        if home.current_phase == 0 and self.c.public_id not in war.registered_player_ids:
            await self.ask("club_war_register_member", pb.ClubWarRegisterMemberRequest(), pb.ClubWarRegisterMemberResponse)
            self.registered.add(home.club_war_id)
            self.seen["wars registered"] += 1

    async def open_chests(self) -> None:
        """Every chest the rewards screen offers, one after another (it asks again each time it is opened)."""
        while self.opens_chests:
            rw = await self.ask("club_war_rewards", pb.ClubWarRewardsRequest(), pb.ClubWarRewardsResponse)
            home = (await self.ask("home", _home("home_club_war"), pb.HomeResponse)).home_club_war
            war = rw.war_telemetry_id
            owed = war in self.registered - self.chests
            self.expect(home.has_unclaimed_reward == owed, "war chest",
                        f"HOME says unclaimed {home.has_unclaimed_reward}, the rewards screen offers one: {owed}")
            if not owed:
                return
            chest = next((r for r in rw.club_war_rewards if not r.HasField("profile")), None)
            if not self.expect(rw.is_player_eligible and chest is not None, "war chest",
                               f"registered, but eligible {rw.is_player_eligible}, chest left {chest is not None}"):
                return
            req = pb.ClubWarOpenRewardRequest(id=chest.id)
            got = await self.ask("club_war_open_reward", req, pb.ClubWarOpenRewardResponse)
            self.expect(bool(got.inventory_delta.items), "war chest", "the chest was empty")
            again = await self.c.call_raw("club_war_open_reward", req)
            self.expect(again.response_code != pb.OK, "war chest", "opened twice")
            self.chests.add(war)
            self.seen["war chests"] += 1

    # --- daily quests ---

    async def new_quests(self) -> None:
        """The first look of a game day: every daily quest is there, none with progress of the day before."""
        if self.today == self.quest_day:
            return
        self.quest_day, self.quests_claimed = self.today, set()
        shown = {a.definition_id: a for a in (await self.player()).activities if a.type in inbox_store.DAILY_TYPES}
        missing = [q.kind for q in inbox_store.DAILY_QUESTS if q.id not in shown]
        self.expect(not missing, "daily quests", f"not handed out today: {missing}")
        calendar_done = self.month == self.today[:2] and self.month_claims >= _month_days(self.now().date())
        old = [a.name for a in shown.values() if a.current_value
               and not (calendar_done and a.name == "DAILY_COMPLETE_LOGIN_NAME")]  # nothing to collect: done from the start
        self.expect(not old, "daily quests", f"progress from before the reset: {old}")

    async def claim_quests(self) -> None:
        for a in (await self.player()).activities:
            if a.type != pb.DAILY_PLAYER_ACTIVITY or a.current_value < a.required_value:
                continue
            self.expect(a.definition_id not in self.quests_claimed, "daily quests", f"{a.name} is offered twice today")
            req = pb.ClaimActivityRequest(definition_id=a.definition_id)
            got = await self.ask("claim_activity", req, pb.ClaimActivityResponse)
            self.expect(bool(got.inventory_delta.items), "daily quests", f"{a.name} paid nothing")
            again = await self.c.call_raw("claim_activity", req)
            self.expect(again.response_code != pb.OK, "daily quests", f"{a.name} was claimed twice")
            self.quests_claimed.add(a.definition_id)
            self.seen["daily quests"] += 1
        done = {q.id for q in inbox_store.DAILY_QUESTS if q.kind in ("daily_login", "daily_event_battle", "tower_battle")}
        self.expect(done <= self.quests_claimed, "daily quests", f"done today but not claimable: {done - self.quests_claimed}")

    # --- events and towers ---

    def window(self, what: str, content_id: int, begin: int, end: int) -> tuple[int, int]:
        """The window shown (real times), in game time: running now, and unmoved while it runs."""
        now, w = clock.now(), (clock.to_game(begin), clock.to_game(end))
        self.expect(w[0] <= now <= w[1] + self.speed, "event window", f"{what} {content_id} is shown outside its window")
        old = self.windows.get(content_id)
        if old is not None and now <= old[1]:  # (a real second is `speed` game seconds)
            self.expect(all(abs(a - b) <= 7 for a, b in zip(old, w)), "event window",
                        f"{what} {content_id} moved while it ran: {old} -> {w}")
            return old  # the run's key stays the same across a speed change's rounding
        self.windows[content_id] = w
        return w

    async def events(self) -> None:
        """One battle in a Summoner Challenge and in two events, the least played first."""
        daily = (await self.ask("get_daily_events", pb.GetDailyEventsRequest(), pb.GetDailyEventsResponse)).daily_events
        served = (await self.ask("get_scheduled_events", pb.GetScheduledEventsRequest(),
                                 pb.GetScheduledEventsResponse)).scheduled_events
        self.expect(bool(daily) and bool(served), "event window", f"{len(daily)} challenges, {len(served)} events run")
        real = clock.real_now()
        daily = [e for e in daily if e.begin_timestamp <= real <= e.end_timestamp]  # the list also shows later days'
        self.expect(bool(daily), "event window", "no Summoner Challenge is open")
        for e in [*daily, *served]:
            if not e.is_permanent:
                self.window("event", e.content_id, e.begin_timestamp, e.end_timestamp)
        played = Counter(k[0] for k in self.wins.elements())
        for e in [*sorted(daily, key=lambda e: played[e.content_id])[:1],
                  *sorted(served, key=lambda e: played[e.content_id])[:2]]:
            await self.fight(e)

    async def fight(self, e: pb.Event) -> None:
        cid = e.content_id
        run = (cid, self.windows.get(cid, (0, 0))[0])
        today = (*run, self.today)
        status = (await self.ask("get_event_status", pb.GetEventStatusRequest(event_content_id=cid),
                                 pb.GetEventStatusResponse)).status
        left = e.battle_limit - self.wins[today]
        self.expect(status.battles_remaining == left, "event attempts",
                    f"event {cid}: {status.battles_remaining} of {e.battle_limit} left, {self.wins[today]} won today")
        stars = {p.id.tier_index: p.star_count for p in (await self.player()).event_progress if p.id.event_content_id == cid}
        self.expect(0 in stars, "event progress", f"event {cid}: the first tier is locked")
        won = (cid, 0) if e.event_group_id in TRIAL_GROUPS else run  # a trial's tiers stay cleared in its later runs
        if won in self.won:
            self.expect(stars.get(0) == 3, "event progress", f"event {cid}: the stars won are gone")
            self.seen["event progress kept"] += 1
        if left <= 0 or status.next_battle_cooldown_timestamp > clock.real_now():
            return
        self.refill(e.tiers[0].battle_node)
        units = fielded_squad(self.game, self.stored, e.tiers[0].battle_node.battle_restriction)
        spells = self.required_spells(e.tiers[0].battle_node.battle_restriction)
        start = await self.ask("event_battle_start", pb.EventBattleStartRequest(
            event_id=pb.EventIdentifier(event_content_id=cid, tier_index=0), units=units, spells=spells),
            pb.EventBattleStartResponse)
        if not start.bootstrap_bytes:
            return
        await self.ask("event_battle_end", pb.EventBattleEndRequest(win=True, star_level=3), pb.EventBattleEndResponse)
        self.wins[today] += 1
        self.won.add(won)
        self.seen["event battles"] += 1

    def required_spells(self, restriction_id: int) -> list[int]:
        """The spells a battle names (the account owns every spell: conftest)."""
        r = self.game.gamedata.by_id("battleRestriction").get(restriction_id) or {}
        return [int(x) for x in (r.get("squadRequirement") or {}).get("spells") or ()]

    def refill(self, node: pb.BattleNode) -> None:
        """The entry cost: what a run plays does not depend on its energy."""
        if node.entry_cost_id:
            grant_item(self.stored, node.entry_cost_id, node.entry_cost_count)

    async def towers(self) -> None:
        """A floor of the Towers of Endurance and one of a running tower event."""
        served = (await self.ask("get_scheduled_events", pb.GetScheduledEventsRequest(),
                                 pb.GetScheduledEventsResponse)).tower_events
        for t in served:
            self.window("tower", t.content_id, t.begin_timestamp, t.end_timestamp)
        await self.climb(STANDARD_TOWER_ID, 0)
        for t in served[:1]:
            await self.climb(t.content_id, self.windows[t.content_id][0])

    async def climb(self, tower_id: int, run: int) -> None:
        towers = (await self.ask("tower", pb.TowerRequest(towers_def_ids=[tower_id]), pb.TowerResponse)).towers
        tower = next(t for t in towers if t.def_id == tower_id)
        for m in tower.maps:
            key = (tower_id, m.id.map_id, run)
            st = (await self.ask("tower_status", pb.TowerStatusRequest(towers=[m.id]), pb.TowerStatusResponse)).statuses[0]
            self.expect(st.current_node == self.floors[key], "tower progress",
                        f"tower {tower_id} map {m.id.map_id}: on floor {st.current_node}, {self.floors[key]} climbed in this run")
            if self.floors[key]:
                self.seen["tower progress kept"] += 1
            if st.current_node >= len(m.nodes):
                self.expect(st.times_completed == self.completed[key], "tower progress",
                            f"tower {tower_id}: completed {st.times_completed} times, not {self.completed[key]}")
                continue
            break
        else:
            m = tower.maps[0]  # all of it climbed: start over
            await self.ask("refresh_tower", pb.RefreshTowerRequest(id=m.id), pb.RefreshTowerResponse)
            self.seen["towers completed"] += 1
            for k in [k for k in self.floors if k[0] == tower_id and (tower_id != STANDARD_TOWER_ID or k[1] == m.id.map_id)]:
                del self.floors[k]
            return await self.climb(tower_id, run)
        self.refill(m.nodes[st.current_node].battle_data)
        units = await tower_squad(self.c, self.game, tower_id, m.id.map_id)
        kind = "tower" if tower_id == STANDARD_TOWER_ID else "tower_event"
        Req, Res, End, EndRes = (getattr(pb, ("Tower" if kind == "tower" else "TowerEvent") + n) for n in (
            "BattleStartRequest", "BattleStartResponse", "BattleEndRequest", "BattleEndResponse"))
        start = await self.ask(f"{kind}_battle_start", Req(id=m.id, units=units, leader_unit=units[0]), Res)
        results = [pb.UnitBattleResult(persistent_id=u.persistent_id, is_alive=p.is_human, health_percent=1.0 * p.is_human)
                   for p in pb.BattleLib_Bootstrap.FromString(start.bootstrap_bytes).players for sq in p.squads for u in sq.units]
        await self.ask(f"{kind}_battle_end", End(win=True, units=results), EndRes)
        self.floors[(tower_id, m.id.map_id, run)] += 1
        self.completed[(tower_id, m.id.map_id, run)] += self.floors[(tower_id, m.id.map_id, run)] == len(m.nodes)
        self.seen["tower floors"] += 1

    # --- inbox and the other screens ---

    async def inbox(self) -> None:
        box = await self.ask("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        ids = Counter(m.id for m in box.messages)
        self.expect(max(ids.values(), default=1) == 1, "inbox", "a message is listed twice")
        for m in box.messages:
            self.expect(not m.expiry_timestamp or m.expiry_timestamp > clock.real_now(), "inbox",
                        f"{m.subject_key} is listed after it expired")
            if m.attachments and m.status in (pb.UNREAD, pb.READ):
                req = pb.InboxMarkAsClaimedRequest(message_id=m.id)
                await self.ask("mark_inbox_message_as_claimed", req, pb.InboxMarkAsClaimedResponse)
                again = await self.c.call_raw("mark_inbox_message_as_claimed", req)
                self.expect(again.response_code != pb.OK, "inbox", f"{m.subject_key} was claimed twice")
                self.seen["mail rewards"] += 1

    async def screens(self) -> None:
        """The screens a player goes through; what runs must end later, and nothing may refuse to open."""
        real = clock.real_now()
        await self.ask("get_daily_events", pb.GetDailyEventsRequest(), pb.GetDailyEventsResponse)
        await self.ask("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
        await self.ask("store", pb.StoreRequest(), pb.StoreResponse)
        await self.ask("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
        await self.ask("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
        await self.ask("pvp_lobby", pb.PvpLobbyRequest(), pb.PvpLobbyResponse)
        await self.ask("tower_status", pb.TowerStatusRequest(), pb.TowerStatusResponse)
        await self.ask("get_quest_chapters", pb.QuestChaptersRequest(), pb.QuestChaptersResponse)
        p = await self.player()
        self.expect(0 < p.day_end_timestamp - real <= DAY // self.speed + 1, "countdown",
                    f"the daily reset is {p.day_end_timestamp - real} s of real time away")

    def books(self) -> None:
        for i in self.stored.item_inventory:
            self.expect(0 <= i.count < 2**63, "inventory", f"item {i.id} count {i.count}")

    def settle(self) -> None:
        """After the last visit: every war of the run that is over paid out."""
        starts = sorted(self.war_starts)
        for t in starts:
            d = datetime.fromtimestamp(t, clock.zone("America/Los_Angeles"))
            self.expect((d.weekday(), d.hour) in ((0, 10), (3, 10)), "war schedule", f"a war started {d:%a %H:%M} Pacific")
        unpaid = len(self.registered - self.chests)
        self.expect(unpaid <= 1, "war chest", f"{unpaid} wars registered for without a chest (the running one aside)")


def _home(field: str) -> pb.HomeRequest:
    req = pb.HomeRequest()
    getattr(req, field).SetInParent()
    return req


def _month_days(d) -> int:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (nxt - timedelta(days=1)).day


def _payouts(since: datetime, until: datetime) -> int:
    """Payout hours in [since, until): the client asks once the time has passed (koth_day_ended), so a visit at the very
    second of a payout leaves it to the next one."""
    t = since.replace(hour=PAYOUT_HOUR, minute=0, second=0, microsecond=0)
    if t < since:
        t += timedelta(days=1)
    return 0 if t >= until else -((t - until) // timedelta(days=1))
