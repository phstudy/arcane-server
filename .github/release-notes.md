## What's new in 0.15.2

- Arcane Play: it brings the browser client 0.1.1. Refreshing the page goes straight back into the game; the
  Villains campaign map scrolls back to its first map; Evil Queen and every other character that changes form shows
  the new form; the boss banner names the new boss; spells show their effects in battle; the daily login's calendars
  can all be opened (#24). See arcane-web's [0.1.1 release](https://github.com/phstudy/arcane-web/releases/tag/v0.1.1).
- Store: special offers and Mystic Leap bundles have their own tab in the store again, so an offer that popped up on
  the home screen can be found there afterwards (#24).
- Quests: lifetime quests that follow your progress (reach a level, own heroes, villains or spells, add friends, and
  so on) update as soon as you get there. Before, a finished one could still show as unfinished and CLAIM was
  refused.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.15.2.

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
