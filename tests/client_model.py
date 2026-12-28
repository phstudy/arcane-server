"""A model of the game client's battle-scene decisions, as the client behaves (measured on the device and checked
against its behaviour): tests run it over the bootstraps we send to see what the client would show, which scene each
encounter (wave / raid phase) is drawn in and where its units stand.

Reusable by any mode: `encounter_views(bootstrap)` for a battle that starts at encounter 0.
"""

from __future__ import annotations

from dataclasses import dataclass

from arcane_server.proto import serverproto_pb2 as pb

B = pb.BattleLib_Bootstrap


def encounters(bs: B) -> list[B.Encounter]:
    """The battle's encounters: environments[0].map.encounters (not `environment`'s)."""
    return list(bs.environments[0].map.encounters) if bs.environments else []


def has_environment(bs: B, i: int) -> bool:
    """Whether encounter i has a scene of its own: `0 <= i < len(environments)` and environments[i]'s map field is
    set. A present but empty map counts; an entry without one does not."""
    return 0 <= i < len(bs.environments) and bs.environments[i].HasField("map")


def environment_index(bs: B, i: int) -> int:
    """The environment encounter i uses for its scene and spawn points: from i down to the closest index with
    has_environment. The client fails when there is none, so the model raises."""
    while i >= 0 and not has_environment(bs, i):
        i -= 1
    if i < 0:
        raise AssertionError("no environment at or before the encounter: the client fails")
    return i


def environment_assets(bs: B, i: int) -> tuple[str, ...]:
    """The scene the client loads for encounter i: the non-empty prefabs of environments[environment_index(i)], then
    its vfx_prefab when set."""
    env = bs.environments[environment_index(bs, i)]
    return (*(p for p in env.prefabs if p), *((env.vfx_prefab,) if env.vfx_prefab else ()))


def spawn_points(bs: B, i: int) -> tuple[B.SpawnPoint, ...]:
    """Encounter i's spawn points (a unit stands on the spawnIndex-th point of its team)."""
    return tuple(bs.environments[environment_index(bs, i)].spawn_points)


@dataclass(frozen=True)
class EncounterView:
    """What the client shows while encounter `encounter` is fought."""
    encounter: int
    scene: tuple[str, ...]  # the loaded scene's assets
    spawn_points: tuple[B.SpawnPoint, ...]  # where the encounter's units are placed


def encounter_views(bs: B) -> list[EncounterView]:
    """The scene and spawn points of every encounter (`encounters`), the battle played through: the client loads
    encounter 0's scene at the start; after encounter e's exit cinematic it changes to encounter e + 1's scene only if
    has_environment(e + 1), else the current scene stays; units are placed on their encounter's spawn points whatever
    scene is loaded."""
    n = len(encounters(bs))
    views, scene = [], environment_assets(bs, 0)
    for e in range(n):
        if e and has_environment(bs, e):
            scene = environment_assets(bs, e)
        views.append(EncounterView(e, scene, spawn_points(bs, e)))
    return views


# --- guides (contextual message groups) that lead into the store --------------------------------------------------


def stamps_available(kill_switch: bool, stamp_status: pb.BasicStampProgressInfo | None) -> bool:
    """A guide's STAMPS_AVAILABLE display condition: the stamp feature shows (gamedata stamps.killSwitch off; the
    age gate is off in this client) and the client has had a stamp_status answer, whatever it held (it asks for one
    on the home screen while the feature shows)."""
    return not kill_switch and stamp_status is not None


def stamps_view_shown(kill_switch: bool, stamp_status: pb.BasicStampProgressInfo | None,
                      stamp_set_ids: set[int], hud_items: int = 2) -> bool:
    """Whether the store shows the stamp card panel: only while the feature shows, with a stamp status whose set_id
    is a gamedata stampSet, and while the store's top bar has fewer than 4 items."""
    return (not kill_switch and stamp_status is not None and stamp_status.set_id in stamp_set_ids
            and hud_items < 4)


