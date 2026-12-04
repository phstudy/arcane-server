## What's new in 0.4.0

The store sells the event chests of eight story events again, each while its event runs: Seeing Spots (Glamorous
Chest), Scar's Lair (Lion King Chest), Gizmo's Tech Training (Circuit Chest), Heart and Fang (Kumandra Chest), To
Infinity (Interstellar Chest), Pirates of the Caribbean (Buccaneer's Chest), Supers Collide (Super Chest) and The
Queen's Clash (Heart Chest). The coins these events give have something to buy again. (#10)

Club members played by the server now chat in English in club chat: they answer you, welcome new members and now and
then say something of their own, a few lines at most, never a flood. A club you create fills up with them over time,
up to 50 members: an open club takes them in, a club that takes requests gets join requests for you to approve, an
invite-only club is left alone, and a member you kick does not come back. This is on in single-player and in the
offline app, off on multiplayer servers; `ARCANE_AI_CHAT=0` turns the chat off.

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
