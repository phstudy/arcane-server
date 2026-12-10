## What's new in 0.15.0

- News: the NEWS badge on the home screen lights up only when something new starts. It no longer comes back every
  time you return to the home screen, or for the daily events and King of the Hill rounds.
- Inbox: with "Rewards only" chosen on the setup screen, the inbox lists only mail with a reward you can still claim.
  Mail you have already claimed, and mail with nothing in it to claim, no longer show up there.
- Home popups: a new switch turns off the special offer popup and the passholder pass reminder that open when you
  enter the home screen. The offers and passes are still in the store. In the offline app it is the setup screen's
  new "Home popups" choice (All, No offers, No pass, None), which comes with arcane-patcher 0.10.0; hosts set
  `ARCANE_SPECIAL_OFFER_POPUP` and `ARCANE_PASSHOLDER_UPSELL_POPUP`.
- Special offers: the Swimsuit Scrooge offer shows his own portrait instead of regular Scrooge's.
- Also since 0.14.0: a store card that shows OUT OF STOCK can no longer be bought (its button counts down to when it
  comes back, and a one-time item leaves the store once bought), and special offer cards show pictures of the right
  shape and ribbons that fit the card.

Offline app built with arcane-patcher 0.7.0 or later: it updates its server by itself the next time its setup screen
opens. Hosts: update to 0.15.0.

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
