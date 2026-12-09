## What's new in 0.13.3

- Daily login: each month has the original's calendar of that month, the same one every year (March, April, May,
  July, August, September, October and November; the other months keep the usual one). October's and November's
  give 100 outfit tokens by the end of the month (Classic Mr. Incredible, Stork Robin Hood); a player who already
  owns that outfit gets another calendar instead. Every day of the month has its own slot (31 in a long month).
- Login calendars: the original's free outfit calendars come back every year on their original dates (Hades, Merida,
  Syndrome, Calhoun, Cobra Bubbles, Shark Maui, Merlin and Vacation Genie outfits). The store always sells the paid
  7-day calendars (Gold, Energy, Ultimate Chest, Gems, Ascension Energy, Inferno Energy, Ability Runes), up to 3 of
  each a month, one after another. Four free 25-day calendars come once a year: Gems on February 1, Energy on April 1,
  Ability Runes on May 1 and Ultimate Chest on August 1.
- Store: the Sulley, Disco Goofy, King of Fools Quasimodo and Mickey / Minnie park outfit bundles have the original's
  contents.
- The Mistletokens from the Vacation Genie calendar and its passholder season can now be spent in the winter
  festival shop.
- An imported or carried-over account's first daily login calendar was sometimes titled with the real-world month
  instead of the game month: they now match.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.13.3.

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
