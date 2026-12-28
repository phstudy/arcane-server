## What's new in 0.16.24

From players' screenshots, thank you!

- Passholder leaderboard contest: the rank rewards follow the original boards, and it has its global and club boards.
  1st in the contest group gets 5,000 Passholder Coins, 50 Gamma, 75 Beta and 250 Alpha Runes; 1st on the global board
  1,000 gems, 5,000,000 gold and 10,000 Passholder Coins. Ranks we have no screenshot of are our estimate.
- Store: the Pumbaa Pack is back, 1,000 gems for 5-330 Pumbaa tokens. How often each amount drops is our estimate, here
  and in the pigment packs.
- Store: the Vermillion Pigment Pack (400 gems for 50-500) and the Cerulean Pigment Pack (600 gems for 25-250) are
  back, each up to 5 times a day.
- Special offers: the Pumbaa Bundle is 3,000 gems with 50 Pumbaa tokens (5,000 gems with 80 before), and the Pumbaa
  Energy Bundle has 1,500 of each energy (1,600 before).

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.24.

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
