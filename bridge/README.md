# miniAnki bridge: sync the reader with AnkiWeb, no computer

The reader's **Menu > Sync with AnkiWeb** talks to this small server. The server
keeps a copy of your collection, syncs it with AnkiWeb using Anki's own library,
adds the reader's reviews to it (the add-on's merge), sends them on to AnkiWeb, and
tells the reader which deck files to update (the add-on's conversion and Wi-Fi
transfer order). Your phone and Anki desktop see the reader's reviews, and the
reader sees their changes. The bridge serves one person: you.

**AnkiWeb's terms** only allow Anki's own apps to sync. The bridge sends the same
sync traffic as Anki desktop (it uses Anki's library), but it is not one of those apps:
the risk to your account is small, not zero.

What it stores (in `bridge/data`, readable only by its owner):

| | |
|---|---|
| AnkiWeb | the sync key from one sign-in, never your password |
| the reader | a token (only its hash), checked on every request |
| your cards | the collection copy, the reader's files, logs and backups |

## Set it up on a Raspberry Pi at home

The Pi stays on at home. **Tailscale Funnel** (free) gives it a public HTTPS address, so the
reader can sync from any Wi-Fi, at home or away. You open no ports on your router and need
no web address of your own. Tailscale passes the traffic on without being able to read it.

You need:

- a **Raspberry Pi 4 or 5** with 2 GB of memory or more and a 32 GB card or larger (a Pi 3
  with 1 GB may do for a small collection, slowly),
- its own power supply, and your home internet,
- a free Tailscale account,
- firmware on the reader built from this branch on or after the commit that added this page
  (older builds refuse Funnel's certificate and say "Cannot reach the bridge").

### 1. Prepare the Pi

1. With [Raspberry Pi Imager](https://www.raspberrypi.com/software/), write **Raspberry Pi OS
   Lite (64-bit)** to the card. It must be 64-bit: Anki's library does not come for 32-bit.
2. In the Imager's settings, set a hostname (say `mybridge`), a user name and a strong
   password, your Wi-Fi (or use a network cable), and turn on **SSH**.
   The hostname becomes part of a public address, so do not use your name.
3. Put the card in the Pi and turn it on. After a few minutes, connect from your computer
   (Windows: in PowerShell): `ssh <user name>@mybridge.local`

A Pi that already runs a 64-bit system works too: `uname -m` shows `aarch64`.

### 2. Install the bridge

On the Pi:

```sh
sudo apt update && sudo apt full-upgrade -y && sudo apt install -y git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
exit                                         # then connect with ssh again
```

```sh
git clone -b ankiweb-bridge https://github.com/quangle135/minianki.git
cd minianki/bridge
mkdir -p data && sudo chown 10010 data       # the container's user
docker compose build                         # can take a while on a Pi, only the first time
```

### 3. Give it an address (Tailscale Funnel)

```sh
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                            # open the link it shows, and sign in
sudo tailscale funnel --bg 8080              # if it shows a link, open it and allow Funnel and HTTPS
tailscale funnel status                      # shows your address: https://mybridge.<something>.ts.net
```

`--bg` keeps it on, also after a restart of the Pi.

**Then turn off key expiry**, or the Pi drops off after some months: on the
[Machines page](https://login.tailscale.com/admin/machines), the `...` menu of your Pi >
**Disable key expiry**.

### 4. Sign in, choose decks, make the reader's file

```sh
docker compose run --rm bridge login        # your AnkiWeb email and password (not stored)
docker compose run --rm bridge pull         # downloads your collection; shows the card count
docker compose run --rm bridge decks        # lists your decks
docker compose run --rm bridge decks add "Japanese" "Science"   # a deck brings its subdecks
docker compose run --rm bridge token --url "https://mybridge.<something>.ts.net"   # your address
docker compose up -d                         # start it (it starts again with the Pi)
```

`token` prints two lines. Put them in a file named **`minianki-bridge.txt`** in the
top folder of the reader's SD card: with the reader's **File Transfer** page (from a
phone or computer browser on the same Wi-Fi), or with the SD card in a card reader.
At the next sync the reader moves the file into its protected settings, so it
disappears from the top folder: that is normal.

Check from your phone with Wi-Fi off: `https://mybridge.<something>.ts.net/healthz` shows `ok`.
A new address can take 10 minutes to work.

### 5. Sync

On the reader: open miniAnki, **Menu** (the power button on the X3) **> Sync with
AnkiWeb**. It joins Wi-Fi, sets the clock, and shows each step, then **Synced** and a
summary. **Back** returns to the decks; while it syncs, **Stop** (the same button) ends
it, and the next sync does the rest. The first sync takes longest (your
collection and images are converted).

## Using it

- **Change decks:** `docker compose run --rm bridge decks add NAME` / `decks remove NAME`.
  Deleting a deck on the reader also takes it off the list.
- **Logs:** `docker compose logs -f bridge`
- **Update:** `git pull && docker compose up -d --build`
- **New token** (a lost reader): `docker compose run --rm bridge token`, then a new file on the reader.
- **Stop it:** `docker compose down`, and `sudo tailscale funnel reset` to take the address away
- **Keep the Pi up to date:** `sudo apt update && sudo apt full-upgrade -y` now and then
- **Backups:** `bridge/data/backups` (the collection, before each merge) and
  `bridge/data/state` (the reader's backups and logs, as the add-on keeps them).
  AnkiWeb holds the collection too.

## When something goes wrong

| On the reader | What to do |
|---|---|
| No bridge set up | put `minianki-bridge.txt` in the SD card's top folder |
| Bridge file not usable | the line below says what is wrong in `minianki-bridge.txt`: make it again (`token`) |
| The bridge token is wrong | make a new one (`token`) and replace the file |
| Cannot reach the bridge | check the reader's Wi-Fi; that the Pi is on; `https://<your address>/healthz` in a browser; and on the Pi `docker compose ps` and `tailscale funnel status`. If the browser shows `ok`, the reader needs the newer firmware |
| A clock message | the reader's clock was off; Sync sets it from the internet, so try again on Wi-Fi with internet |
| AnkiWeb asks the bridge to upload a whole collection | sync Anki desktop or your phone first (the bridge never uploads one) |
| Transfer not finished: sync again | a sync was cut short; sync again: only the rest is sent |

The reader checks the bridge's certificate against Let's Encrypt's root ISRG Root X1. Any other
HTTPS address with a Let's Encrypt certificate works too, if it forwards to port 8080. Only for
testing a bridge without a public certificate, add `verify=0` to `minianki-bridge.txt`.

## For developers

- `PROTOCOL.md`: what the reader and bridge send.
- `minianki_bridge/`: `engine.py` (one sync), `planner.py` (the add-on's Wi-Fi push
  recorded as steps), `ankiweb.py`, `server.py`.
- Tests (Anki's sync server stands in for AnkiWeb):
  `QT_QPA_PLATFORM=offscreen python bridge/tests/test_bridge.py`, and with an X3
  simulator build, `python bridge/tests/test_sim_sync.py` (the firmware's own sync code).
