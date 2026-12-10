## What's new in 0.14.1

- Store: a card that shows OUT OF STOCK can no longer be tapped to buy. Its buy button counts down to when it can be
  bought again (the end of the special offer, the sale or the season; Passholder XP packs come back with the next
  season), and an item you can only ever buy once leaves the store after you buy it. This covers special offers,
  character packs, Passholder XP packs, Mystic Leap and Sorcery Surge.
- Special offers: twelve offers showed their picture squeezed in the store's special offers list; they now show the
  character's own store card picture. Thirteen offers without a wide picture no longer pop up on the home screen,
  where their picture was stretched; they are still sold in the store's special offers tab.
- Special offers: the ribbon on 47 offers showed the offer's long name, which ran past the card in some languages; it
  now reads "LIMITED TIME OFFER" like the original's offers.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.14.1.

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
