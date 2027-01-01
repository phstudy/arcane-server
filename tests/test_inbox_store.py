"""Inbox, store, IAP catalog, shipments, gem exchange and daily quests, over the real protocol."""

from __future__ import annotations

import time

import pytest
import time_machine

from arcane_server import loot
from arcane_server.app import GAME
from arcane_server.handlers import inbox_store, login_calendars, special_offers
from arcane_server.handlers import passport as P
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

GEMS, GOLD = 31, 13


def game_of(client):
    return client.http.server.app[GAME]


def player_of(client) -> pb.Player:
    return game_of(client).player(client.public_id)


def give(client, item_id: int, count: int) -> None:
    grant_item(player_of(client), item_id, count)


def set_count(client, item_id: int, count: int) -> None:
    grant_item(player_of(client), item_id, 0).count = count


def delta_map(delta: pb.InventoryDelta) -> dict[int, int]:
    out: dict[int, int] = {}
    for it in delta.items:
        out[it.id] = out.get(it.id, 0) + it.count
    return out


def store_items(store: pb.StoreResponse) -> dict[int, pb.StoreItem]:
    return {it.id: it for t in store.tabs for it in t.items}


def by_name(store: pb.StoreResponse, name_key: str) -> pb.StoreItem:
    return next(it for it in store_items(store).values() if it.name_key == name_key)


@pytest.fixture
def quiet(monkeypatch, server):
    """Pin the store / inbox / event clocks to an hour without an event that sells (The Path of Peril, Mother Knows
    Best, ...) or a festival's packs on sale, and send no event announcement mail (nearly every story event has some,
    and two always run; tests/test_event_mail.py covers it) nor dated announcement mail (November's login calendar
    mail runs all month; tests/test_dated_mail.py covers them): what these tests count must not depend on the day
    they run."""
    import time

    from arcane_server.handlers import event_mail, feature_mail, festivals
    from arcane_server.handlers import events as ev

    monkeypatch.setattr(event_mail, "MAIL", {})
    monkeypatch.setattr(feature_mail, "SOURCES",
                        {k: v for k, v in feature_mail.SOURCES.items() if not v.dated})
    cat = ev.catalog(server.server.app[GAME])
    busy = set(inbox_store._event_groups().values())
    start = int(time.time())
    t = next(t for t in range(start, start + 400 * 86400, 3600)
             if not busy & {w.group_id for w in cat.windows(t)}
             and festivals.items(t)[0] is None and festivals.on_sale(t) is None)  # nor a festival's packs on sale
    for mod in (ev, inbox_store):
        monkeypatch.setattr(mod, "_now", lambda: t)
    return t


# --- inbox -----------------------------------------------------------------------------------------


async def test_new_player_gets_claimable_welcome_message(client, quiet):
    count = await client.call("count_unread_inbox_messages", pb.InboxUnreadCountRequest(), pb.InboxUnreadCountResponse)
    assert count.count == 1
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert len(inbox.messages) == 1
    msg = inbox.messages[0]
    assert msg.status == pb.UNREAD and msg.subject_key and msg.body_key and msg.sender_key
    # the new account mail: gamedata constants.newAccountInboxMessages names its template; the client's texts for
    # it: "Welcome Rewards" and the worldwide-launch welcome body
    assert game_of(client).gamedata.single("constants")["newAccountInboxMessages"] == [msg.template_id]
    assert (msg.subject_key, msg.body_key) == ("INBOX_MESSAGE_SUBJECT_WELCOME", "INBOX_MESSAGE_BODY_WELCOME_WORLDWIDE")
    assert msg.expiry_timestamp > msg.sent_timestamp
    attachments = {a.id: a.count for a in msg.attachments}
    assert attachments[GEMS] > 0

    gems_before, level_before = item_count(player_of(client), GEMS), player_of(client).level
    await client.call("mark_inbox_message_as_read", pb.InboxMarkAsReadRequest(message_id=msg.id), pb.InboxMarkAsReadResponse)
    assert inbox_store.unread_inbox_count(game_of(client), client.public_id) == 0
    res = await client.call(
        "mark_inbox_message_as_claimed", pb.InboxMarkAsClaimedRequest(message_id=msg.id), pb.InboxMarkAsClaimedResponse
    )
    assert delta_map(res.inventory_delta) == attachments
    assert item_count(player_of(client), GEMS) == gems_before + attachments[GEMS]
    # its player XP levels the player up right away, as a battle's does (it used to wait for the next battle)
    assert attachments[inbox_store.PLAYER_XP] == 100
    assert res.inventory_delta.player_level_up.player_level == player_of(client).level > level_before
    # persisted, not just cached
    assert item_count(game_of(client).db.load_player(client.public_id), GEMS) == gems_before + attachments[GEMS]

    again = await client.call_raw("mark_inbox_message_as_claimed", pb.InboxMarkAsClaimedRequest(message_id=msg.id))
    assert again.response_code == pb.BAD_REQUEST
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert inbox.messages[0].status == pb.CLAIMED_af10

    await client.call("mark_inbox_message_as_deleted", pb.InboxMarkAsDeletedRequest(message_id=msg.id), pb.InboxMarkAsDeletedResponse)
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert list(inbox.messages) == []  # and the welcome message is not re-sent


async def test_an_empty_message_id_claims_every_reward_once_and_empties_the_inbox(client, quiet):
    """The inbox's CLAIM ALL button (arcane-patcher adds it)."""
    game, pid = game_of(client), client.public_id

    def send(**kw) -> str:
        return inbox_store.send_inbox_message(game, pid, subject_key="CSR_GIFT_SUBJECT", body_key="CSR_GIFT_BODY", **kw)

    async def listed() -> dict[str, int]:
        inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        return {m.id: m.status for m in inbox.messages}

    async def claim(message_id: str = "") -> dict[int, int]:
        res = await client.call("mark_inbox_message_as_claimed", pb.InboxMarkAsClaimedRequest(message_id=message_id),
                                pb.InboxMarkAsClaimedResponse)
        return delta_map(res.inventory_delta)

    await listed()  # the welcome mail is delivered
    gifts = [send(attachments=[(GOLD, 5)]), send(attachments=[(GOLD, 7), (GEMS, 3)])]
    news = send()
    odd = send(attachments=[(GOLD, 0), (1, 9)])  # a zero count, an item the client does not know
    expired = send(attachments=[(GOLD, 1000)])  # sent, then left until past its expiry
    inbox_store._conn(game).execute("UPDATE inbox_message SET expires_at=? WHERE id=?", (int(quiet) - 60, expired))
    taken = send(attachments=[(GOLD, 500)])
    await claim(taken)
    welcome = dict(inbox_store.WELCOME_ATTACHMENTS)
    gold, gems = item_count(player_of(client), GOLD), item_count(player_of(client), GEMS)

    got = await claim()
    assert got[GOLD] == 12 + welcome.get(GOLD, 0) and got[GEMS] == 3 + welcome[GEMS]
    assert item_count(player_of(client), GOLD) == gold + got[GOLD]
    assert item_count(game.db.load_player(pid), GEMS) == gems + got[GEMS]  # stored, not just cached
    # every listed mail is gone: claimed now or before, without a reward, with one the client does not know
    stored = dict(inbox_store._conn(game).execute("SELECT id, status FROM inbox_message WHERE public_id=?", (pid,)))
    assert {stored[i] for i in (*gifts, taken, news, odd, inbox_store.WELCOME_ID)} == {pb.DELETED}
    assert stored[expired] == pb.UNREAD  # not listed: left as it is
    assert await listed() == {} and inbox_store.unread_inbox_count(game, pid) == 0  # nor is the welcome mail sent again

    assert await claim() == {}  # a second tap: nothing left, no error
    assert item_count(player_of(client), GOLD) == gold + got[GOLD]
    later = send(attachments=[(GOLD, 1)])  # mail that comes afterwards is listed as ever
    assert await listed() == {later: pb.UNREAD}


async def test_mark_all_read_and_send_hook(client, quiet):
    game = game_of(client)
    mid = inbox_store.send_inbox_message(
        game, client.public_id, subject_key="CSR_GIFT_SUBJECT", body_key="CSR_GIFT_BODY", attachments=[(GOLD, 5)]
    )
    assert inbox_store.unread_inbox_count(game, client.public_id) == 2
    await client.call("mark_all_inbox_messages_as_read", pb.InboxMarkAllAsReadRequest(), pb.InboxMarkAllAsReadResponse)
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert {m.id for m in inbox.messages} >= {mid}
    assert all(m.status == pb.READ for m in inbox.messages)
    missing = await client.call_raw("mark_inbox_message_as_read", pb.InboxMarkAsReadRequest(message_id="nope"))
    assert missing.response_code == pb.NOT_FOUND


