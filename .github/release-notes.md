## What's new in 0.16.22

From players' screenshots and event charts, thank you!

- The Edna Mode Legendary Bundle joins the store's rotating offers: 80 Edna Mode tokens, 500,000 gold, 50 Alpha, 25 Beta
  and 10 Gamma Runes and 25,000 upgrade potions for 7,000 gems.
- New bundles no longer reshuffle the rotating offers. What is on sale stays, the new ones come next, and all others keep
  their order. First in line after this update: Edna Mode, then the Fantastic Friday Deal with 500,000 gold, the
  Ability Runes Pack with Delta Runes and the Speed Stone Bundle, a new one every 32 hours of game time.
- Peter Pan event: the first clear of Smee stages I and II gives 2 Peter's Shadow tokens instead of 1.
- Pirates of the Caribbean event: the first clear of The Cursed Crew stage V gives 10 Will Turner tokens instead of 15.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.22.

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
