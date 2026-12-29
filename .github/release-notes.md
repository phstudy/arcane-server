## What's new in 0.16.28

- The backgrounds of 34 events follow videos of the original, and villains with an intro of their own now play it:
  - Syndrome's lair: Security Breach, Flight or Fight and Supervillain Scuffle.
  - The Cave of Wonders: Treasure Room, The Diamond in the Rough, The Guardian Lair and Lamp Chamber.
  - The raft: Raft Rumble and Kakamora Chief. Ahtohallan: Into the Unknown and its Prestige.
  - Scar's lair: The Boneyard, The Vile Cavern and The Final Showdown.
  - The antique shop: No Strings Attached, Playtime's Over and Let's Be Friends. The day care: Playdate Peril and
    Sunnyside Skirmish. Raven's Point: the three Onward events.
  - The city: Heroic Showdown (the rooftop with the crashed helicopter), Intergalactic Rune Rumble, Microbot Mania,
    Gizmo's Tech Training and the three Rescue Rangers events.
  - Others: Mother Knows Best, Spectral Standoff, Coastal Conflict, The Queen's Clash and Sally's Potent Potions.
- Heroic Showdown: one of the guards in every stage throws a smoke grenade, as in videos of the original. His first
  move hides every other enemy in Stealth, and only he stays in sight.
- Events with two villains (Intergalactic Rune Rumble, Playdate Peril and Sunnyside Skirmish) place them as in the
  original, and the intro presents both, one after the other. The Buzz of Intergalactic Rune Rumble has his Intergalactic
  name and suit.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. The multiplayer app needs no rebuild. Hosts: update to 0.16.28.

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