async def test_reward_mail_only_hides_mail_without_attachments_until_turned_off(client, quiet, monkeypatch):
    """Toggles.inbox_reward_mail_only (the offline setup screen's "Inbox" choice): the inbox lists and counts only
    mail with attachments; the announcements stay stored (and unread) and come back when it is off."""
    import dataclasses

    game = game_of(client)
    news = inbox_store.send_inbox_message(game, client.public_id, subject_key="CSR_INCONVENIENCE_SUBJECT",
                                          body_key="CSR_INCONVENIENCE_BODY")
    gift = inbox_store.send_inbox_message(game, client.public_id, subject_key="CSR_GIFT_SUBJECT",
                                          body_key="CSR_GIFT_BODY", attachments=[(GOLD, 5)])

    async def listed() -> dict[str, int]:
        inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        return {m.id: m.status for m in inbox.messages}

    async def unread() -> int:
        return (await client.call("count_unread_inbox_messages", pb.InboxUnreadCountRequest(),
                                  pb.InboxUnreadCountResponse)).count

    assert {news, gift, inbox_store.WELCOME_ID} == set(await listed()) and await unread() == 3
    s = game.settings
    monkeypatch.setattr(game, "settings", dataclasses.replace(
        s, toggles=dataclasses.replace(s.toggles, inbox_reward_mail_only=True)))
    assert set(await listed()) == {gift, inbox_store.WELCOME_ID} and await unread() == 2
    await client.call("mark_all_inbox_messages_as_read", pb.InboxMarkAllAsReadRequest(), pb.InboxMarkAllAsReadResponse)
    assert await unread() == 0
    monkeypatch.setattr(game, "settings", s)  # turned off: the announcement is back, still unread
    assert (await listed())[news] == pb.UNREAD and await unread() == 1


async def test_reward_mail_only_lists_only_mail_with_something_to_claim(client, quiet, monkeypatch):
    """"Rewards only" shows a mail only while the client would offer something to claim in it. The client's inbox
    drops an attachment whose id its gamedata inventoryItem table does not know, and its mail popup shows no
    attachments for a CLAIMED mail: a claimed mail, one whose attachments are all zero, id 0 or unknown items, and one without
    attachments are all mail with nothing to claim. Every mail source stores through send_inbox_message
    (test_every_mail_goes_through_the_inbox_store), so this matrix over what a stored mail can be is the whole class:
    every status x every attachment shape, listed by get_inbox_messages and counted by count_unread_inbox_messages and
    the home screen's badge (home: home_inbox, inbox_unread_count)."""
    import dataclasses

    game = game_of(client)
    pid = client.public_id
    unknown = max(game.gamedata.by_id("inventoryItem")) + 1
    shapes = {"none": [], "zero": [(GOLD, 0)], "id 0": [(0, 5)], "unknown item": [(unknown, 5)],
              "gold": [(GOLD, 5)], "zero and gems": [(GOLD, 0), (GEMS, 2)]}
    claimable_shapes = {"gold", "zero and gems"}
    statuses = (pb.UNREAD, pb.READ, pb.CLAIMED_af10, pb.DELETED)
    inbox_store._ensure_welcome(game, pid)
    inbox_store._set_status(game, pid, inbox_store.WELCOME_ID, pb.CLAIMED_af10)  # claimed: nothing left in it
    expected: dict[str, int] = {}
    for shape, atts in shapes.items():
        for status in statuses:
            mid = inbox_store.send_inbox_message(game, pid, subject_key="CSR_GIFT_SUBJECT", body_key="CSR_GIFT_BODY",
                                                 attachments=atts, message_id=f"{shape}/{status}")
            inbox_store._set_status(game, pid, mid, status)
            if shape in claimable_shapes and status in (pb.UNREAD, pb.READ):
                expected[mid] = status
    s = game.settings
    monkeypatch.setattr(game, "settings", dataclasses.replace(
        s, toggles=dataclasses.replace(s.toggles, inbox_reward_mail_only=True)))
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert {m.id: m.status for m in inbox.messages} == expected
    unread = sum(st == pb.UNREAD for st in expected.values())
    counted = await client.call("count_unread_inbox_messages", pb.InboxUnreadCountRequest(),
                                pb.InboxUnreadCountResponse)
    home = await client.call("home", pb.HomeRequest(home_inbox={}, inbox_unread_count={}), pb.HomeResponse)
    assert counted.count == home.home_inbox.unread_count == home.inbox_unread_count.count == unread
    monkeypatch.setattr(game, "settings", s)  # all mail again: every undeleted one is listed
    inbox = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    assert len(inbox.messages) == 1 + len(shapes) * (len(statuses) - 1)


def test_every_mail_goes_through_the_inbox_store():
    """The one choke point "Rewards only" filters at: mail is stored only by inbox_store.send_inbox_message and listed
    / counted only by inbox_store (_visible_messages), so no mail source can reach the inbox past the filter."""
    import re
    from pathlib import Path

    src = Path(inbox_store.__file__).resolve().parents[1]
    allowed = {
        # writes / reads the inbox_message table, or builds a message or an inbox listing / count
        r"INSERT[^\"']*inbox_message|UPDATE\s+inbox_message|DELETE\s+FROM\s+inbox_message|FROM\s+inbox_message": {
            "handlers/inbox_store.py", "time_basis.py"},  # time_basis: the stored-time migration, rewrites times only
        r"\bInboxMessage\(": {"handlers/inbox_store.py"},
        r"\bInboxMessagesResponse\(": {"handlers/inbox_store.py"},
        # home's badge and tile ask the count_unread_inbox_messages handler itself
        r"\bInboxUnreadCountResponse\(|\bHomeInboxResponse\(": {"handlers/inbox_store.py", "handlers/home.py"},
    }
    bad = []
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(src).as_posix()
        if rel.startswith("proto/"):
            continue
        text = path.read_text(encoding="utf-8")
        bad += [f"{rel}: {pattern}" for pattern, files in allowed.items() if rel not in files and re.search(pattern, text)]
    assert not bad, (
        "mail reaching the inbox past inbox_store: send mail with inbox_store.send_inbox_message and list / count it "
        "with inbox_store's get_inbox_messages / unread_inbox_count (_visible_messages), never by writing the "
        "inbox_message table or building InboxMessage / inbox responses elsewhere, so Toggles.inbox_reward_mail_only "
        "(the offline setup screen's \"Rewards only\") filters it too:\n" + "\n".join(bad))


# --- store / IAP -----------------------------------------------------------------------------------


async def test_store_has_no_timed_offers_or_iap_ids(client, quiet):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert store.tabs
    for t in store.tabs:
        assert t.showcase_items or t.id == inbox_store.VIP_TAB_ID  # (the VIP layout shows none: test_vip.py)
        if t.id in (special_offers.TAB_ID, special_offers.GROUP_TAB_ID, login_calendars.TAB_ID):
            continue  # the rotating special offers (and their column entry) / the login calendars on offer expire
        for it in list(t.items) + list(t.showcase_items):
            assert not it.iap_product_id_android and not it.iap_product_id_ios
            if not P.is_pass_store_item(it):  # a pass is sold until its season ends
                assert it.expiry == 0 and it.special_offer_end_timestamp == 0
            assert it.is_free or it.HasField("cost") or it.rev_sdk_video_ad_type
    catalog = await client.call("iap_catalog", pb.IapCatalogRequest(), pb.IapCatalogResponse)
    referenced = {it.iap_product_id_android for t in store.tabs for it in t.items if it.iap_product_id_android}
    assert {p.product_id for p in catalog.products} == referenced


async def test_2020_limited_offers_are_permanent_and_cost_their_gem_price(client, monkeypatch):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    names = {it.name_key: it for it in store_items(store).values()}
    for key, gems in (("STORE_ITEM_F2_TEAM_NAME", 10000), ("STORE_ITEM_DAILY_LOYALTY_PACK_NAME", 500),
                      ("STORE_ITEM_TS2_BO_PEEP_NAME", 5000)):
        it = names[key]
        assert not it.is_free and (it.cost.item_id, it.cost.count) == (GEMS, gems), key
        assert it.expiry == 0 and it.special_offer_popup_frequency_s == 0
    chest = names["STORE_ITEM_TS2_CHEST_NAME"]  # priced in Toy Story coins, as the game's store
    assert chest.cost.item_id == 8942600746390784 and chest.cost.count == 10000
    team = names["STORE_ITEM_F2_TEAM_NAME"]
    limit = team.purchase_limits.purchase_data[0]
    assert (limit.granularity, limit.count, limit.remaining_purchases) == (pb.DAY_PURCHASE_LIMIT_GRANULARITY, 0, 2)  # occasional 2 -> 2 a day
    set_count(client, GEMS, 30000)
    for left in (1, 0):
        res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=team.id), pb.BuyStoreItemResponse)
        got = delta_map(res.inventory_delta)
        assert got[GOLD] == 300000 and got[GEMS] == -10000 + 1000  # the pack's own 1000 gems
        d = res.purchase_limits.purchase_data[0]
        assert (d.count, d.remaining_purchases) == (2 - left, 2)  # bought, limit (client: available = limit - bought)
    over = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=team.id))
    assert over.response_code == pb.BAD_REQUEST  # used up for today
    assert item_count(player_of(client), GEMS) == 30000 - 2 * 9000
    now = inbox_store._now()  # the next player-local day: 2 more
    monkeypatch.setattr(inbox_store, "_now", lambda: now + 86400)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert store_items(store)[team.id].purchase_limits.purchase_data[0].count == 0
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=team.id), pb.BuyStoreItemResponse)


