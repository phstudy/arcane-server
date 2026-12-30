## What's new in 0.16.29

- Club Expedition floors follow 114 of the original's maps, as players recorded them. On tiers 4 to 9 every floor has
  maps of its own, a different one each season (nobody recorded tiers 1 to 3, so they use tier 4's). An expedition
  already started keeps its old map; the next season has the new ones.
  - Rooms take 3, 5 or 10 battles (3 at most in a club with fewer than 10 members), and some battle rooms and beacon
    chambers only take certain characters.
  - Beacons start at tier 6 (two a floor), with four a floor from tier 7. They are now a job for the whole club: 93,500
    points each on tier 7 (about 12,000 before), the other tiers in proportion (our estimate). Clubs with fewer than 10
    members keep the old amount.
  - High tiers are harder: rooms that ask for certain characters also ask for their stars and gear, as in the original,
    and AI clubmates have to meet that too. If your club gets stuck, start a lower tier next season.
  - Treasure chambers are on floors 3 to 5, and from tier 8 on floor 2 as well. Chests are split over the floors as
    players recorded them on tier 7. Each tier's totals stay the same, except for more Passholder Coins.
  - Milestones from the 4th on are at most 5,000 XP apart, and a full clear still earns them all.
- Fixed: in a beacon chamber every member can send 10 characters a day. The 10 places used to be shared by the whole
  club, so weak characters could fill a chamber that then never went out.
- Ursula's raid: Prince Eric has his finisher back. Once Big Ursula is at 5% health or less he gets an extra ability
  that plays its own cinematic and defeats her on the spot. Auto battle doesn't use it, so tap it yourself.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.29.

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
