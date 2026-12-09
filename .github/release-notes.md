## What's new in 0.13.2

- News: the page opens at once, also the first time after starting or updating the server; its pictures load
  in as they are ready, and the server prepares the rest in the background. In the offline app the pictures are
  kept across server updates.
- Inbox: more of the original's announcement mails arrive on the original's dates, every year: store ad chests,
  flash sales and bundles, the October and December login calendar outfits, the Friendly Brawls UNLEASH discounts,
  limited-time quests, the Gear Tab and the Realm of Infinite Desires raid launch; Fairest in the Land sends its "Evil
  Queen is now available" mail halfway through and Pirates of the Caribbean its Buccaneer's Chest mail. Most of what
  these mails announce is not in the game here: only the mail arrives.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.13.2.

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