async def test_real_money_packs_cost_gems_with_their_original_limits(client):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    items = store_items(store)
    paid = [items[i] for i in inbox_store._original_paid_ids() if i in items]
    assert paid
    for it in paid:
        if not inbox_store._is_gem_pack(it):
            assert not it.is_free and it.cost.item_id and it.cost.count > 0, it.name_key
    names = {it.name_key: it for it in paid}
    assert names["STORE_ITEM_PASSHOLDER_XP_SMALL_NAME"].cost.count == 500
    assert names["STORE_ITEM_ABILITY_MATS_GACHA_NAME"].cost.count == 500
    gift = next(it for it in paid if it.is_afriend_gift)
    assert (gift.cost.item_id, gift.cost.count) == (GEMS, inbox_store.FRIEND_GIFT_GEMS)
    coins = next(it for it in paid if it.name_key == "CURRENCY_TOY_STORY_COIN_NAME" and it.cost.count == 500)
    d = coins.purchase_limits.purchase_data[0]
    assert (d.granularity, d.count, d.remaining_purchases) == (pb.DAY_PURCHASE_LIMIT_GRANULARITY, 0, 1)  # 1 a day
    set_count(client, GEMS, 1000)
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=coins.id), pb.BuyStoreItemResponse)
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=coins.id))
    assert again.response_code == pb.BAD_REQUEST
    assert item_count(player_of(client), GEMS) == 500


def test_gem_price_falls_back_to_usd_times_100():
    product = next(k for k in inbox_store._usd_prices() if k.endswith(".season14_passholder_platinum"))  # $29.99
    it = pb.StoreItem(iap_product_id_android=product)
    assert inbox_store._gem_price(it) == 3000
    it.item_counts.add(item_id=13, count_min=1, count_max=1)
    inbox_store._sanitize_store_item(it)
    assert (it.cost.item_id, it.cost.count) == (GEMS, 3000) and not it.iap_product_id_android


async def test_gem_packs_are_free_once_a_week(client, monkeypatch):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    packs = [it for it in store_items(store).values() if inbox_store._is_gem_pack(it)]
    assert {it.name_key for it in packs} >= {"STORE_ITEM_SHARED_CURRENCY_PREMIUM_NAME", "STORE_ITEM_GEMS_100_BONUS_NAME"}
    for it in packs:
        assert it.is_free and not it.HasField("cost")
        assert it.purchase_limits.limit_elapsed_timestamp == inbox_store.NO_LIMIT_TS  # no countdown: claimable
        d = it.purchase_limits.purchase_data[0]
        assert (d.granularity, d.count, d.remaining_purchases) == (pb.DAY_PURCHASE_LIMIT_GRANULARITY, 0, 1)
    pack = next(it for it in packs if not inbox_store.is_first_time_bonus(it))  # the plain packs repeat weekly
    gems = item_count(player_of(client), GEMS)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id), pb.BuyStoreItemResponse)
    got = delta_map(res.inventory_delta)[GEMS]
    assert got == pack.item_counts[0].count_min and item_count(player_of(client), GEMS) == gems + got
    assert (res.purchase_limits.purchase_data[0].count, res.purchase_limits.purchase_data[0].remaining_purchases) == (1, 1)
    assert res.purchase_limits.limit_elapsed_timestamp == inbox_store._week_end(inbox_store._now())  # next Monday
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id))
    assert again.response_code == pb.BAD_REQUEST
    other = next(it for it in packs if it.id != pack.id)  # each pack has its own weekly claim
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=other.id), pb.BuyStoreItemResponse)
    now = inbox_store._now()
    week_end = inbox_store._week_end(now)
    # still used up later the same week
    monkeypatch.setattr(inbox_store, "_now", lambda: week_end - 60)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert store_items(store)[pack.id].purchase_limits.purchase_data[0].count == 1
    # the next player-local week (Monday)
    monkeypatch.setattr(inbox_store, "_now", lambda: week_end + 60)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert store_items(store)[pack.id].purchase_limits.purchase_data[0].count == 0  # 1 / 1 available again
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id), pb.BuyStoreItemResponse)
    # gem packs do not count as the free pack of the home badge
    assert player_of(client).next_free_store_item_timestamp <= week_end + 60


async def test_multiplayer_style_rules_hide_paid_items():
    rules = inbox_store.StoreRules(gem_priced=False, free_no_cooldown=False, sell_vip=False, sell_passes=False)
    names = {it.name_key for it in inbox_store._all_items(inbox_store.base_store(rules))}
    assert "STORE_ITEM_VIP_STANDARD_NAME" not in names and "STORE_ITEM_PASSHOLDER_NAME" not in names
    assert "STORE_ITEM_SHARED_CURRENCY_PREMIUM_NAME" not in names and "STORE_ITEM_F2_TEAM_NAME" not in names
    assert "STORE_ITEM_ULTIMATE_CHEST_NAME" in names


async def test_free_packs_cool_down_as_the_original(client):
    """Daily Free (large) 24 h, the medium free pack 4 h (toggle free_packs_no_cooldown off, the original)."""
    import time

    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    large = by_name(store, "STORE_ITEM_FREE_PACK_LARGE_NAME")
    gold_before = item_count(player_of(client), GOLD)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=large.id), pb.BuyStoreItemResponse)
    got = delta_map(res.inventory_delta)
    assert 2500 <= got[GOLD] <= 15000 and 3 <= got[GEMS] <= 10  # the guaranteed entries
    assert 3 <= len(got) <= 4  # plus 1-2 random entries
    assert item_count(player_of(client), GOLD) == gold_before + got[GOLD]
    assert abs(res.purchase_limits.limit_elapsed_timestamp - (time.time() + 24 * 3600)) < 60  # 24 h cooldown
    # quest progress + store cache expiry pushed with the response
    dyn = {d.type for d in client.last_envelope.dynamic_messages}
    assert pb.PLAYER_ACTIVITY_DYNAMIC_MESSAGE in dyn and pb.EXPIRE_RPC_CACHE_MESSAGE in dyn
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=large.id))
    assert again.response_code == pb.BAD_REQUEST  # cooling down

    medium = by_name(store, "STORE_ITEM_FREE_PACK_MEDIUM_NAME")
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=medium.id), pb.BuyStoreItemResponse)
    assert abs(res.purchase_limits.limit_elapsed_timestamp - (time.time() + 4 * 3600)) < 60  # 4 h cooldown


async def test_home_store_counts_the_free_packs_to_take(client):
    """home's store part: how many free packs can be taken now (the home's FREE banner); a pack cooling down does not
    count, the ad pack and the weekly gem packs never do."""
    def free_now(res):
        return res.home_store.num_available_free_items

    req = pb.HomeRequest()
    req.home_store.SetInParent()
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    free = [it for it in store_items(store).values() if inbox_store._free_pack(it)]
    assert {it.name_key for it in free} >= {"STORE_ITEM_FREE_PACK_LARGE_NAME", "STORE_ITEM_FREE_PACK_MEDIUM_NAME"}
    before = free_now(await client.call("home", req, pb.HomeResponse))
    assert before == len(free)
    large = by_name(store, "STORE_ITEM_FREE_PACK_LARGE_NAME")
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=large.id), pb.BuyStoreItemResponse)
    assert free_now(await client.call("home", req, pb.HomeResponse)) == before - 1


async def test_gem_purchase_charges_and_reports_cost(client):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    grind = min((it for it in store_items(store).values() if it.name_key == "STORE_ITEM_SHARED_CURRENCY_GRIND_NAME"),
                key=lambda it: it.cost.count)
    set_count(client, GEMS, grind.cost.count - 1)
    short = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=grind.id))
    assert short.response_code == pb.BAD_REQUEST

    set_count(client, GEMS, grind.cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=grind.id), pb.BuyStoreItemResponse)
    got = delta_map(res.inventory_delta)
    assert got[GEMS] == -grind.cost.count
    assert got[GOLD] == 220000
    assert item_count(player_of(client), GEMS) == 0


async def test_iap_purchase_is_rejected_without_granting(client):
    """The clock stands still while the account is compared: each read brings it up to now (energy timestamps),
    so a second passing between the reads changed the bytes (seen as a flake)."""
    with time_machine.travel(time.time(), tick=False):
        store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
        item = next(iter(store_items(store).values()))
        before = player_of(client).SerializeToString()
        res = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(
            store_item_id=item.id, iap_product_id="com.example.game.gem_pack_4", iap_transaction_id="GPA.1",
            iap_validation_request_body="{}"))
        assert res.response_code == pb.BAD_REQUEST
        assert player_of(client).SerializeToString() == before


