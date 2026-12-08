## What's new in 0.13.0

**The computer can play stronger**
- A new setting, `ARCANE_AI_LEVEL`, picks how the computer plays its side: `original` (the game's own AI), `ml`, `mid`
  or `high`. It plays campaign, event, tower and club dungeon enemies, and the defending squad of PvP battles; raid
  and expedition bosses play as before.
- The offline app plays at `mid` once its server is updated. A hosted server and Arcane Play stay at `original`
  unless you set it ([Settings](https://github.com/phstudy/arcane-server/blob/main/docs/settings.md)).
- Measured with the same maxed squad on both sides, the PvP defender wins 49% (`original`), 62% (`ml`), 68% (`mid`)
  and 80% (`high`) of battles. In PvE battles, a player 25 levels below the enemies wins 74%, 68%, 65% and 63%.
- Hosts: `mid` and `high` on the battle server need its JavaScript engine (`uv sync --extra lookahead`; Arcane Play
  and the Docker image have it). Without it the battle server refuses to start at those levels.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.13.0.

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
