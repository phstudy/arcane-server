# Play with your friends

One of you runs the game on a computer (Windows or Mac). The others join from their phones. Free, no server knowledge
needed.

**You need** the v29 game APK and the content set zip, the same two files the phone app is made from.

### 1. Start the game on the computer

[Download Arcane Play](https://github.com/phstudy/arcane-server/releases/latest) for your system and open it. The first
time, a page opens in your browser: choose your two files and press **Set up and play**.

### 2. Let friends join

When the game shows up, open this page in the same browser (on a Mac, the button **Play with friends** in Arcane Play's
window opens it):

```
http://localhost:18082/
```

Switch on **Let friends join**. If the computer asks about the firewall, click **Allow**. The page now shows an address
with a QR code. Arcane Play remembers the switch and opens this page by itself next time.

### 3. Friends who are not at your home

Skip this if everybody is on your Wi-Fi.

1. Install [Tailscale](https://tailscale.com/download) on the computer and on each friend's phone. It is a free app that
   connects them wherever they are. Everybody signs in with an account of their own.
2. On the computer, open the [list of your machines](https://login.tailscale.com/admin/machines), click **⋯** next to
   your computer, then **Share**, and open the **Copy invite link** tab. More than one friend? Switch on **Reusable
   link** first: without it the link works for one person only. Send your friends the link privately; anybody who has
   it can use it.
3. Each friend opens the link on the phone and accepts it with their own Tailscale account.
4. The page from step 2 now shows a second address, **Friends anywhere**. Send them that one.

### 4. Play

Everybody opens the **Multiplayer** app ([how to make it](https://github.com/phstudy/arcane-patcher#download)), taps
**Scan QR code** or types the address, and taps **Play**.

Done! Keep Arcane Play open on the computer for as long as you play, and Tailscale on on the phones that use it.

### It doesn't work?

The page from step 2 ends with two test pages. Open them in the phone's browser:

| Page | Right | Wrong |
| --- | --- | --- |
| the one ending in `:18080/join` | a QR code | nothing: is Arcane Play open, with the switch on? Is the phone on your Wi-Fi, or Tailscale on? |
| the one ending in `:18081/` | `404: Not Found` (yes, that is right) | nothing: allow Arcane Play in the computer's firewall. |

Type `http://`, not `https://`. Still stuck? Ask in [the community Discord](https://discord.gg/KCTzcPcZcz) and say what
the two pages show.

---

Want it to run all day without your computer, or friends to join without Tailscale? Or backups and a name instead of
numbers? See [More ways to host](hosting-more.md).