async def test_store_item_contents(client):
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    large = by_name(store, "STORE_ITEM_FREE_PACK_LARGE_NAME")
    info = await client.call("store_item", pb.StoreItemRequest(store_item_id=large.id), pb.StoreItemResponse)
    assert info.title_loc_key == large.name_key
    # 2 guaranteed slots + 1 random pick + a 50% bonus pick
    assert [g.title_loc_key for g in info.grants] == [
        "STORE_GRANT_SHARED_SLOT_01_NAME", "STORE_GRANT_SHARED_SLOT_02_NAME", "STORE_GRANT_SHARED_SLOT_03_NAME",
        "STORE_GRANT_SHARED_SLOT_BONUS_NAME"]
    assert [g.percent_chance for g in info.grants] == pytest.approx([1.0, 1.0, 1.0, 0.5])
    for g in info.grants:
        assert sum(o.percent_chance for o in g.options) == pytest.approx(1.0)


async def test_store_item_odds_are_the_rolled_table(client):
    """The odds popup shows exactly the table a purchase rolls (inbox_store.pack_table)."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    chest = by_name(store, "STORE_ITEM_ULTIMATE_CHEST_10X_NAME")
    info = await client.call("store_item", pb.StoreItemRequest(store_item_id=chest.id), pb.StoreItemResponse)
    table = inbox_store.pack_table(game_of(client), chest)
    assert len(info.grants) == len(table) == 10  # ten openings of the single chest (8..80 tokens, not 8..800)
    for g, slot in zip(info.grants, table):
        assert [(o.item.item_id, o.item.count_min, o.item.count_max) for o in g.options] == [
            (o.item_id, o.lo, o.hi) for o in slot.options]
        assert [o.percent_chance for o in g.options] == pytest.approx([o.weight for o in slot.options])
        assert max(o.item.count_max for o in g.options) == 80


EEYORE_TOKEN, PEGASUS_TOKEN, BELLE_TOKEN = 7097617494817385, 1942856513969530, 3701439685483050


async def test_chests_hold_the_characters_added_later(client):
    """The Ultimate and Grand (Campaign) Chests list and can drop the characters added to them later
    (content/store/chest_contents.json; e.g. Eeyore in the Ultimate Chest, Eeyore and Pegasus in the Campaign Chest);
    the 5x / 10x chests list them summed up and roll the single chest's table."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    game = game_of(client)
    assert inbox_store.chest_problems(game) == []
    ranges = {name: {c.item_id: (c.count_min, c.count_max) for c in by_name(store, name).item_counts}
              for name in ("STORE_ITEM_ULTIMATE_CHEST_NAME", "STORE_ITEM_ULTIMATE_CHEST_5X_NAME",
                           "STORE_ITEM_ULTIMATE_CHEST_10X_NAME", "STORE_ITEM_8.0_GRAND_GACHA_NAME")}
    assert [r[EEYORE_TOKEN] for r in ranges.values()] == [(8, 25), (8, 125), (8, 250), (1, 1)]
    assert ranges["STORE_ITEM_ULTIMATE_CHEST_NAME"][BELLE_TOKEN] == (8, 80)
    assert ranges["STORE_ITEM_8.0_GRAND_GACHA_NAME"][PEGASUS_TOKEN] == (1, 1)
    assert PEGASUS_TOKEN not in ranges["STORE_ITEM_ULTIMATE_CHEST_NAME"]  # not stated for the Ultimate Chest
    assert len(ranges["STORE_ITEM_ULTIMATE_CHEST_NAME"]) == 65 + 17 and len(ranges["STORE_ITEM_8.0_GRAND_GACHA_NAME"]) == 45 + 14
    for name in ("STORE_ITEM_ULTIMATE_CHEST_10X_NAME", "STORE_ITEM_8.0_GRAND_GACHA_NAME"):
        table = inbox_store.pack_table(game, by_name(store, name))
        assert any(o.item_id == EEYORE_TOKEN and o.weight > 0 for s in table for o in s.options)
    one = inbox_store.pack_table(game, by_name(store, "STORE_ITEM_ULTIMATE_CHEST_NAME"))
    assert {(o.lo, o.hi) for s in one for o in s.options if o.item_id == EEYORE_TOKEN} <= {(n, n) for n in range(8, 26)}


LOYALTY_CHEST = "STORE_ITEM_FREE_PACK_LOYALTY_NAME"
ALPHA, BETA, GAMMA, STRANGE_FIBER = 133, 3883066061505188, 6221535176831871, 2231922868182045
OLAF_TOKEN, ANNA_TOKEN, MULAN_TOKEN = 6123716423516406, 748231379358511, 6040517570001758


async def _loyalty_chest(client, level: int) -> tuple[pb.StoreItem, dict[int, tuple[int, int]], list]:
    """(the chest as a player of `level` sees it, item -> count range it lists, the table opening it rolls)."""
    player_of(client).level = level
    chest = by_name(await client.call("store", pb.StoreRequest(), pb.StoreResponse), LOYALTY_CHEST)
    return chest, {c.item_id: (c.count_min, c.count_max) for c in chest.item_counts}, \
        inbox_store.pack_table(game_of(client), chest)


async def test_the_loyalty_chest_gets_better_with_the_players_level(client):
    """Player report 2026-12-18: the Loyalty Chest gave everybody a low level's contents (content/store/chest_levels.json)."""
    game = game_of(client)
    assert inbox_store.chest_level_problems(game) == []
    recorded = next(it for it in inbox_store._store_index().values() if it.name_key == LOYALTY_CHEST)
    for level in (15, 25):  # the recorded contents: Olaf (from 15), no Anna (from 26)
        chest, _, _ = await _loyalty_chest(client, level)
        assert list(chest.item_counts) == list(recorded.item_counts)
    _, low, _ = await _loyalty_chest(client, 14)
    assert OLAF_TOKEN not in low
    _, mid, _ = await _loyalty_chest(client, 54)  # an opening at 54: 8 alpha, 5 beta, 5 Strange Fiber, no gamma
    assert mid[ALPHA] == (8, 12) and mid[BETA] == (4, 6) and GAMMA not in mid
    assert STRANGE_FIBER in mid and ANNA_TOKEN in mid and MULAN_TOKEN in mid
    _, high, _ = await _loyalty_chest(client, 55)
    assert high[GAMMA] == (1, 3)


async def test_a_loyalty_chest_always_holds_one_token_card_and_two_gear_cards(client):
    types = loot.item_types(game_of(client).gamedata)
    for level, gear_cards in ((20, 2), (54, 2), (60, 3)):
        _, listed, table = await _loyalty_chest(client, level)
        kinds = [{types[o.item_id] for o in s.options} for s in table]
        assert all(s.chance == 1.0 and sum(o.weight for o in s.options) == pytest.approx(1.0) for s in table)
        assert kinds.count({"UNIT_PROMOTION_MATERIAL"}) == 1 and kinds.count({"UNIT_GEAR"}) == gear_cards
        assert {o.item_id for s in table for o in s.options} == set(listed)  # what is listed is what can drop


async def test_the_loyalty_chest_gains_about_377_gems_of_value_at_level_60(client):
    """The community's chest values before and after the level 60 update of June 2021: 522 -> 899 gems."""
    val = inbox_store._valuation(game_of(client).gamedata)
    before, after = [loot.expected_value(val, (await _loyalty_chest(client, lv))[2]) for lv in (59, 60)]
    assert after - before == pytest.approx(377, abs=25)


async def test_opening_a_loyalty_chest_grants_the_players_levels_contents(client):
    chest, listed, _ = await _loyalty_chest(client, 60)
    set_count(client, chest.cost.item_id, chest.cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=chest.id), pb.BuyStoreItemResponse)
    got = [i for i in res.inventory_delta.items if i.count > 0]
    assert {BETA, GAMMA} <= {i.id for i in got}
    assert all(i.id not in listed or i.count <= listed[i.id][1] for i in got)
    info = await client.call("store_item", pb.StoreItemRequest(store_item_id=chest.id), pb.StoreItemResponse)
    assert {o.item.item_id for g in info.grants for o in g.options} == set(listed)


