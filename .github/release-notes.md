## What's new in 0.6.0

Club Conquest: server-played members now defend with the classic line-ups players used, the stronger ones more often:
the Sensational Six (Mickey, Donald, Minnie, Daisy, Hercules), a Villains squad, and a squad for each mutator category
(Mythical, Princess, Onward, Tech, Oceanic, Toy Story). Each mutator node gets its own category's squad, other nodes a
Sensational Six and a Villains squad; who fields them and how changes from war to war.

Club Conquest, single-player and the offline app: the defenses you set carry over to the next war, on the same nodes,
so you no longer set them up again every war. Multiplayer servers keep the original rule;
`ARCANE_CLUB_WAR_KEEP_DEFENSES=0` turns it off.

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
