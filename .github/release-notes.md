## What's new in 0.14.0

- The computer opponent plays harder at "high": it now looks 4 turns ahead (was 1). Every level uses the same
  search inside the battle script, so mid and high play the same way on every server and in the offline app.
- Offline app: built with arcane-patcher 0.9.0 or later, its PvP-kind battles (PvP Arena, King of the Hill, Club
  Wars, Summoner Showdown) run on a battle server inside the app with the original engine, so leaderboard contests
  get the real damage of a PvP battle instead of an estimate.
- Hosts: battle servers no longer need V8 (`--extra lookahead` is gone); the battle engine can also be the engine
  library loaded in process (`ARCANE_ENGINE_CMD=native:<path>`), and `ARCANE_BATTLE_CHILD=1` starts the battle server
  with the game server.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens (an app built before 0.9.0 keeps its local battles and the estimate). Hosts: update to 0.14.0.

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