async def test_token_pack_rarely_gives_hundreds_of_tokens(client):
    """A hero token pack listed as 8..330 tokens follows the server's count table: mostly 9-12 tokens."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = by_name(store, "STORE_ITEM_F2_ANNA_PACK_NAME")
    token = pack.item_counts[0].item_id
    info = await client.call("store_item", pb.StoreItemRequest(store_item_id=pack.id), pb.StoreItemResponse)
    odds = {o.item.count_min: o.percent_chance for o in info.grants[0].options}
    assert odds[10] == pytest.approx(0.4551247) and odds[330] == pytest.approx(0.0009102494)
    got = []
    for _ in range(60):
        set_count(client, GEMS, pack.cost.count)
        set_count(client, token, 0)  # tokens above what Anna still needs are converted (inventory.convert_excess)
        res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id), pb.BuyStoreItemResponse)
        converted = sum(getattr(c, "from").count for c in res.inventory_delta.item_conversions)
        got.append(delta_map(res.inventory_delta).get(token, 0) + converted)
    got.sort()
    assert got[len(got) // 2] <= 12 and got[0] >= 8


async def test_a_pack_lists_each_drawn_card_as_its_own_delta_entry(client, monkeypatch):
    """The client deals one card and lists one summary cell per delta entry, never grouping by item: two draws of the
    same item are two entries, and the price is an entry of its own (not netted into a drawn entry)."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = by_name(store, "STORE_ITEM_F2_ANNA_PACK_NAME")
    token = pack.item_counts[0].item_id
    monkeypatch.setattr(inbox_store, "_roll_pack", lambda game, it, rng: [(GOLD, 500), (token, 3), (GOLD, 500)])
    set_count(client, GEMS, pack.cost.count)
    set_count(client, token, 0)
    gold = item_count(player_of(client), GOLD)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id), pb.BuyStoreItemResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items if i.count > 0] == [(GOLD, 500), (token, 3), (GOLD, 500)]
    assert [(i.id, i.count) for i in res.inventory_delta.items if i.count < 0] == [(pack.cost.item_id, -pack.cost.count)]
    assert item_count(player_of(client), GOLD) == gold + 1000


async def test_a_pack_converts_each_drawn_card_on_its_own(client, monkeypatch):
    """Tokens of a unit at its last star are converted card by card: each converted entry becomes the converted-to
    item with a conversion whose `to` equals it (the card shows that conversion's `from`)."""
    from arcane_server.inventory import TOKEN_SHOP

    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = by_name(store, "STORE_ITEM_F2_ANNA_PACK_NAME")
    token = pack.item_counts[0].item_id
    udef = next(u for u in game_of(client).gamedata.table("unit") if int(u.get("promotionMaterial", 0)) == token)
    p = player_of(client)
    u = next((u for u in p.unit_inventory if u.definition_id == int(udef["id"])), None) \
        or p.unit_inventory.add(definition_id=int(udef["id"]))
    u.rarity = 7
    set_count(client, token, 0)
    game_of(client).save(client.public_id)
    monkeypatch.setattr(inbox_store, "_roll_pack", lambda game, it, rng: [(token, 3), (GOLD, 500), (token, 2)])
    set_count(client, GEMS, pack.cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id), pb.BuyStoreItemResponse)
    d = res.inventory_delta
    assert [(i.id, i.count) for i in d.items if i.count > 0] == [(TOKEN_SHOP, 30), (GOLD, 500), (TOKEN_SHOP, 20)]
    assert [(getattr(c, "from").id, getattr(c, "from").count, c.to.id, c.to.count) for c in d.item_conversions] == [
        (token, 3, TOKEN_SHOP, 30), (token, 2, TOKEN_SHOP, 20)]


# --- shipments / exchanges -------------------------------------------------------------------------


async def test_shipments_buy_and_refresh(client):
    res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    assert res.shipments and res.shipment_reset_timestamp > 0
    grind = next(s for s in res.shipments if s.icon_asset.endswith("/grind"))
    slot = grind.items[-1]
    assert not slot.purchased and slot.cost.item_id == GOLD
    set_count(client, GOLD, slot.cost.count)
    item_before = item_count(player_of(client), slot.item.item_id)
    bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id), pb.BuyShipmentItemResponse)
    assert delta_map(bought.inventory_delta) == {GOLD: -slot.cost.count, slot.item.item_id: slot.item.count}
    assert item_count(player_of(client), slot.item.item_id) == item_before + slot.item.count
    assert item_count(player_of(client), GOLD) == 0

    res2 = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    grind2 = next(s for s in res2.shipments if s.def_id == grind.def_id)
    assert grind2.items[-1].id == slot.id and grind2.items[-1].purchased
    dup = await client.call_raw("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id))
    assert dup.response_code == pb.BAD_REQUEST

    give(client, GEMS, grind.refresh_cost.count)
    ref = await client.call("refresh_shipment", pb.RefreshShipmentRequest(shipment_def_id=grind.def_id), pb.RefreshShipmentResponse)
    assert delta_map(ref.inventory_delta) == {GEMS: -grind.refresh_cost.count}
    assert not any(i.purchased for i in ref.refreshed_shipment.items)
    assert {i.id for i in ref.refreshed_shipment.items}.isdisjoint({i.id for i in grind2.items})


TITANS_EXCHANGE, JAFAR_EXCHANGE, URSULA_EXCHANGE = 34473638089448, 4751668121229330, 2988095342940281
TITANS_COINS, JAFAR_COINS = 2114813040219031, 6550451848721449


async def test_club_and_tournament_exchanges_sell_stamina_potions(client):
    """Summoner Showdown's Stamina Potions ("can be obtained from Daily Quests, the Club Exchange, and the Tournament
    Exchange"): the first slot of each, 100 potions for 500 Club Coins / 700 Tournament Coins, as a 2021-08 exchange
    guide video shows them; the content's slots follow unchanged, and a refresh restocks it."""
    from arcane_server.handlers import summoner_showdown as ss

    res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    by_id = {s.def_id: s for s in res.shipments}
    content = {s.def_id: s for s in inbox_store.original_shipments()}
    for def_id, coin, price in ((ss.CLUB_EXCHANGE, ss.CLUB_COINS, 500), (ss.TOURNAMENT_EXCHANGE, ss.TOURNAMENT_COINS, 700)):
        sh = by_id[def_id]
        first = sh.items[0]
        assert (first.item.item_id, first.item.count, first.cost.item_id, first.cost.count) == \
            (ss.STAMINA_ITEM, 100, coin, price)
        assert first.sort_order < min(i.sort_order for i in sh.items[1:])
        assert [(i.item.item_id, i.cost.count) for i in sh.items[1:1 + len(content[def_id].items)]] == \
            [(i.item.item_id, i.cost.count) for i in content[def_id].items]
        set_count(client, coin, price)
        before = item_count(player_of(client), ss.STAMINA_ITEM)
        bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=first.id),
                                   pb.BuyShipmentItemResponse)
        assert delta_map(bought.inventory_delta) == {coin: -price, ss.STAMINA_ITEM: 100}
        assert item_count(player_of(client), ss.STAMINA_ITEM) == before + 100
        give(client, GEMS, sh.refresh_cost.count)
        ref = await client.call("refresh_shipment", pb.RefreshShipmentRequest(shipment_def_id=def_id),
                                pb.RefreshShipmentResponse)
        assert ref.refreshed_shipment.items[0].item.item_id == ss.STAMINA_ITEM
        assert not ref.refreshed_shipment.items[0].purchased
    # every other exchange as in the content
    assert all(len(by_id[d].items) == len(c.items) for d, c in content.items() if d not in ss.STAMINA_SLOTS)


TOURNAMENT_ADDED = ("CHIP", "MIGUEL", "DAVY JONES", "NAMAARI", "RANDALL BOGGS", "SERGEANT CALHOUN", "DAISY DUCK",
                    "HIRO HAMADA", "COGSWORTH", "HERMES", "DALE", "GADGET")
LEVEL_UP_POTION = 26


async def test_tournament_exchange_sells_the_characters_added_after_the_capture(client):
    """The exchange was captured in 2020-12; the original added these characters in 2021-22 (player report
    2026-12-26: Miguel). Each slot costs the token's own Tournament Coin price in gamedata, and can be bought."""
    from arcane_server import loc_text
    from arcane_server.app import GAME
    from arcane_server.game import playable_units
    from arcane_server.handlers import summoner_showdown as ss

    game = client.http.app[GAME]
    names = loc_text.english(game)
    token = {names.get(u.get("nameKey", "")): int(u["promotionMaterial"]) for u in playable_units(game.gamedata)}
    items = game.gamedata.by_id("inventoryItem")

    async def slots():
        res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
        return {i.item.item_id: i for i in next(s for s in res.shipments if s.def_id == ss.TOURNAMENT_EXCHANGE).items}

    by_item = await slots()
    assert [n for n in TOURNAMENT_ADDED if token[n] not in by_item] == []
    for n in TOURNAMENT_ADDED:
        slot = by_item[token[n]]
        price = next(c["count"] for c in items[token[n]]["costs"] if c["itemId"] == ss.TOURNAMENT_COINS)
        assert (slot.cost.item_id, slot.cost.count) == (ss.TOURNAMENT_COINS, price * slot.item.count), n
    miguel = by_item[token["MIGUEL"]]
    set_count(client, ss.TOURNAMENT_COINS, miguel.cost.count)
    bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=miguel.id),
                               pb.BuyShipmentItemResponse)
    assert delta_map(bought.inventory_delta) == {ss.TOURNAMENT_COINS: -miguel.cost.count,
                                                 token["MIGUEL"]: miguel.item.count}
    assert (await slots())[token["MIGUEL"]].purchased


