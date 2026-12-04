# Live content

Some of what the client shows was decided by the original servers from day to day: themed PvP seasons, teaser tiles
in the events list, home carousel cards. Neither the client nor its data say what they were, so the server ships
these files empty and nothing shows until an operator fills them. They live in `content/live/` and are read by
`src/arcane_server/live_content.py`; the server checks them at startup and refuses to start when one does not parse.

Times are game time: epoch seconds of the game calendar (the same as real time unless a game speed or a frozen
calendar is set, see [settings](settings.md)). An `end` (or `end_timestamp`) of 0 never ends. Messages are protobuf
JSON with the protocol's field names (`proto/serverproto.proto`); 64-bit numbers may be written as strings.
Asset values are `<bundle>/<asset>` paths of the client's content set, text values localization keys.

## `pvp_takeovers.json`: themed PvP seasons

```json
{"takeovers": [
  {"begin": 1767225600, "end": 1767830400,
   "home": {"home_pvp_asset": "<bundle>/<texture>", "pvp_pack_asset": "<bundle>/<texture>"},
   "lobby": {"left_banner_asset": "...", "left_banner_text": "<LOC_KEY>",
             "right_banner_asset": "...", "right_banner_text": "<LOC_KEY>",
             "lobby_asset": "...", "pack_asset": "..."},
   "pack_items": [123]}
]}
```

While one runs (the first whose window holds the time):

- `home` is the PvP home tile and mode list (`HomePvpResponse`): the tile art and the daily PvP pack art.
- `lobby` is the PvP lobby's banners, their texts and the pack art (`PvpLobbyResponse`).
- PvP Arena and Summoner Showdown results show `home.pvp_pack_asset` on their reward widget.
- An item listed in `pack_items` gets the FIND popup's arena pack row with that art.

Empty fields keep the client's own art. The content set has art for such seasons in its
`icons_scheduled_events_pvp_*` bundles.

## `info_events.json`: info tiles in the events list

```json
{"info_events": [
  {"content_id": "1", "event_group_id": "0", "begin_timestamp": "1767225600", "end_timestamp": "1767830400",
   "name": "<LOC_KEY>", "image": "<bundle>/<texture>", "sort_order": "400",
   "showcase_items": ["123"], "deep_link_location": "10", "deep_link_sublocation": "<store item id>"}
]}
```

Each entry is an `InfoEvent`, listed while its window holds the time. `deep_link_location` takes the client's deep
link locations (10 = store, 27 = store tab, 8 = events, ...); a store link should name a store item the server sells.

## `carousel.json`: home carousel cards

```json
{"custom_items": [
  {"name_key": "<LOC_KEY>", "image_path": "<bundle>/<texture>", "deep_link_location": 8,
   "deep_link_sublocation": "", "priority": 1, "expiry": "1767830400"}
]}
```

Each entry is a `CarouselCustomItem`, shown beside the store's cards until `expiry` (0: always).

## `event_store_tabs.json`: an event group's store tab

```json
{"event_group_store_tabs": {"<event group id>": 123}}
```

The store tab id an event group's screen links to (`EventGroup.store_deep_link_tab_id`).

## `achievements.json`: the Quests screen's Lifetime tab

```json
{"achievements": [
  {"kind": "open_pack",
   "activity": {"definition_id": "9300000000000001", "name": "<LOC_KEY>", "description": "<LOC_KEY>",
                "required_value": "100", "sort_order": "10", "deep_link_location": "10",
                "rewards": [{"id": "31", "count": "50"}]}}
]}
```

Each `activity` is an extra operator-defined `PlayerActivity` shown on the Lifetime tab alongside the built-in
lifetime quests (`content/home/lifetime_quests.json`); `kind` is the daily quest kind that progresses it
(`DAILY_QUESTS` / `OPTIONAL_QUESTS` in `handlers/inbox_store.py`: `daily_login`, `campaign_battle`, `pvp_battle`,
`open_pack`, ...). Progress counts from the day it is added; each is claimed once per account. Use definition ids
no other quest uses.