def store_preview_label(it: pb.StoreItem, item_id: int) -> str:
    """A store card's content preview count under a highlighted item (StoreItemContentPreview.SetData 0x18C28BC): the
    range of that item over the card's item_counts (TextUtil.SetRange: "lo - hi", or "n" when they are equal). An item
    the card does not list keeps the search's start values: ulong max and 0 ("18,446,744,073,709,551,615 - 0", as seen
    on a phone)."""
    lo, hi = 2**64 - 1, 0
    for c in it.item_counts:
        if c.item_id == item_id:
            lo, hi = min(lo, c.count_min), max(hi, c.count_max)
    return f"{lo:,}" if lo == hi else f"{lo:,} - {hi:,}"


def store_bottom_label(it: pb.StoreItem) -> str | None:
    """A store card's bottom label (StoreItemWidget.SetPurchaseLimits 0x15A659C), from the last purchase_data entry:
    available = remaining_purchases - count; below 1 "OUT OF STOCK", which does not disable the buy button
    (StoreItemBuyButtons.ConfigureForItem: only a cooldown does, `purchase_limited`)."""
    if not it.purchase_limits.purchase_data or it.is_purchase_limits_hidden:
        return None
    d = it.purchase_limits.purchase_data[-1]
    available = d.remaining_purchases - d.count
    if available < 1:
        return "OUT OF STOCK"
    return f"{available} / {d.remaining_purchases} " + ("DAILY LIMIT" if d.granularity == pb.DAY_PURCHASE_LIMIT_GRANULARITY
                                                        else "AVAILABLE")


def purchase_limited(limits: pb.PurchaseLimits, now: float) -> bool:
    """StoreExtensions.IsLimited (0x18DAC9C): Chronos.FromServerTimestampS(limit_elapsed_timestamp) - SyncedRealTimeUtc
    > 1 s. The only thing that keeps a store card's buy button from buying (StoreController.BuyItem refuses locally,
    the button shows the time left instead of the price); the purchase counts do not. The original's "no cooldown" value
    18446744011573954816 reads as a time long past."""
    ts = limits.limit_elapsed_timestamp
    return (ts if ts < 2**63 else ts - 2**64) - now > 1


def deep_linked_tab(store: pb.StoreResponse, sublocation: str) -> pb.StoreTab | None:
    """A guide's STORE_TAB deep link names the store tab by id (deepLinkSublocation); None when the store the server
    sent has no such tab (the store then opens on its first tab: the guide's next step talks about a tab that is not
    shown)."""
    return next((t for t in store.tabs if str(t.id) == sublocation), None)


# --- raid screen (club raid details, SUMMARY tab) ----------------------------------------------------------------


def raid_summary_mode(status: pb.RaidStatus | None) -> str:
    """What the raid screen shows: no status or UNSTARTED -> START RAID, IN_PROGRESS -> BATTLE, anything else -> on
    cooldown."""
    if status is None or status.current_state == pb.UNSTARTED:
        return "unstarted"
    return "in_progress" if status.current_state == pb.IN_PROGRESS else "cooldown"


def raid_summary_timers(status: pb.RaidStatus | None) -> list[int]:
    """Expiry times (wire epoch seconds) of the countdowns the raid screen shows for `status`: on cooldown, two
    countdowns to end_time, always shown; in progress, the raid's end iff end_time > 0 and the attempts refresh iff
    max_attempts != 0 and next_attempts_refresh_time != 0; unstarted, only a countdown to a raid start still ahead
    (never expired)."""
    mode = raid_summary_mode(status)
    if mode == "cooldown":
        return [status.end_time, status.end_time]
    if mode == "in_progress":
        out = [status.end_time] if status.end_time > 0 else []
        if status.max_attempts and status.next_attempts_refresh_time:
            out.append(status.next_attempts_refresh_time)
        return out
    return []


def raid_summary_reloads(status: pb.RaidStatus | None, now: int) -> bool:
    """Every frame the raid screen reloads itself (and asks the server again) as soon as a shown countdown has run
    out. A status whose countdown has already run out at `now` reloads the screen at once, and again for as long as the
    server answers the same: the raid screen flickers between the loading spinner and an empty page."""
    return any(t <= now for t in raid_summary_timers(status))