async def test_tournament_exchange_sells_level_up_potions_from_level_54(client):
    """Official 2021-11: "Level Up Potions (Tournament Exchange, Level 54+)"."""
    from arcane_server.handlers import summoner_showdown as ss

    async def potions():
        res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
        sh = next(s for s in res.shipments if s.def_id == ss.TOURNAMENT_EXCHANGE)
        return [i for i in sh.items if i.item.item_id == LEVEL_UP_POTION]

    player_of(client).level = 53
    assert await potions() == []
    player_of(client).level = 54
    (slot,) = await potions()
    set_count(client, ss.TOURNAMENT_COINS, slot.cost.count)
    bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id),
                               pb.BuyShipmentItemResponse)
    assert delta_map(bought.inventory_delta) == {ss.TOURNAMENT_COINS: -slot.cost.count,
                                                 LEVEL_UP_POTION: slot.item.count}


async def test_titans_and_jafar_raid_exchanges_sell_the_listed_offers(client):
    """Siege on Olympus / Realm of Infinite Desires exchanges (our lists), shaped like the
    Forbidden Depths one; bought with the raid's coins."""
    res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    by_id = {s.def_id: s for s in res.shipments}
    ursula, titans, jafar = by_id[URSULA_EXCHANGE], by_id[TITANS_EXCHANGE], by_id[JAFAR_EXCHANGE]
    assert titans.icon_asset == "icons_inventory_currency/raid_currency_titans"
    assert jafar.icon_asset == "icons_inventory_currency/raid_currency_jafar"
    for sh, coins, n in ((titans, TITANS_COINS, 32), (jafar, JAFAR_COINS, 40)):
        assert len(sh.items) == n and {i.cost.item_id for i in sh.items} == {coins}
        assert (sh.locked_key, sh.allow_refresh, sh.refresh_cost) == (ursula.locked_key, True, ursula.refresh_cost)
    # Siege on Olympus: "5 Golden Thread (T8) (Wilds) (Cost: 6,000 Raid Coins)"; Realm: "2 Delta Ability Rune (Cost:
    # 21,000 Raid Coins)"
    assert (titans.items[0].item.count, titans.items[0].cost.count) == (5, 6000)
    rune = next(i for i in jafar.items if i.cost.count == 21000)
    assert rune.item.count == 2
    set_count(client, JAFAR_COINS, rune.cost.count)
    bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=rune.id),
                               pb.BuyShipmentItemResponse)
    assert delta_map(bought.inventory_delta) == {JAFAR_COINS: -21000, rune.item.item_id: 2}


async def test_convert_gems_to_currency_buys_the_missing_part_of_the_cost(client):
    """The client's buy-the-difference popup sends the full cost of what the player wants (currency_cost) and shows,
    prices and should get the part they lack: cost - owned (15,000 gold missing of a 20,000 cost shows 15 gems)."""
    set_count(client, GEMS, 100)
    set_count(client, GOLD, 5000)
    res = await client.call("convert_gems_to_currency",
                            pb.ConvertGemsToCurrencyRequest(currency_cost=20000, currency_item_id=GOLD),
                            pb.ConvertGemsToCurrencyResponse)
    assert delta_map(res.delta) == {GEMS: -15, GOLD: 15000}  # 0.001 gems per gold in the first tier
    assert item_count(player_of(client), GEMS) == 85 and item_count(player_of(client), GOLD) == 20000
    env = await client.call_raw("convert_gems_to_currency",
                                pb.ConvertGemsToCurrencyRequest(currency_cost=20000, currency_item_id=GOLD))
    assert env.response_code == pb.BAD_REQUEST and item_count(player_of(client), GEMS) == 85  # nothing missing


@pytest.mark.parametrize(("item", "missing", "gems"), [
    (GOLD, 1500, 1),  # 0.001 x 1500 = 1.5: the client shows 1, so 1 is charged (truncated, not rounded up)
    (GOLD, 2501, 2),
    (GOLD, 1, 1),  # at least 1
    (26, 52000, 246),  # float32 0.00475 x 52000 = 246.99998: 246, as the client shows
    (8595019443845334, 7, 7),  # no conversion row: the item's own gemConvertCost (1.0) per unit
])
async def test_gem_price_of_missing_currency_is_the_shown_price(client, item, missing, gems):
    set_count(client, GEMS, 1000)
    set_count(client, item, 300)  # owned: the request carries the full cost
    res = await client.call("convert_gems_to_currency",
                            pb.ConvertGemsToCurrencyRequest(currency_cost=300 + missing, currency_item_id=item),
                            pb.ConvertGemsToCurrencyResponse)
    assert delta_map(res.delta) == {GEMS: -gems, item: missing}


# --- daily quests --------------------------------------------------------------------------------


async def test_daily_quests_progress_claim_and_complete_all(client):
    from arcane_server.rpc import Session

    session = Session(client.public_id, game_of(client))
    assert inbox_store.refresh_daily_activities(session) is True
    assert inbox_store.refresh_daily_activities(session) is False  # once per day
    p = player_of(client)
    dailies = [a for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY]
    assert len(dailies) == len(inbox_store.DAILY_QUESTS)
    assert p.day_end_timestamp > 0

    first = dailies[0]
    early = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=first.definition_id))
    assert early.response_code == pb.BAD_REQUEST

    for q in inbox_store.DAILY_QUESTS:
        inbox_store.record_activity(session, q.kind, q.required)
    session.save()
    vip = False  # new accounts are not VIP
    for q in inbox_store.DAILY_QUESTS:
        res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=q.id), pb.ClaimActivityResponse)
        assert res.validated and res.definition_id == q.id
        want: dict[int, int] = {}
        for item_id, count, vip_only in q.rewards:
            if vip or not vip_only:
                want[item_id] = want.get(item_id, 0) + count
        assert delta_map(res.inventory_delta) == want
        if not vip:
            player_of(client).vip_expire_timestamp = inbox_store._now() + 86400  # VIP from the 2nd claim on
            vip = True
    assert not any(a.type == pb.DAILY_PLAYER_ACTIVITY for a in player_of(client).activities)

    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=inbox_store.COMPLETE_ALL_ID),
                            pb.ClaimActivityResponse)
    assert delta_map(res.inventory_delta) == dict(inbox_store.COMPLETE_ALL_REWARDS)
    gone = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=inbox_store.COMPLETE_ALL_ID))
    assert gone.response_code == pb.NOT_FOUND


# Every daily quest activity: (id, name, type, required
# value, sort order, deep link, rewards as (item, count, vip_exclusive))
OFFICIAL_DAILY_QUESTS = (
    (3584528924567838, 'DAILY_COMPLETE_HARD_NAME', 2, 3, 30, 3,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True), (31, 2, True)]),
    (805047373928124, 'DAILY_COMPLETE_HERO_NAME', 2, 3, 40, 3,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True), (31, 2, True)]),
    (4129999436174124, 'DAILY_OPEN_PACK_NAME', 2, 1, 50, 10,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True)]),
    (1034728672288131, 'DAILY_COMPLETE_GRANDARENA_NAME', 2, 1, 51, 24,
     [(30, 20, False), (31, 10, False), (6383990733381336, 250, False), (6383990733381336, 250, True)]),
    (1795859485178540, 'DAILY_COMPLETE_LOGIN_NAME', 2, 1, 55, 14,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True)]),
    (3828392954528029, 'PLAYER_ACTIVITY_BATTLE_5_NAME', 2, 5, 60, 3,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True)]),
    (6161851365152565, 'DAILY_COMPLETE_VILLAIN_NAME', 2, 3, 70, 3,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True), (31, 2, True)]),
    (1896051017321244, 'DAILY_SUPPLY_PURCHASE_NAME', 2, 1, 80, 9,
     [(30, 20, False), (13, 2000, False), (26, 100, False), (13, 2000, True), (26, 100, True), (31, 2, True)]),
    (3957030398550985, 'DAILY_COMPLETE_GRAND_NAME', 2, 3, 90, 3,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True), (31, 2, True)]),
    (8100329009199142, 'DAILY_COMPLETE_CHALLENGE_NAME', 2, 1, 100, 7,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True)]),
    (4229066509788420, 'DAILY_COMPLETE_TOWER_NAME', 2, 1, 120, 12,
     [(30, 20, False), (13, 200, False), (26, 100, False), (7164861292679830, 4200, False), (248562853627691, 100, False), (1548088886590623, 30, False), (1221031952295618, 10, False), (13, 200, True), (26, 100, True)]),
    (3773796326350098, 'DAILY_COMPLETE_CLUB_DUNGEON_NAME', 10, 1, 135, 29,
     [(30, 20, False), (13, 200, False), (26, 100, False), (13, 200, True), (26, 100, True)]),
)


# Daily quest rewards added later: SPEND GRAND ENERGY's Stamina Potions, CLIMB THE RANKS' gold (2022-07 daily quest
# video, player level 54)
LATER_REWARDS = {"grand_energy": ((inbox_store.STAMINA_POTIONS, 450, False),),
                 "tournament_battle": ((inbox_store.GOLD, 1000, False), (inbox_store.GOLD, 1000, True))}


