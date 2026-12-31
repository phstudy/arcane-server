# arcane-server

An open-source game server for the v29 client of a discontinued mobile game, in the spirit of rAthena. The server's
code is written for this project; no code of the original service was used. It ships **none of the client's files**:
asset bundles, game data, localization text and battle logic are read at run time from client data you supply. To
talk to the unmodified client it includes the client's protocol definitions (`proto/`), and like rAthena's `db/` it
includes the server-side data the client cannot provide (`content/`: campaign waves, battle setups, event, raid,
tower, store and reward definitions), which describes how the discontinued service ran.

It serves what the v29 client talks to (accounts, campaign, events, towers and trials, store and exchanges, special
offers, festivals and login calendars, inbox, passholder seasons and quests, friends, clubs, raids, expeditions,
PvP with Summoner Showdown and the daily Arena Pack, club war, leaderboards) and real-time PvP and club war battles on
a separate battle server.

The companion patcher turns your own copy of the v29 Android client into one of two apps:

- **Multiplayer**: connects to a server you host with this repository (the `multiplayer` profile, below).
- **Offline**: runs this server on the phone itself (the `single` profile), with the content set inside the APK:
  the patcher builds it in from the content-set zip that `tools/data_zip.py` writes from your imported set. An
  offline app built with arcane-patcher 0.7.0 or later updates this server by itself from the latest release here
  (its `arcane-server-update.json`, below), when its setup screen opens.