def raid_reward_cinematic(reward: pb.PendingRaidReward) -> tuple[str, str] | None:
    """The cinematic the client plays before a raid's reward chest: it loads the scene `cinematic_environment` and
    plays `cinematic_asset` in it, and goes straight on to the chest when either is empty."""
    if not reward.cinematic_asset or not reward.cinematic_environment:
        return None
    return reward.cinematic_environment, reward.cinematic_asset


def raid_reward_texts(reward: pb.PendingRaidReward, loc: dict[str, str]) -> tuple[str, str, str]:
    """The reward chest screen's texts for a raid chest: the banner = loc(title_key), the line above the difficulty =
    loc(raid_title_key), the difficulty = RAID_REWARD_TIER_LEVEL(tier_index + 1)."""
    return (loc.get(reward.title_key, reward.title_key), loc.get(reward.raid_title_key, reward.raid_title_key),
            loc["RAID_REWARD_TIER_LEVEL"].replace("{0}", str(reward.tier_index + 1)))


def avatar_drawn(items: dict[int, dict], avatar_id: int) -> bool:
    """A player avatar (a friend row, a club roster, an opponent): the client loads nothing for avatar id 0 or for an
    id whose inventory item is missing or has no icon, and the circle stays empty."""
    return bool(avatar_id) and bool((items.get(avatar_id) or {}).get("icon"))


def pvp_season_view(preview: pb.PvpRankRewardPreviewResponse, now: int) -> tuple[str, int]:
    """The season part of the PvP Arena result screen and of the Friendly Brawl one, both fed with the
    pvp_rank_reward_preview answer: the season is active while season_start_time <= now < season_end_time, and then
    the screen shows trophies, rank and rewards; otherwise only "NEXT SEASON BEGINS IN:" counting to
    next_season_start_time. Returns ("active", season_end_time) or ("inactive", next_season_start_time).
    The lobby checks only season_end_time > now ("SEASON ENDS IN"), so a season that has not started yet shows as
    running there and as over on the result screen."""
    if preview.season_start_time <= now < preview.season_end_time:
        return "active", preview.season_end_time
    return "inactive", preview.next_season_start_time



def should_show_daily_login(p: pb.Player) -> bool:
    """The client opens the monthly calendar while today is not claimed: !today_claimed && definition_id != 0. It also
    badges the calendar then (tests/test_daily_login_badge.py)."""
    st = p.daily_login_status
    return not st.today_claimed and st.definition_id != 0


def koth_day_ended(p: pb.Player, now: int) -> bool:
    """The client asks for the tournament rewards (koth_send_payout) when a screen is left and koth_payout_timestamp has
    passed; nothing else makes it ask."""
    return p.koth_payout_timestamp < now


def claimable_daily_reward(p: pb.Player, now: int) -> pb.DailyReward | None:
    """The limited-time calendar the client counts as claimable: the first of player.daily_rewards whose reset_time has
    passed and that is not is_preview. `completed` is not looked at: a finished calendar whose reset_time has passed
    counts as claimable."""
    return next((r for r in p.daily_rewards if r.reset_time < now and not r.is_preview), None)


def home_opens_daily_login(p: pb.Player, now: int) -> bool:
    """On every return to HOME the client opens the daily login popup (the monthly calendar plus a tab per
    limited-time calendar) when either of the two above holds."""
    return should_show_daily_login(p) or claimable_daily_reward(p, now) is not None


def ranking_row_rewards(board: pb.LeaderboardChallengeRankedRewards, rank: int) -> list[tuple[int, int]]:
    """The rewards a contest's ranking row shows, left to right: a band's
    min_rank is its last rank, the band starts one after the band before it. The items are drawn from the last one to
    the first (seen on the emulator next to the original's screenshots)."""
    first = board.rewards[0].min_rank if board.rewards else 0
    for band in board.rewards:
        if first <= rank <= band.min_rank:
            return [(i.item_id, i.count) for i in reversed(band.rewards)]
        first = band.min_rank + 1
    return []