def test_later_daily_quest_rewards():
    """SPEND GRAND ENERGY gives 450 Stamina Potions (Summoner Showdown's "obtained from Daily Quests"), CLIMB THE RANKS
    1,000 gold and VIPs another 1,000, as a 2022-07 daily quest video shows them."""
    from arcane_server.handlers import summoner_showdown as ss

    assert inbox_store.STAMINA_POTIONS == ss.STAMINA_ITEM
    by_kind = {q.kind: q for q in inbox_store.DAILY_QUESTS}
    for kind, later in LATER_REWARDS.items():
        assert set(later) <= set(by_kind[kind].rewards), kind


def test_daily_quests_match_the_official_server():
    """Every daily quest has its id, count, sort order, deep link and rewards."""
    official = {i: pb.PlayerActivity(definition_id=i, name=name, type=t, required_value=req, sort_order=order,
                                     deep_link_location=link,
                                     rewards=[pb.InventoryItem(id=r, count=n, vip_exclusive=v) for r, n, v in rewards])
                for i, name, t, req, order, link, rewards in OFFICIAL_DAILY_QUESTS}
    ours = {q.id: q for q in inbox_store.DAILY_QUESTS + inbox_store.OPTIONAL_QUESTS}
    checked = set()
    for q in ours.values():
        a = official.get(q.id)
        if a is None:
            continue
        mine = inbox_store._quest_activity(q, 1, 70)
        if q.kind == "grand_energy":  # the known value is from before 2021-10 (3 battles); now an energy amount (ours)
            mine.required_value = a.required_value
        assert (mine.name, mine.type, mine.required_value, mine.sort_order, mine.deep_link_location) == (
            a.name, a.type, a.required_value, a.sort_order, a.deep_link_location), q.kind
        later = LATER_REWARDS.get(q.kind, ())  # rewards added later
        assert [(r.id, r.count, r.vip_exclusive) for r in mine.rewards if (r.id, r.count, r.vip_exclusive) not in later] \
            == [(r.id, r.count, r.vip_exclusive) for r in a.rewards], q.kind
        checked.add(q.kind)
    # only DAILY_COMPLETE_ARENA and four optional quests have no reference values
    assert {q.kind for q in ours.values()} - checked == {"pvp_battle", "pvp_win", "ascension_energy", "inferno_energy",
                                                          "inferno_energy_gift"}
    login = ours[1795859485178540]
    assert (login.sort_order, login.deep_link_location) == (55, 14)
    expedition = next(q for q in inbox_store.OPTIONAL_QUESTS if q.kind == "expedition_battle")
    assert (expedition.id, expedition.required, expedition.sort_order, expedition.deep_link_location) == (
        3773796326350098, 1, 135, 29)


async def test_quests_handed_out_from_an_older_table_are_conformed_keeping_progress(client):
    from arcane_server.rpc import Session

    session = Session(client.public_id, game_of(client))
    inbox_store.refresh_daily_activities(session)
    p = player_of(client)
    login = next(a for a in p.activities if a.name == "DAILY_COMPLETE_LOGIN_NAME")
    login.sort_order, login.deep_link_location, login.current_value = 5, 0, 1
    exp = next(a for a in p.activities if a.name == "DAILY_COMPLETE_CLUB_DUNGEON_NAME")
    exp.definition_id, exp.required_value, exp.sort_order = 9100000000000003, 3, 220
    session.save()
    assert inbox_store.refresh_daily_activities(session) is True
    login = next(a for a in p.activities if a.name == "DAILY_COMPLETE_LOGIN_NAME")
    assert (login.sort_order, login.deep_link_location, login.current_value) == (55, 14, 1)
    exp = next(a for a in p.activities if a.name == "DAILY_COMPLETE_CLUB_DUNGEON_NAME")
    assert (exp.definition_id, exp.required_value, exp.sort_order, exp.deep_link_location) == (3773796326350098, 1, 135, 29)
    assert inbox_store.refresh_daily_activities(session) is False


async def test_optional_daily_quests(client):
    """Optional quests: PvP wins (gold, 20k at 61+, VIP +10k), Ascension, Club Expedition, free Inferno energy;
    not needed for the complete-all chest."""
    from arcane_server.rpc import Session

    session = Session(client.public_id, game_of(client))
    p = player_of(client)
    p.level = 70
    del p.activities[:]
    state = inbox_store._load_state(session.game, session.public_id)
    state.pop("daily_day", None)
    inbox_store._save_state(session.game, session.public_id, state)
    inbox_store.refresh_daily_activities(session)
    optional = {a.definition_id: a for a in p.activities if a.type == pb.DAILY_OPTIONAL_ACTIVITY}
    assert set(optional) == {q.id for q in inbox_store.OPTIONAL_QUESTS}
    pvp = next(q for q in inbox_store.OPTIONAL_QUESTS if q.kind == "pvp_win")
    assert [(r.id, r.count, r.vip_exclusive) for r in optional[pvp.id].rewards] == [(GOLD, 20000, False), (GOLD, 10000, True)]
    for q in inbox_store.DAILY_QUESTS:
        inbox_store.record_activity(session, q.kind, q.required)
    assert any(a.definition_id == inbox_store.COMPLETE_ALL_ID for a in p.activities)
    for q in inbox_store.DAILY_QUESTS:
        await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=q.id), pb.ClaimActivityResponse)
    # complete-all is ready although no optional quest is done
    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=inbox_store.COMPLETE_ALL_ID),
                      pb.ClaimActivityResponse)
    inbox_store.record_activity(session, "pvp_win", pvp.required)
    session.save()
    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=pvp.id), pb.ClaimActivityResponse)
    assert delta_map(res.inventory_delta) == {GOLD: 20000}  # not VIP


async def test_optional_quests_join_a_set_handed_out_earlier_today(client):
    from arcane_server.rpc import Session

    session = Session(client.public_id, game_of(client))
    inbox_store.refresh_daily_activities(session)
    p = player_of(client)
    keep = [a for a in p.activities if a.type != pb.DAILY_OPTIONAL_ACTIVITY]
    del p.activities[:]
    p.activities.extend(keep)
    state = inbox_store._load_state(session.game, session.public_id)
    state.pop("optional_day")
    inbox_store._save_state(session.game, session.public_id, state)
    before = [a.definition_id for a in p.activities]
    assert inbox_store.refresh_daily_activities(session) is True
    assert [a.definition_id for a in p.activities][:len(before)] == before
    assert sum(a.type == pb.DAILY_OPTIONAL_ACTIVITY for a in p.activities) == len(inbox_store.OPTIONAL_QUESTS)


async def test_claiming_free_inferno_energy_completes_its_optional_quest(client):
    import time

    from arcane_server import game as g

    inferno = 3701683338706488
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = player_of(client)
    t = g.energy_tracker(p, inferno)
    del t.daily_gifts[:]
    t.daily_gifts.add(start_timestamp=int(time.time()) - 10)  # a gift window open now
    await client.call("claim_energy_gift", pb.ClaimDailyEnergyGiftRequest(energy_item_id=inferno),
                      pb.ClaimDailyEnergyGiftResponse)
    q = next(q for q in inbox_store.OPTIONAL_QUESTS if q.kind == "inferno_energy_gift")
    a = next(a for a in player_of(client).activities if a.definition_id == q.id)
    assert a.current_value == a.required_value == 1


async def test_daily_gear_bundles_follow_the_weekday(client, monkeypatch):
    """The 2023-07 gear tab schedule: health & speed bundles Mon-Wed, offense & defense Thu-Sun."""
    from arcane_server import store_gear

    monday, thursday = 1794873600 + 12 * 3600 - 86400, 1795132800 + 12 * 3600  # 2026-11-16 Mon / 11-20 Fri 12:00 UTC
    names = lambda st: {it.name_key for t in st.tabs for it in t.items if store_gear.is_gear_bundle(it)}  # noqa: E731
    monkeypatch.setattr(inbox_store, "_now", lambda: monday)
    mon = names(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    assert mon == {n for n, days in store_gear.SCHEDULE.items() if 0 in days} and "STORE_ITEM_DAILY_GEAR_HEALTH_NAME" in mon
    monkeypatch.setattr(inbox_store, "_now", lambda: thursday)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert names(store) == {n for n, days in store_gear.SCHEDULE.items() if 3 in days}
    assert not any(special_offers.is_offer(it.id) for t in store.tabs for it in t.items if store_gear.is_gear_bundle(it))
    offense = by_name(store, "STORE_ITEM_DAILY_GEAR_OFFENSE_NAME")
    give(client, GEMS, 500)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=offense.id), pb.BuyStoreItemResponse)
    assert delta_map(res.inventory_delta)[GEMS] < 0
    monkeypatch.setattr(inbox_store, "_now", lambda: monday)
    off_day = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=offense.id))
    assert off_day.response_code == pb.NOT_FOUND


