# Settings

The two profiles (`ARCANE_PROFILE`) set the defaults of every toggle; `ARCANE_<NAME>` (upper case) overrides one.
`single` is what the offline variant runs on the phone (one player, conveniences on); `multiplayer` follows the
standard rules for a shared server.

| Toggle | single | multiplayer | What it does |
| --- | --- | --- | --- |
| `vip_forever` | `False` | `False` | everyone is VIP forever (game.py); off: VIP is the 30-day card (vip.py) |
| `gem_priced_real_money_packs` | `True` | `True` | real-money packs, VIP cards and passholder passes cost gems, gem packs are free once a week, the 2020 limited offers are permanent; off: all hidden, nothing to pay real money with (inbox_store, vip, passport) |
| `free_passport_passes` | `False` | `False` | every passholder season grants the Gold and Platinum passes; off: bought for gems in the store, also in multiplayer (passport, inbox_store) |
| `free_packs_no_cooldown` | `False` | `False` | free packs never cool down; off: 24 h large / 4 h medium, ad pack 10 a day (inbox_store) |
| `raid_attempts_refresh_s` | `600` | `0` | raid attempts, heroes, spells refill every N s; 0: at midnight in the club leader's time zone (raids.py) |
| `club_war_keep_defenses` | `True` | `False` | a Club Conquest's own defenses carry over to the next war, on the nodes they held; off: set up again for every war, as in the live game (club_war) |
| `heroic_daily_refresh` | `True` | `False` | a heroic raid tier's used heroes and spells come back at midnight in the club leader's time zone; off: never, as in the live game (raids.py) |
| `server_played_friends` | `True` | `False` | server-played players are seeded as friends, accept, invite and send gifts (friends.py) |
| `no_cooldowns` | `False` | `False` | no cooldown between event battles, KOTH attacks, club item requests, after a won raid tier; no 2 h KOTH defensive shield (events, pvp, clubs, raids) |
| `skip_tutorial` | `False` | `False` | new accounts start with the tutorial already skipped, as after skip_tutorial (tutorial.py) |
| `server_played_club_members` | `True` | `False` | server-played club members donate, answer requests, earn raid tickets, hit raid bosses at the pace of an active full club (their damage counts toward the club's raid milestones; the final 1% is the player's), play the club expedition board (toward marked rooms, else the floor boss, left at 10% for the player, then the lower floors' open rooms), take part in the club quests (a full club reaches every top tier), earn tower event XP for the club milestones (clubs, raids, expeditions, club_quests, tower_club) |
| `club_war_always_on` | `False` | `False` | a club war is always running, starting in BATTLE, its opener registered; off: Monday and Thursday 10:00 Pacific, members register with REGISTER for each war (club_war) |
| `club_war_clubs` | `2` | `2` | clubs per Club Conquest war: 2 (the 1v1 format, 2021-11 to the end) or 3 (the older format); a war keeps the format it started with (club_war) |
| `club_war_min_members` | `False` | `True` | a club takes part in a Club Conquest only with gamedata minClubMembers (10) registered players at matchmaking, else it sits the war out (the client's CLUB_WAR_REGISTER_NOT_ENOUGH_MEMBERS notice); off: any club takes part (club_war) |
| `club_war_human_opponents` | `False` | `True` | clubs with human members are matched against each other into one shared Club Conquest (a server-played club only when no human club is left); off: the opponent is always a server-played club (club_war) |
| `club_dungeon` | `True` | `True` | the club dungeon is open at player level 10 next to club expeditions (its earlier unlock rule, served in the gamedata); off: locked for good, as the last client release has it (club_dungeon, served_gamedata) |
| `email_connect` | `False` | `False` | Settings > EMAIL: the EMAIL button and the email verification service (email_connect.py), keeping no address (only whether one was verified); off: the button is hidden as for a locked feature (EMAIL_CONNECT never unlocks), the service answers 404, no PIN, sign-up gift or monthly bonus mail. `ARCANE_EMAIL_CONNECT=on` turns it on |
| `expedition_season_s` | `1209600` | `604800` | club expedition season length (expeditions.py; weekly by default, gamedata clubDungeonDurationS) |
| `expedition_floor_unlock_s` | `0` | `86400` | each expedition floor's unlock timer after the previous floor's (24 h by default); 0: all at once |
| `expedition_battle_unit_cooldown` | `False` | `True` | characters used in expedition battles rest until the next day like deployed ones (standard rule) |
| `friend_gift_local_day` | `True` | `False` | the daily friend gift resets at the player's local midnight; off: at Pacific midnight for everyone, the standard rule (friends.py) |
| `special_offer_duration_s` | `345600` | `345600` | how long each rotating special offer is on sale (special_offers.py) |
| `lta_battle_phases` | `False` | `True` | Summoner Showdown closes for the regroup phase 0:00 - 7:30 AM PT (summoner_showdown.py) |
| `serve_client_files` | `True` | `False` | the server hands out the client's own files (asset bundles, gamedata, localization; News art from the bundles): the offline server on the phone does; a hosted server does not, the multiplayer app reads the player's own imported copy and gets only the server's gamedata changes (app.py) |
| `population_growth` | `current` | `strongest` | the generated players follow a human's collection power as a normal distribution (median = that human, sd 20%): up at most +15% a game day (at once to a followed human more than 15% stronger than the last one followed: an import, a switch to a stronger account), down at once, never below what the modes need to pick them as opponents (opponent_needs.py: e.g. a Summoner Showdown squad for every season a player could enter). current: the account that logged in last; strongest: the strongest human of the last 7 days; off (population_growth.py) |
| `server_played_lta_scores` | `True` | `False` | server-played players score on the Summoner Showdown leaderboards (summoner_showdown.py) |
| `flash_gift_ttl_s` | `86400` | `7200` | how long a flash gift mail (or a gift drop, at least its window) can be claimed after it drops (flash_gifts.py, gift_drops.py; standard: 2 hours) |
| `solo_club_rules` | `True` | `False` | the human player always leads their club, raids need no member count, no level gate to join a club or register for Club Conquest, no inactivity role changes, no week between new clubs; off: the standard club rules (clubs, raids, club_war) |
| `server_played_club_open_slot` | `True` | `False` | a full club shows one open slot to players looking to join; joining evicts its weakest server-played member, never a human (clubs) |
| `special_offer_slots` | `3` | `3` | special offers on sale at once, staggered: a new one every duration/slots (special_offers.py) |
| `inbox_reward_mail_only` | `False` | `False` | the inbox lists (and counts as unread) only mail with a reward still to claim (inbox_store._has_reward): announcements, claimed mail and mail whose attachments the client would not offer are kept, hidden while it is on, and back when it is turned off (inbox_store.py; the offline setup screen's "Inbox" choice) |
| `special_offer_popup` | `True` | `True` | the special offer popup on HOME (the home_screen placement): off: the offers are served without their popup placements, so the client never picks one for the popup; they stay in the store (special_offers.py; the offline setup screen's "Home popups" choice) |
| `passholder_upsell_popup` | `True` | `True` | the passholder pass reminder popup on HOME in a season's last 3 days (the home_screen placement): off: gamedata constants.passportSeasonUpsellVgpPlacementTriggers served empty; the passes stay in the store (served_gamedata.py; the offline setup screen's "Home popups" choice) |
| `game_speed` | `1` | `1` | the game clock runs N times real time, 1..7 (clock.py): everything time-based (schedules, seasons, daily resets, energy, VIP days, cooldowns, timers, raids) runs N times faster; multiplayer must be 1 |
| `ai_level` | `mid` | `original` | how strongly the computer plays: `original` (the stock AI), `ml` (ImitAi, an imitation model), `mid` (ImitAi searching inside the battle script: its 3 best options each tried 1 turn ahead), `high` (3 options tried 4 turns ahead, the tries knowing their casts' dice). Each level plays the same wherever the battle runs: on the client (its served script) and on every battle server. Campaign, event, tower and club dungeon enemies play ImitAi above `original` (raid and expedition bosses stay original). A PvP defender plays ImitAi above `original`: on the battle server, and on the client when it downloads the server's gamedata (`serve_client_files`). On the battle server each battle's randomness comes from its id under the battle secret, so the same battle plays the same on every host. Measured on maxed mirror matchups, the defender wins 62% (`ml`), 65% (`mid`), 75% (`high`) against the stock AI. PvE (132 battles, the player 25 levels below the enemies): the player wins 74% (`original`), 68% (`ml`), 65% (`mid`), 63% (`high`) |
| `ai_chat` | `True` | `False` | server-played club members chat in English in club chat (replies, welcomes, recruit greetings, occasional donation remarks and ambient lines; ai_social.py) with rate limits to prevent spam; off in multiplayer. With `server_played_club_members` and `solo_club_rules` on, 50 clubless free-agent AI players are added and player-created clubs recruit AI up to 50 members respecting club invite policy and level requirement (clubs.py) |

## The club dungeon (`club_dungeon`)

A deliberate difference from the last client release, on by default in both profiles. That release keeps the club
dungeon locked for good (its lockable feature's rule is NeverUnlock): club expeditions took its place at the end of
2021. With the toggle on, the server serves the feature's earlier rule, kept in the same gamedata
(`constants.lockableFeaturesLegacy`: open at player level 10, with its name and texts), in the gamedata it hands out
and in the gamedata delta, so every client sees the same rule, and it plays the dungeon next to the expeditions:

- 3 attempts a day, one more for a VIP (gamedata `vipPerks.cavernCrawlBonusAttempts`), and one bonus attempt a day
  once they are used up (granted on request: there are no ads).
- A battle pays its node's rewards (the win rewards, or the loss rewards on a loss); when the week is over, every
  member who fought in it gets by mail the reward group of the furthest node the club reached.
- The enemies of a won dungeon battle count for the club quest that counts defeated enemies, next to the
  expedition, campaign and tower enemies. Both modes pay club coins; each has its own leaderboards.

The last client release has no button that opens the dungeon (its screens and rules are all there): the browser
client shows the entries; other clients see the feature unlocked but need their own way in.
