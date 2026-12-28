## What's new in 0.16.21

From players' screenshots of the original game, thank you!

- Summoner Showdown's season has the original's two leaderboards: your contest group (the 67 players closest in power)
  and the global one, each with its own rewards at the season's end. Global 1st pays 35 Delta Runes, 65 Gamma Runes,
  4 Maleficent tokens, 5,000,000 gold and the platinum frame. Ranks the screenshots don't show are estimates.
- Damage leaderboard contests pay Delta and Gamma Runes for global ranks instead of gems; the Oceanic one also gives
  Maui and Gramma Tala tokens.
- Every leaderboard contest shows the rewards it pays: ranks 5-10, 12-25 and so on showed the next, smaller tier. The
  rewards you received were right.
- Three more bundles in the store's rotating offers: the Speed Stone Bundle, an Ability Runes Pack with Delta Runes and
  a Fantastic Friday Deal with 500,000 gold. The order of the rotation changes with them.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.21.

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
