# More ways to host

The easy way is [Play with your friends](hosting.md). This page is for when you want more. Take only the part you need:

- [Friends join without Tailscale: open the ports on your router](#open-the-ports-on-your-router)
- [It runs all day without your computer: rent a server](#rent-a-server)
- [A name instead of numbers](#a-name-instead-of-numbers)
- [Back up and update](#back-up-and-update)
- [AI clubmates for small groups](#ai-clubmates-for-small-groups)
- [With commands instead of Arcane Play](#with-commands-instead-of-arcane-play)
- [Error messages](#error-messages)

## Open the ports on your router

First do steps 1 and 2 of [Play with your friends](hosting.md), then:

1. **Is it possible?** Find the internet address (often called WAN IP) in your router's settings. Then search the web for
   "what is my IP". **The same address in both?** Go on. **Different?** Then your internet provider shares one address
   between customers, and no router setting helps. Use Tailscale, or ask the provider for a public IPv4 address.
2. In the router, give your server computer a **fixed address** (often called DHCP reservation), so it doesn't change.
3. In the router, find **port forwarding** and add two entries, both TCP: `18080` to your computer's port `18080`, and
   `18081` to its port `18081`.
4. The address for your friends is the one from "what is my IP": `http://203.0.113.5:18080`.

✅ Test the two pages from [It doesn't work?](hosting.md#it-doesnt-work) with that address, on a phone with Wi-Fi
**off**. From inside your home this address often doesn't work, even when everything is right.

From now on your server can be reached by anyone on the internet, and the connection isn't encrypted.

## Rent a server

A small computer in a data center that is always on (a "VPS"). Choose **Ubuntu 24.04**, **2 GB of memory** or more, and a
**public IPv4 address**. We tested 2 GB with six battles at the same time. Packages for websites ("web hosting") don't
work. Some places to look; compare the prices yourself, they change:

- [DigitalOcean](https://www.digitalocean.com/pricing/droplets) and
  [AWS Lightsail](https://aws.amazon.com/lightsail/pricing/): about $12 a month for 2 GB (December 2026).
- [Hetzner](https://www.hetzner.com/cloud/): cheaper, but the small servers were sold out in December 2026.
- [Oracle Cloud Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm): free, but Oracle may
  take back a server that has little to do for a week. Back up often.

**Set it up**

1. The provider shows the server's address and a login name, usually `root`. In a terminal on your own computer:

   ```sh
   ssh root@203.0.113.5
   ```

   (If the login name is another one, such as `ubuntu`, use it here and below, and type `sudo -i` after logging in.)
2. Create a user for the game server and switch to it. `adduser` asks for a password; the other questions can stay empty.

   ```sh
   apt update && apt install -y git curl
   adduser arcane
   usermod -aG sudo arcane
   su - arcane
   ```

3. Install uv, then log out of this user and in again:

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   exit
   su - arcane
   ```

4. Get the server:

   ```sh
   git clone https://github.com/phstudy/arcane-server.git
   cd arcane-server
   uv sync
   ```

5. Send your two files. In a **second** terminal on your own computer, in the folder that holds them:

   ```sh
   scp game.apk content.zip root@203.0.113.5:/tmp/
   ```

   Then on the server: `cp /tmp/game.apk /tmp/content.zip .`
6. Run the three commands at the end of [Install the server](#install-the-server).
7. Make it start by itself, also after a restart. Paste all of this at once:

   ```sh
   sudo tee /etc/systemd/system/arcane.service > /dev/null <<EOF
   [Unit]
   Description=Arcane Server
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=$USER
   WorkingDirectory=$HOME/arcane-server
   Environment=ARCANE_HOST=0.0.0.0
   ExecStart=$HOME/.local/bin/uv run python -m arcane_server.local
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   EOF
   sudo systemctl enable --now arcane
   ```

   ✅ `systemctl status arcane` says `active (running)`. (Press `q` to leave it.)
8. Open the two ports, **18080** and **18081** (TCP), in the firewall settings on the provider's website. Leave port 22
   open, you log in through it. If `sudo ufw status` says `active`, also run `sudo ufw allow 18080:18081/tcp`.
9. The address for your friends is the server's: `http://203.0.113.5:18080`. ✅ Test the two pages from
   [It doesn't work?](hosting.md#it-doesnt-work) with it.

To stop and start it: `sudo systemctl stop arcane` and `sudo systemctl start arcane`. Its messages:
`journalctl -u arcane -f`.

To back up, on the server in the `arcane-server` folder:

```sh
sudo systemctl stop arcane
tar czf /tmp/arcane-backup.tgz var
sudo systemctl start arcane
```

and on your own computer: `scp root@203.0.113.5:/tmp/arcane-backup.tgz .`

## A name instead of numbers

With opened ports or a rented server you can use a name, like `http://play.example.com:18080`. The server needs no change.

- **You have a domain**: at your domain provider add a DNS record: type **A**, name `play`, value your address. On
  Cloudflare also click the orange cloud so that it turns grey ("DNS only"); the orange one blocks the game's ports.
- **You don't**: [DuckDNS](https://www.duckdns.org/) gives you a free name, and shows how to keep it right when your home
  address changes.

`:18080` stays at the end. Tunnels that only carry web pages (Cloudflare Tunnel, for example) don't work with the phone
app: battles between players can't get through.

## Back up and update

Every account is in one folder. Close the server, copy the folder somewhere safe, start the server again. Do it
regularly; without a copy, a broken disk means every account is gone.

- Arcane Play on Windows: type `%LOCALAPPDATA%\arcane-play` in the Explorer's address bar, copy the folder `var`.
- Arcane Play on a Mac: Finder > Go > Go to Folder, `~/Library/Application Support/arcane-play`, copy the folder `var`.
- With commands: the folder `var` inside `arcane-server`.

**Update Arcane Play**: download the new version and open it. The accounts stay.

**Update with commands**: stop the server, then the lines below, then start it again. Keep `game.apk` for this.

```sh
cd arcane-server
git pull
uv sync
uv run python tools/battle_host.py setup --apk game.apk
```

## AI clubmates for small groups

On a shared server clubs have no AI clubmates. To switch them on, close Arcane Play, then:

**Windows**: click Start, type `PowerShell`, press Enter. Paste this line and press Enter. You do this only once. Then open
Arcane Play again.

```powershell
setx ARCANE_SERVER_PLAYED_CLUB_MEMBERS 1
```

**Mac**: open the app **Terminal** and start Arcane Play with this line, each time:

```sh
ARCANE_SERVER_PLAYED_CLUB_MEMBERS=1 "/Applications/Arcane Play.app/Contents/MacOS/arcane-play" --console
```

On a server started with commands, put `ARCANE_SERVER_PLAYED_CLUB_MEMBERS=1` next to `ARCANE_HOST=0.0.0.0`. All switches:
[settings.md](settings.md).

## With commands instead of Arcane Play

The same server, for Linux, for a rented server, or if you like a terminal.

**Open a terminal.** Windows: click Start, type `PowerShell`, press Enter. Mac: open the app **Terminal**.

Then install two free tools, git (downloads the server) and uv (runs it):

**Windows**

1. Download and run [Git for Windows](https://git-scm.com/downloads/win). Click Next until it is done.
2. Paste this into PowerShell:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

**Mac**

```sh
xcode-select --install
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Linux (Ubuntu, Debian)**

```sh
sudo apt install -y git curl
curl -LsSf https://astral.sh/uv/install.sh | sh
```

**Now close the terminal and open a new one.** Check that both work:

```sh
git --version
uv --version
```

✅ You see two version numbers.

### Install the server

```sh
git clone https://github.com/phstudy/arcane-server.git
cd arcane-server
uv sync
```

This made a folder named `arcane-server` in your user folder. Copy your two game files into it, and rename them to
**`game.apk`** and **`content.zip`**. (Windows may hide the endings `.apk` and `.zip`. Then name them just `game` and
`content`.)

Back in the terminal, run these one after the other:

```sh
uv run python tools/battle_host.py setup --apk game.apk
```

✅ It ends with `Battle host ready`.

```sh
uv run python -m arcane_server import-client content.zip
```

✅ It ends with `imported`.

```sh
uv run python -m arcane_server.local --fetch-web-client --check
```

✅ You see four lines, each with `ok`. If one says `missing`, the line below it is the command that fixes it.

You only do this part once.

### Start it

**Windows**

```powershell
$env:ARCANE_HOST="0.0.0.0"
uv run python -m arcane_server.local
```

**Mac and Linux**

```sh
ARCANE_HOST=0.0.0.0 uv run python -m arcane_server.local
```

If the computer asks whether to let it through the firewall, click **Allow**.

✅ After a few seconds a line says `ready`. **Leave this window open**: the server runs as long as it is open. To stop the
server, click into the window and press Ctrl and C together.

## Error messages

| What you see | What to do |
| --- | --- |
| `git` or `uv` is "not recognized" or "not found" | Close the terminal, open a new one, try again. |
| "No such file" about `game.apk` or `content.zip` | The file isn't in the `arcane-server` folder or has another name. Type `dir` (Windows) or `ls` to see what is there. |
| "No module named arcane_server" | You are in the wrong folder. Type `cd arcane-server` first. |
| "address already in use" | The server already runs, in another window or as the service. Stop that one first. |
| Friends can log in, but battles between players don't start | Port 18081 is closed. Do for it exactly what you did for 18080. |