async def test_first_time_bonus_gem_pack_is_offered_once(client):
    """The first-time bonus gem packs are sold once each; afterwards only the plain pack of that size is offered."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    bonus = next(it for it in store_items(store).values() if it.name_key == "STORE_ITEM_GEMS_100_BONUS_NAME")
    assert inbox_store.is_first_time_bonus(bonus)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=bonus.id), pb.BuyStoreItemResponse)
    assert delta_map(res.inventory_delta)[GEMS] == 19640  # 15,710 + 3,930 first-time bonus
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert bonus.id not in store_items(store)
    plain = [it for it in store_items(store).values() if inbox_store._is_gem_pack(it) and not inbox_store.is_first_time_bonus(it)]
    assert any(it.item_counts[0].count_min == 15710 for it in plain)  # the plain 15,710 pack stays
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=bonus.id))
    assert again.response_code != pb.OK


async def test_first_time_bonus_bought_before_the_rule_stays_hidden(client):
    """A first-time bonus pack claimed before the once-only rule (only its daily count was stored) is not offered again."""
    from arcane_server.rpc import Session

    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    bonus = next(it for it in store_items(store).values() if inbox_store.is_first_time_bonus(it))
    session = Session(client.public_id, game_of(client))
    state = inbox_store._load_state(session.game, session.public_id)
    state.setdefault("day_count", {})[str(bonus.id)] = {"day": 0, "n": 1}  # the old record
    inbox_store._save_state(session.game, session.public_id, state)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert bonus.id not in store_items(store)


def test_a_mail_must_fill_every_placeholder_of_its_texts(server):
    """The client shows string.Format(text, additional_parameters): a {0} without its parameter would show raw, so
    send_inbox_message refuses a count that does not match the English subject / body."""
    from arcane_server.app import GAME
    from arcane_server.handlers.inbox_store import send_inbox_message

    game = server.server.app[GAME]
    keys = dict(subject_key="CLUB_SUPPORT_FULFILLED_PVEENERGY_INBOX_SUBJECT",
                body_key="CLUB_SUPPORT_FULFILLED_PVEENERGY_INBOX_BODY")  # "{0} responded to your Club Support request"
    with pytest.raises(RuntimeError, match="uses \\[0\\], given 0"):
        send_inbox_message(game, "P1", **keys)
    with pytest.raises(RuntimeError, match="given 2"):
        send_inbox_message(game, "P1", **keys, additional_parameters=["a", "b"])
    send_inbox_message(game, "P1", **keys, additional_parameters=["Player1"])
    with pytest.raises(RuntimeError, match="are text keys"):  # the client would show the key itself
        send_inbox_message(game, "P1", **keys, additional_parameters=["PVPRANK_202_SILVER01_NAME"])
    send_inbox_message(game, "P1", **keys, additional_parameters=["PVPRANK_202_SILVER01_NAME"], player_names=True)


# --- lifetime packs, Passholder XP packs ---------------------------------------------------------------------------

T0 = 1_800_000_000  # a fixed game time (the 2020 packs are permanent, no event window needed)
LIFETIME_PACKS = {2975950631570213: "STORE_ITEM_BUZZ_OUTFIT_NAME", 4829234578658716: "STORE_ITEM_TS2_BUZZ_NAME",
                  3076080180854682: "STORE_ITEM_TS2_WOODY_NAME", 6511292886996159: "STORE_ITEM_TS2_JESSIE_NAME"}
WOODY = 3076080180854682
XP_PACKS = ("STORE_ITEM_PASSHOLDER_XP_SMALL_NAME", "STORE_ITEM_PASSHOLDER_XP_MEDIUM_NAME",
            "STORE_ITEM_PASSHOLDER_XP_LARGE_NAME")


def all_store_items(store: pb.StoreResponse) -> dict[int, pb.StoreItem]:
    return {it.id: it for t in store.tabs for it in [*t.items, *(x for s in t.shelves for x in s.items)]}


def limits(it: pb.StoreItem) -> list[tuple[int, int, int]]:
    return [(d.granularity, d.count, d.remaining_purchases) for d in it.purchase_limits.purchase_data]


async def test_lifetime_packs_are_once_per_account(client, monkeypatch):
    """The 2020 packs limited to one per account keep that limit (they reset daily before, so a 50-token character
    bundle could be bought every day)."""
    monkeypatch.setattr(inbox_store, "_now", lambda: T0)
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    assert {i: items[i].name_key for i in LIFETIME_PACKS} == LIFETIME_PACKS
    for i in LIFETIME_PACKS:
        assert limits(items[i]) == [(pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY, 0, 1)]
    give(client, GEMS, 10 * items[WOODY].cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=WOODY), pb.BuyStoreItemResponse)
    assert [(d.count, d.remaining_purchases) for d in res.purchase_limits.purchase_data] == [(1, 1)]
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=WOODY))
    assert again.response_code == pb.BAD_REQUEST
    assert WOODY not in all_store_items(res.refreshed_store)  # used up for good: out of the store (store_limits)
    monkeypatch.setattr(inbox_store, "_now", lambda: T0 + 3 * 86400)  # days later: still used up
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    assert WOODY not in items
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=WOODY))
    assert again.response_code == pb.BAD_REQUEST


async def test_lifetime_pack_bought_while_it_reset_daily_counts(client, monkeypatch):
    """Bought before 2026-11-30, when the limit was served per day: only that day's count (day_count) was stored; it
    counts as the one purchase."""
    from arcane_server.rpc import Session

    monkeypatch.setattr(inbox_store, "_now", lambda: T0)
    session = Session(client.public_id, game_of(client))
    state = inbox_store._load_state(session.game, session.public_id)
    state.setdefault("day_count", {})[str(WOODY)] = {"day": 0, "n": 1}  # the old record
    inbox_store._save_state(session.game, session.public_id, state)
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    assert WOODY not in items  # used up for good: out of the store (store_limits)
    give(client, GEMS, 100_000)
    res = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=WOODY))
    assert res.response_code == pb.BAD_REQUEST


async def test_passholder_xp_packs_once_per_season(client, monkeypatch):
    """Every Passholder XP pack size: one per passholder season run (the original sold them for real money without a
    limit), again in the next season."""
    monkeypatch.setattr(inbox_store, "_now", lambda: T0)
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    packs = {it.name_key: it for it in items.values() if it.name_key in XP_PACKS}
    assert set(packs) == set(XP_PACKS) and all(P.is_xp_pack(it) for it in packs.values())
    give(client, GEMS, 100_000)
    for it in packs.values():
        assert limits(it) == [(P.XP_PACK_GRANULARITY, 0, 1)]
        res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id), pb.BuyStoreItemResponse)
        assert limits(res) == [(P.XP_PACK_GRANULARITY, 1, 1)]
        again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id))
        assert again.response_code == pb.BAD_REQUEST
    nxt = P.current_slot(game_of(client), T0).end + 1  # the next season run
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    for it in packs.values():  # OUT OF STOCK, its buy button on a cooldown to the next season (store_limits)
        assert items[it.id].purchase_limits.limit_elapsed_timestamp == nxt
    monkeypatch.setattr(inbox_store, "_now", lambda: nxt)
    items = all_store_items(await client.call("store", pb.StoreRequest(), pb.StoreResponse))
    for it in packs.values():
        assert limits(items[it.id]) == [(P.XP_PACK_GRANULARITY, 0, 1)]
        await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id), pb.BuyStoreItemResponse)


async def test_a_message_ending_at_a_set_time_expires_exactly_then(client, server, monkeypatch):
    """send_inbox_message(expires_at=END) keeps END even when the clock ticks while sending (it used to be ttl_s=END - now
    read once by the caller and once inside: a second later at a tick, which made the raid mail test flaky)."""
    game = server.app[GAME]
    ticks = iter(range(1_800_000_000, 1_800_000_100))
    monkeypatch.setattr(inbox_store, "_now", lambda: next(ticks))
    end = 1_800_086_400
    mid = inbox_store.send_inbox_message(game, client.public_id, subject_key="RAID_INBOXMESSAGE_URSULA_STARTED_SUBJECT",
                                         body_key="RAID_INBOXMESSAGE_URSULA_STARTED_BODY", expires_at=end)
    (stored,) = inbox_store._conn(game).execute(
        "SELECT message FROM inbox_message WHERE public_id=? AND id=?", (client.public_id, mid)).fetchone()
    assert pb.InboxMessage.FromString(stored).expiry_timestamp == end


def test_no_message_computes_its_ttl_from_an_end_time():
    """Rule as a check: a message that ends at a set time passes expires_at=<end>, not ttl_s=<end> - now."""
    import re

    from arcane_server.config import PROJECT_ROOT

    bad = [f"{p.relative_to(PROJECT_ROOT)}:{i}" for p in (PROJECT_ROOT / "src").rglob("*.py")
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"ttl_s=[^<]*-\s*now\b", line)]
    assert not bad, ("pass expires_at=<end> to send_inbox_message instead of ttl_s=<end> - now: the clock can tick "
                     f"between the caller's now and the one inside, and the message ends a second late: {bad}")
