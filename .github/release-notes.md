## What's new in 0.16.23

From players' screenshots and charts, thank you!

- Club Expedition: the club milestones give the original's rewards, 15 of them on tiers 8 and 9 and 12 on the others (8
  before). All of tier 9's: 850,000 gold, 30 Gamma and 25 Delta Runes, 100 Ultimate Chest Tokens, 10 Kida tokens, and
  Grand, Club and Passholder Coins. Clearing the whole board still earns every one. Tiers 1-5 and the points needed from
  the fourth milestone on are our estimate.
- Leaderboard contests: the rank rewards follow the original boards. 1st in a character contest's group gets 25 tokens
  of the character, 50 Gamma and 150 Beta Runes and 3,000 Passholder Coins. Club boards give Grand Energy, Campaign
  Energy and Club Coins instead of gems. Ranks we have no screenshot of are our estimate.
- Character contests (Bruno, Pepa, Tiana, Miguel and the others) have their global board: 500 gems, 5,000,000 gold and
  330 tokens of the character for 1st. The global boards of damage and character contests also pay ranks below 100.
- Maleficent's contest has no club board, as in the original.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.23.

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
