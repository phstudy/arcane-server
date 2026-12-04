## What's new in 0.9.0

Collectibles: about 320 trophies, profile frames, achievement pins and talismans that could not be earned before now
have a source, placed where the original gave them as far as the evidence shows:
- 6 trophies: heroic raid victories, Ascension / Inferno 3-A and Maleficent Prestige I first wins.
- 40 profile frames: leaderboard contests, event final tiers, festival gifts, Sorcerer Showdown seasons,
  Ascension / Inferno and the Passholder Gold / Platinum tracks.
- 5 achievement pins: the starter pins (Mickey and Minnie Ears) and anniversary / Pixar Fest gifts.
- 268 talismans: free celebration gift mail, the festivals' coin packs, five story events' first-win rewards and five
  rotating talisman packs in the store.

FIND now lists the sources of the tutorial pins, the default avatar, the Arena and Sorcerer's Tournament trophies and
Expedition energy.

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
