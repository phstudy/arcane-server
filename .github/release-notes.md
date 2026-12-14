## What's new in 0.16.0

- PvP: the daily ARENA PACK on the PvP screens works. It used to stay locked on "NEXT IN:". Each day, PvP Arena and
  Summoner Showdown battles fill its 10 stars (3 for a win, fewer for a loss by how the battle went); at 10 stars tap
  it to open it: 10,000 gold and a token of each character or spell the current PvP season features. Friendly Brawls
  fill the FRIENDLY BRAWLS REWARD the same way. Both start over at your day's end.
- Tower Exchange: SPELLS PACK V can be opened and bought. Tapping it shows the pack's details (5 spell tokens, each
  one of the spells that exchange also sells); CONFIRM buys and opens it. Buying needs an app built with
  arcane-patcher 0.11.0 or later: in an app built with an older one, CONFIRM closes the game before anything is
  bought, so rebuild it first.
- Hosts with a separate battle server: run the game server and the battle server from the same version and restart
  both after updating. A battle server of an older version is refused (battles do not start) instead of scoring
  battles wrong. The offline app and Arcane Play run both together and need nothing.
- Also since 0.15.0: campaign map chests open on every account once the map is won; bonus drop days double (triple)
  what drops and show the game's own 2X gear text; gear materials drop as often as gear of their tier; Arcane Play
  brings the browser client 0.1.1; special offers and Mystic Leap bundles have their own store tab again; lifetime
  quests update as soon as you reach them.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.16.0.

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