And [arcane-web](https://github.com/phstudy/arcane-web), a browser client, plays against this server from a desktop
browser (Chromium-based browsers first).

Questions and help: [the community Discord](https://discord.gg/KCTzcPcZcz).

Two ways to use it:

- **Players**: [Arcane Play](#arcane-play-download-and-play), one download that runs everything on your computer.
- **Hosts**: [Arcane Server](#arcane-server-host-it), the server itself, from a checkout or Docker. Never ran a server
  before? [Play with your friends](docs/hosting.md) needs no commands to install anything.

## Arcane Play: download and play

Arcane Play runs the game server, its battle server and the browser client on your own computer; you play at
`http://localhost:18080/play/`. Download it for your system from the
[latest release](https://github.com/phstudy/arcane-server/releases/latest) (`SHA256SUMS.txt` there lists each
file's sha256):

| System | Download |
| --- | --- |
| Windows 10 / 11, x64 | `arcane-play-<version>-windows-x64.exe` |
| macOS 11 or later, Apple silicon | `arcane-play-<version>-macos-arm64.zip` |
| macOS 11 or later, Intel | `arcane-play-<version>-macos-x64.zip` |
| Linux x64 / arm64 (glibc 2.35 or newer: Ubuntu 22.04, Debian 12, Fedora 36 and later) | `arcane-play-<version>-linux-x64.tar.gz` / `-linux-arm64.tar.gz` |

**What you supply** (neither is in this repository or its releases, and neither may be shared):

- **Your APK** of the v29 client, with its arm64 libraries (`lib/arm64-v8a/libcas-battle.so`: a base APK with arm64
  libraries, or its `split_config.arm64_v8a.apk`). Battles run its battle engine.
- **Your content set** of the v29 client, a folder or a zip (see [What you need](#what-you-need)).

**Windows**: run the `.exe`. It is not code-signed, so SmartScreen says "Windows protected your PC": click **More
info**, then **Run anyway** (once). A console window shows the servers' log; closing it (or Ctrl-C in it) stops
them.

**macOS**: unzip, move `Arcane Play.app` to Applications and open it. It is signed and notarized by Apple, so the
first open only asks whether to open an app downloaded from the internet: click **Open**. Its window shows the
servers' log; **Quit** (or closing the window, or Cmd-Q) stops them.

**Linux**: unpack and run it from a terminal (`tar xzf arcane-play-<version>-linux-x64.tar.gz` then
`./arcane-play-<version>-linux-x64/arcane-play`); Ctrl-C stops the servers.

**The first time** it opens a setup page in your browser: pick your APK and your content set (its folder, or its
zip), press **Set up and play**. The files are copied into the app's data folder (nothing leaves your computer), and
after a minute or two the game opens. **After that**, opening Arcane Play goes straight into the game; opening it
while it already runs just opens the game. A newer Arcane Play keeps your account and progress.

Everything it keeps (your account and progress, the battle engine library, the imported content set, a log) is in
your user's app data folder: `%LOCALAPPDATA%\arcane-play` on Windows, `~/Library/Application Support/arcane-play`
on macOS, `~/.local/share/arcane-play` on Linux (`ARCANE_HOME` moves it). Delete the folder to start over. It uses
ports 18080 to 18082 on this computer only; `--port N` moves them to N and the next two, `--no-browser` opens nothing.

**With friends**: open `http://localhost:18082/` while Arcane Play runs (on macOS: the **Play with friends** button) and
switch on **Let friends join**. The game (18080) and its battle server (18081) then listen for other devices, and the
page shows the address and QR code for the Multiplayer app. Step by step: [Play with your friends](docs/hosting.md).

## Arcane Server: host it

For running the server yourself: on a server for the patcher's multiplayer app, in Docker, or from a checkout to
work on it. Arcane Play is this same server with the browser client in one program.

The battle engine is the client's own arm64 library: the server runs its machine code through **cas_jit**
(`native/cas_jit/`), a small ARM recompiler host with its own minimal C library, so no Android system, emulator or
virtual machine is needed on any of the five platforms.

### From a checkout

Python 3.12+ and [uv](https://docs.astral.sh/uv/), on Linux, macOS or Windows. If your content set has no
`gamedata/gamedata-static.json`, the import also needs [flatc](https://github.com/google/flatbuffers/releases)
**23.5.26** on your PATH (see [What you need](#what-you-need)).

```sh
uv sync
uv run python tools/battle_host.py setup --apk /path/to/your-client.apk      # var/battle_host/
uv run python -m arcane_server import-client /path/to/your-content-set        # data/
uv run python -m arcane_server.local --fetch-web-client --check               # var/web_client/, then checks
uv run python -m arcane_server.local                                          # Ctrl-C stops both servers
```

`python -m arcane_server.local` checks the setup first and names the command for every missing piece; `--port N`
moves the game server to N and the battle server to N + 1. Both listen on this computer only (`127.0.0.1`). The
browser client at `http://localhost:18080/play/` reads the imported content set from the game server, so it needs no
import of its own on this computer.
`python -m arcane_server.desktop.launcher --web-client <dir>` runs Arcane Play's first-run flow from a
checkout.

What setup downloads, each checked against a sha256 published with it: this version's **cas_jit** helper for your
platform (`cas_jit-<platform>-<version>`, from this project's release), unless you built one, and the **browser
client** (`--fetch-web-client`, the build attached to an [arcane-web](https://github.com/phstudy/arcane-web)
release). To use your own builds instead:

- **cas_jit**: `python native/cas_jit/build.py` (CMake, a C++20 compiler, and for its guest part the
  [Android NDK](https://developer.android.com/ndk/downloads) (r27d, as the release uses; `ANDROID_NDK=<its folder>`)
  or clang with ld.lld; it fetches the Boost headers it needs). Setup then takes
  `native/cas_jit/out/<platform>/cas_jit`.
- **The browser client**: build [arcane-web](https://github.com/phstudy/arcane-web) (`npm ci && npm run build`) and
  pass `--web-client /path/to/arcane-web/dist` to `python -m arcane_server.local` (instead of `--fetch-web-client`).
- **Arcane Play**: `packaging/build.py` (see its header).

### With Docker (a Linux server)

The image (`Dockerfile`) holds this repository's code and flatc; your files stay in two folders next to
`compose.yaml`, which you create first (Docker would create missing ones owned by root):

```sh
mkdir -p var data
cp /path/to/your-client.apk /path/to/your-content-set.zip var/
printf 'ARCANE_UID=%s\nARCANE_GID=%s\n' $(id -u) $(id -g) > .env    # Linux: the servers write var/ as you
docker compose run --rm arcane python tools/battle_host.py setup --apk var/your-client.apk
docker compose run --rm arcane python -m arcane_server import-client var/your-content-set.zip
docker compose run --rm arcane python -m arcane_server.local --fetch-web-client --check
docker compose up
```

The servers run as your user id (`ARCANE_UID`/`ARCANE_GID` in `.env`, 1000 when unset; the shells' own `UID`/`GID`
cannot be passed as they are), and compose publishes both ports on this computer only. The APK and the content-set zip
can be deleted from `var/` after setup. With your own cas_jit build (the image has no `native/` folder), copy it into
`var/` and pass `--cas-jit var/cas_jit` to the setup command; with your own browser client build, copy its `dist/` to
`var/web_client`.

### Players on other devices

**Phones with the Multiplayer app** need no HTTPS: they use plain `http://<your address>:18080`, and both ports (the
game server's and the battle server's, 18080 and 18081) must reach the server. Start with `ARCANE_HOST=0.0.0.0`;
[docs/hosting.md](docs/hosting.md) is the easy way, [docs/hosting-more.md](docs/hosting-more.md) has port forwarding,
rented servers and domains.

**The browser client** on other devices needs HTTPS (browsers keep the storage the client uses for secure pages, and an HTTPS page cannot open a
plain `ws://` connection). Put the game server's port and the battle server's port (the next one) behind any of these:

- A mesh VPN that issues HTTPS certificates for its machine names, with its serve / share feature.
- Cloudflare Tunnel: `cloudflared tunnel` to the server's port.
- Caddy: a `reverse_proxy` site in front of the server; it gets a certificate on its own.

The tunnel or proxy runs on the same computer and reaches the servers on `127.0.0.1`. To accept connections from the
network directly instead, set `ARCANE_HOST=0.0.0.0` (or, in Docker, change the `ports` in `compose.yaml`); the
servers then serve plain HTTP to everyone who can reach them.

## What you need

- Python 3.12+ and [uv](https://docs.astral.sh/uv/).
- The **content set** of the v29 client. It is not in this repository and is not distributed with it:

  ```
  asset_bundle_metadata.json      the client's bundle list
  assets/                         the asset bundles
  gamedata/gamedata-static.bin    the client's game data
  localization/Loc_<Language>.txt
  ```

  The server checks every file against the hashes pinned in `content/clients/v29.json` and refuses to start
  otherwise. Only `Loc_English.txt` is required; other languages are served in English when absent.
- [flatc](https://github.com/google/flatbuffers/releases) **23.5.26** if your content set has no
  `gamedata/gamedata-static.json` (the server reads the game data as JSON; other flatc versions write other JSON).

## Getting started

```sh
uv sync
uv run python -m arcane_server import-client /path/to/content-set   # a folder or a zip; lists every mismatch
```

The import replaces the set in `data/` (`ARCANE_DATA_DIR`) only when every file matches; the database lives in
`var/arcane.sqlite3` (`ARCANE_DB`).

### Hosting a server for the multiplayer app

The easy way, with Arcane Play: **[docs/hosting.md](docs/hosting.md)**. Rented servers, port forwarding and domains:
[docs/hosting-more.md](docs/hosting-more.md). From a checkout, after the setup in [From a checkout](#from-a-checkout):

```sh
ARCANE_HOST=0.0.0.0 uv run python -m arcane_server.local
```

This runs the game server (18080) and its battle server (18081) with the `multiplayer` profile, makes the secret between
them, and hands every player the battle server at the address they came in on; open both ports. To run the two
servers separately (two computers, other ports, your own supervisor):

```sh
ARCANE_PROFILE=multiplayer ARCANE_PUBLIC_BASE_URL=http://your-host:18080 \
  ARCANE_BATTLE_SERVER=your-host:18081 ARCANE_BATTLE_SECRET=<random> uv run python -m arcane_server
ARCANE_PROFILE=multiplayer ARCANE_BATTLE_SECRET=<same> uv run python -m arcane_server.battle_server
```

Players join from the multiplayer app by scanning the QR code on `/join`. Run both from the same release and restart
both after an update. Every call between them carries a battle protocol number; when the two numbers differ (a battle
server left on older code that scores battles differently), each side refuses the other and battles do not start
until both run the same release, rather than being scored wrong. A release that leaves the protocol unchanged still
works with the other side's older version, but restarting both is the safe habit.

#### The battle host

Real-time battles run the client's own battle engine library (`lib/arm64-v8a/libcas-battle.so` in your APK) in
`cas_jit` (`native/cas_jit/`): it loads the library into a JIT-compiled AArch64 machine (Dynarmic, vendored in
`native/cas_jit/third_party/`) with a small C library of its own instead of Android's, on Linux, macOS and Windows,
x64 and arm64. Set it up once:

```sh
uv run python tools/battle_host.py setup --apk /path/to/your-client.apk
```

It copies the engine library from your APK (and refuses an APK without it), takes the helper (your build in
`native/cas_jit/out/`, `--cas-jit <path>`, or this version's release build, checked against its published sha256)
and checks that the helper loads the engine. Everything lands in `var/battle_host/`, which the battle server uses when
`ARCANE_ENGINE_CMD` is unset; it refuses to start while the host is incomplete. `cas_jit --fixed-time <unix seconds>`
pins the clock the engine seeds its randomness from, so the same bootstrap gives byte-identical battles
(`tools/engine_compare.py` compares engine hosts that way).

A hosted server hands out none of the client's files (`serve_client_files` is off in the `multiplayer` profile): every
player imports their own content set into the multiplayer app, which reads it on the phone and gets only this
server's changes to the game data (`/gamedata/<version>/gamedata-static.delta`). What a hosted server still sends
from the content set: the bundle list (names, sizes, hashes) and, on its News page, the names and descriptions of
events and rewards in the players' languages; anyone who can reach the server can open that page.

Without `ARCANE_PROFILE`, the server runs the `single` profile, the one the offline app uses on the phone; the
multiplayer app needs the `multiplayer` profile and its battle server.

### Clubs and players

A new database gets its own server-played population on its first start: clubs with members, the other clubs on
contest leaderboards, and the players met in PvP, generated from the content set's heroes and spells. The database
keeps it, so every later start shows the same clubs and players. With `ARCANE_POPULATION_SEED=off` a new database
gets none and keeps none: only real accounts and the clubs they make or import. Your own accounts come in by import: one player or
a whole club export (the admin page, the offline app's Import, or `tools/import_player.py import club.json --all`);
an imported club keeps its id, name and roles next to the generated ones.

### Browser client

A built browser client is served at `/play/` when `ARCANE_WEB_CLIENT_DIR` points at its build folder. It needs the
`multiplayer` profile with a battle server: the browser cannot run the battle engine, so its battles (campaign
included) run on the battle server, which reports the result and stars. Each player imports their own content set
in the browser; the server still sends no client files. `GET /web/release` gives the browser the release's pins
(from `content/clients/<name>.json`) to check that set against: a set whose localization differs from the pins shows
those languages in English, as the server serves them to a phone.

On your own computer, open `http://localhost:<port>/play/`; players on other devices need HTTPS (see
[Players on other devices](#players-on-other-devices)). `python -m arcane_server.local --fetch-web-client [VERSION]`
installs a release build in `var/web_client/`.

### Admin page

`ARCANE_ADMIN_ENABLED=1 ARCANE_ADMIN_PASSWORD=<password>` serves `/admin/`: accounts, mail, schedules, settings.
`ARCANE_ADMIN_ENABLED=1` without a password is a local-only development mode: the server must be bound to a loopback
address and the page answers loopback host names only.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ARCANE_HOST`, `ARCANE_PORT` | `0.0.0.0`, `18080` | listen address |
| `ARCANE_DATA_DIR` | `data/` | client data (`content/<release>/`) |
| `ARCANE_POPULATION_SEED` | random | the seed a new database generates its server-played clubs and players from; `off`: none |
| `ARCANE_CLIENT` | `v29` | the client release (`content/clients/<release>.json`) |
| `ARCANE_DB` | `var/arcane.sqlite3` | the database; the News page's image cache is kept beside it (`cache/news_art/`) |
| `ARCANE_VAR_DIR` | `var/` | what the servers write: the database (unless `ARCANE_DB`), the battle host, the battle secret |
| `ARCANE_PROFILE` | `single` | `single` or `multiplayer`: the defaults of the toggles below |
| `ARCANE_PUBLIC_BASE_URL` | from the request | the address clients reach the server at |
| `ARCANE_CLIENT_PACKAGE` | from the release | the app the News page's links open |
| `ARCANE_BATTLE_SERVER`, `ARCANE_BATTLE_PORT`, `ARCANE_BATTLE_SECRET`, `ARCANE_MAX_BATTLES` | | multiplayer battle server |
| `ARCANE_SCENARIO` | | a quick-entry scenario (`name[:param=value,...]`, `scenarios.py`) applied to the first account that logs in: test servers only, refused on `multiplayer` |
| `ARCANE_SCENARIO_ROUTE` | off | `1`: `GET /scenarios` and `POST /scenarios/apply {"scenario", "player" \| "anon_id"}` for test scripts; loopback `ARCANE_HOST` only, refused on `multiplayer` |
| `ARCANE_ENGINE_CMD` | `var/battle_host/` | the battle engine helper's command (shell words), or `native:<path to libcas-battle.so>` where the engine library runs as is (an arm64 Android device) |
| `ARCANE_BATTLE_CHILD` | off | `1`: the game server runs the battle server itself on `ARCANE_BATTLE_SERVER`'s port, restarts it when it exits and stops it on exit (the offline app) |
| `ARCANE_WEB_CLIENT_DIR` | | the built browser client served at `/play/` |
| `ARCANE_LOCAL_WEB_CONTENT` | off (`1` from `arcane_server.local` and Arcane Play on a loopback host) | `1`: the browser client on this computer reads the imported content set from the server (`GET /web/content`), so it needs no import of its own; only for this computer's own browser (no proxy or tunnel, no other site's name) |
| `ARCANE_GAME_EPOCH` | | the start of the game calendar |
| `ARCANE_GAME_FROZEN` | off | `1`: the game calendar stands still at `ARCANE_GAME_EPOCH` (which must be a date): for pinned test runs |
| `ARCANE_SEED_PLAYER` | | a saved player (a `PlayerResponse` or response-envelope `.bin` file) every new account starts from |
| `ARCANE_CONTENT_CHECKS` | `stamp` | `stamp`: the startup content checks run once per code, content set and settings, and are skipped while none of them changes; `always`: run them on every start |
| `ARCANE_GAME_INTERNAL_URL`, `ARCANE_BATTLE_SERVER_INTERNAL` | `http://127.0.0.1:<port>` | the address each server calls the other at, when they are not on the same computer |
| `ARCANE_EMAIL_CONNECT` | `off` | Settings > EMAIL: off, the server collects no email addresses and the game shows no EMAIL button; `on` offers it (the server never keeps the address, only whether one was verified) |
| `ARCANE_EMAIL_DELIVERY` | `smtp` if `ARCANE_SMTP_HOST` is set, else `inbox` | how Settings > EMAIL's verification PIN reaches the player: a real email, or the in-game inbox |
| `ARCANE_SMTP_HOST`, `ARCANE_SMTP_PORT`, `ARCANE_SMTP_FROM` | `587` for the port | the SMTP server and From address the PIN mail goes out with (STARTTLS) |
| `ARCANE_SMTP_USER`, `ARCANE_SMTP_PASSWORD` | | the SMTP login (both or neither); an incomplete SMTP setting stops the server at startup |
| `ARCANE_SMTP_STARTTLS` | `1` | `0` only for a local relay without TLS |
| `ARCANE_<TOGGLE>` | per profile | any toggle in [docs/settings.md](docs/settings.md), e.g. `ARCANE_SKIP_TUTORIAL=1`, `ARCANE_CLUB_WAR_CLUBS=3` |

Themed PvP seasons, info tiles in the events list, home carousel cards and achievements are scheduled in `content/live/`
(empty as shipped): [docs/live-content.md](docs/live-content.md).

## Development

```sh
uv run pytest                       # tests that need the content set skip without it
uv run python tools/public_text.py  # nothing printed = clean
```

`tools/public_text.py` (also a test, and the git hooks in `.githooks/`: `git config core.hooksPath .githooks`) keeps
the repository free of game content and of names it must not carry; the names themselves are kept in a private list
outside the repository (`ARCANE_PRIVATE_DENYLIST`). `tools/android_package.py` builds the server zip the patcher's
offline variant embeds (`dist/`, with its sha256) and `arcane-server-update.json`, the file offline apps read from
the latest release to update their server: the version, the zip's name, sha256 and size, and `min_app`, the oldest
app (the arcane-patcher version it was built with) this server runs in. `tools/android_app.json` records `min_app`
with what the app brings for the server (the Python packages and version, the content pins, the account picker's
tables and routes); when any of that changes, the zip is not built until `tools/android_package.py
--record-app-contract --min-app X.Y.Z` records a higher `min_app`, and older offline apps then keep their server and
tell the player to rebuild the app. There is no going back: a broken release is fixed with a newer one.
`tools/data_zip.py` builds the content-set zip the offline app imports.

`python native/cas_jit/build.py` builds and unit-tests the battle engine helper (`cas_jit_tests`: its loader, its C
library, a synthetic engine run natively and in the JIT); `uv run pytest` then also runs the helper's protocol and
determinism tests (they skip without a build). CI runs both on Linux x64 / arm64, macOS arm64 / x64 and Windows x64.

A version tag `v<version>` runs `.github/workflows/release.yml`: on those five platforms it builds and tests cas_jit,
builds Arcane Play (`packaging/build.py`; macOS: signed, notarized, stapled), and attaches the programs,
each platform's `cas_jit` with its sha256, the server zip and `SHA256SUMS.txt` to the tag's release.

## Legal

- This project is not affiliated with, endorsed or sponsored by the game's developer, its publisher or the owners of
  its characters. All trademarks and game content belong to their owners.
- The repository and its releases contain none of the client's files and no Android system files: the battle engine
  library comes from your own APK at setup. Use only a client and content set you
  obtained yourself, for your own use; do not share the content set, the content-set zip or apps built from them.
- A server you host hands out none of the client's files; every player uses their own copy. It does send the bundle
  list and the event and reward names and descriptions shown on its News page.
- No real money changes hands: purchases with real money are refused. Packs that were once sold for real money are
  offered for in-game gems instead (`gem_priced_real_money_packs`; off: they are hidden).

## License

Copyright (C) the arcane-server contributors. GNU General Public License v3.0 only (see LICENSE).
`native/cas_jit/src/main.cpp` adds a linking exception for the client's battle engine library; it grants no rights to
that library, which you take from your own copy of the client and may not redistribute. Arcane Play bundles
third-party software under its own licenses, listed in its `THIRD_PARTY_NOTICES.txt` (Dynarmic and its parts:
`native/cas_jit/third_party/VENDORED.txt`).
