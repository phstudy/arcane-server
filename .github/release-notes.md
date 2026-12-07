## What's new in 0.11.0

**Summoner Showdown**
- The SHOWDOWN STORE is back: the lobby's store button sells a pack for each character of the season's roster, 10
  tokens for 900 gems, 5 a season, until the season ends. The order of the packs is ours.
  ([#17](https://github.com/phstudy/arcane-server/issues/17))
- Stamina Potions can be earned again: the Club Exchange and the Tournament Exchange sell 100 for 500 Club Coins /
  700 Tournament Coins, restocked with each exchange refresh, and the daily quest Spend Grand Energy gives 450.
- The 8th refresh of a character costs 150 Stamina Potions (was 200).
- The daily quest Climb the Ranks also gives 1,000 gold (VIP another 1,000).

**Raids**
- Siege on Olympus: characters that survive a titan's defeat can fight the next titan.
  ([#19](https://github.com/phstudy/arcane-server/issues/19))
- Siege on Olympus: server-played clubmates hit the titan your club leader last started a battle on, and no longer
  damage the Rock Titan's body: it shows as down only once its heads are. Raids already stuck like this are corrected
  when loaded. ([#15](https://github.com/phstudy/arcane-server/issues/15))

**Battles**
- Only the squad's leader brings its leader ability into a battle, as in the original; every character's was in
  effect before.
- Eight bugs in the game's battle script that crashed or hung a battle are fixed (Donald Duck's cleanse, the Beast
  against Genie Jafar's Hourglass, Belle's reflect, a Winnie the Pooh special, two Hourglasses, an Imposter of
  Trigger's Tower, Rapunzel's heal and Baymax's damage share).

**Also**
- Daily login: the 31st of a month no longer reopens the calendar on every return home.
  ([#16](https://github.com/phstudy/arcane-server/issues/16))
- Club Conquest: server-played clubmates open with a wave of attacks and keep attacking every 10 minutes, focus on
  damaged front-line nodes, keep a node under attack for a few minutes before the result, and announce their wins in
  club chat.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.11.0.

## Arcane Play: download and play

For players. Download the file for your computer:

| System | Download |
| --- | --- |
| Windows 10 / 11, x64 | `arcane-play-VERSION-windows-x64.exe` |
| macOS 11 or later, Apple silicon | `arcane-play-VERSION-macos-arm64.zip` |
| macOS 11 or later, Intel | `arcane-play-VERSION-macos-x64.zip` |
| Linux x64 / arm64 | `arcane-play-VERSION-linux-x64.tar.gz` / `-linux-arm64.tar.gz` |

The first time, it asks for two files of your own: your APK of the v29 client and your content set. After that,
open it and play; updating to a newer Arcane Play keeps your account and progress. See
[Arcane Play](https://github.com/phstudy/arcane-server#arcane-play-download-and-play) in the README.

## Arcane Server: host it

For hosts running the server themselves: the source code of this tag, `cas_jit-<platform>-VERSION` (the battle
engine helper; `tools/battle_host.py setup` downloads it) and `arcane-server-android-VERSION.zip` (the server the
patcher's offline variant embeds). See [Arcane Server](https://github.com/phstudy/arcane-server#arcane-server-host-it)
in the README.

`arcane-server-update.json` lets the patcher's offline app update its server to this one by itself: an offline app
built with arcane-patcher MIN_APP or later does it the next time its setup screen opens; an older one keeps its server
until it is rebuilt with the current arcane-patcher.

Questions and help: [the community Discord](https://discord.gg/KCTzcPcZcz).

`SHA256SUMS.txt` lists every file's sha256.
