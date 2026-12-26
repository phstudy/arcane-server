## What's new in 0.16.15

- Club Conquest: the reward chests now hold what the original's did: Peter Pan, Wendy and Smee tokens, gear materials
  (a higher tier the stronger your club, T7 from 2.5 million total power), Level Up Potions, Ability Runes, and more
  gold and Club Coins; 1st place also gets 100 Ultimate Chest tokens. Every registered member gets the same chest, in
  the losing club too. Gems are no longer in the chests, as in the original.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.15.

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
