## What's new in 0.16.26

- The Sensational Six: the enemies of each stage now follow videos of the original game.
  - Daisy Duck vs Jafar: Jafar with cobras and Menacing Cave Guardians, five to eight enemies. This one is harder than
    before.
  - Goofy vs Scar: Scar with Bone Skull Hyenas and two kinds of Hyena, five or six enemies, and more when Scar calls them.
  - Donald Duck vs Hades: Hades with two Steel Clan Robots, and two Imps on Hades' first turn (they were never
    summoned before).
  - Jafar, Scar and Hades use their abilities in the fixed order the game has for them, at every AI level.
  - Sensational Scuffle: the two grey beasts next to Pete are Robot Dogs (they were Menacing Cave Guardians).
  - Prestige: Sensational Scuffle: opens with Pete and nine others: Lonesome Ghosts, Robot Dogs, Weasels and Imps.
  - Stages without a video use the line-up of the nearest one that has a video.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.26.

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
