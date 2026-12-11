## What's new in 0.15.1

- Campaign map chests: on accounts imported from a save (and other accounts that did not start with the tutorial),
  the chest at the end of a map stayed locked after every battle of the map was won. It now opens right after the
  map's last battle; a chest still locked on a map you already finished opens at your next login. This covers every
  campaign.
- Bonus drop days: winning on a node with the BONUS banner now gives double (triple) what dropped, in a played
  battle and in Auto Win alike. The bonus used to be a separate chance roll, so a battle often gave just one piece.
- Bonus drop days: 2x gear days now show the game's own 2X gear text instead of the general bonus text, and 3x gear
  days the general bonus text instead of the 2X one.
- Gear materials (extracts, binders, reagents) dropped in battles now drop as often as gear of the same tier: 36% for
  tiers 1-6 (they dropped at 25%).

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.15.1.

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
