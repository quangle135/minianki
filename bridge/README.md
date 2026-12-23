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

## Set it up on a free Oracle Cloud server

You need: an Oracle Cloud account, a free DuckDNS name (for HTTPS), and about an hour.

### 1. Make the server

1. Sign up at <https://www.oracle.com/cloud/free/> (a card is asked for to check identity).
2. **Compute > Instances > Create instance.** Image: **Ubuntu 24.04**. Shape:
   **Ampere, VM.Standard.A1.Flex, 1 OCPU, 6 GB** (well inside the free limits: keep
   the total of your Ampere servers within what the console shows as Always Free).
   If it says "out of capacity", try another availability domain or try again later.
3. Under **Add SSH keys**, download the private key. Create.
4. Note the server's **public IP address**.
5. **Open ports 80 and 443.** On the instance page: the subnet > its security list >
   **Add ingress rules**: source `0.0.0.0/0`, TCP, destination ports `80,443`.

### 2. A name for it (HTTPS needs one)

1. Sign in at <https://www.duckdns.org>, add a subdomain (say `maianki`), and set its
   IP to the server's public IP. Your bridge is then `https://maianki.duckdns.org`.

### 3. Install

Connect: `ssh -i <the key file> ubuntu@<the IP>` (Windows: in PowerShell, the same).
Then:

```sh
# Ubuntu on Oracle blocks web ports in its own firewall too
sudo iptables -I INPUT 6 -p tcp -m multiport --dports 80,443 -j ACCEPT
sudo netfilter-persistent save

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && newgrp docker

git clone -b ankiweb-bridge https://github.com/quangle135/minianki.git
cd minianki/bridge
echo "BRIDGE_DOMAIN=maianki.duckdns.org" > .env
mkdir -p data && sudo chown 10010 data      # the container's user
docker compose build                         # 5-15 minutes the first time
```

### 4. Sign in, choose decks, make the reader's file

```sh
docker compose run --rm bridge login        # your AnkiWeb email and password (not stored)
docker compose run --rm bridge pull         # downloads your collection; shows the card count
docker compose run --rm bridge decks        # lists your decks
docker compose run --rm bridge decks add "Japanese" "Science"   # a deck brings its subdecks
docker compose run --rm bridge token --url https://maianki.duckdns.org
docker compose up -d                         # start it (it restarts with the server)
```

`token` prints two lines. Put them in a file named **`minianki-bridge.txt`** in the
top folder of the reader's SD card: with the reader's **File Transfer** page (from a
phone or computer browser on the same Wi-Fi), or with the SD card in a card reader.
At the next sync the reader moves the file into its protected settings, so it
disappears from the top folder: that is normal.

Check from any browser: `https://maianki.duckdns.org/healthz` shows `ok`.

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
- **Stop it:** `docker compose down`
- **Backups:** `bridge/data/backups` (the collection, before each merge) and
  `bridge/data/state` (the reader's backups and logs, as the add-on keeps them).
  AnkiWeb holds the collection too.

## When something goes wrong

| On the reader | What to do |
|---|---|
| No bridge set up | put `minianki-bridge.txt` in the SD card's top folder |
| Bridge file not usable | the line below says what is wrong in `minianki-bridge.txt`: make it again (`token`) |
| The bridge token is wrong | make a new one (`token`) and replace the file |
| Cannot reach the bridge | check the reader's Wi-Fi, `https://<name>/healthz`, and that the server runs (`docker compose ps`) |
| A clock message | the reader's clock was off; Sync sets it from the internet, so try again on Wi-Fi with internet |
| AnkiWeb asks the bridge to upload a whole collection | sync Anki desktop or your phone first (the bridge never uploads one) |
| Transfer not finished: sync again | a sync was cut short; sync again: only the rest is sent |

The certificate check uses Let's Encrypt's root ISRG Root X1 (the Caddyfile asks for an
RSA certificate, whose default chain ends there). Only for testing a bridge without a public certificate, add
`verify=0` to `minianki-bridge.txt`.

## For developers

- `PROTOCOL.md`: what the reader and bridge send.
- `minianki_bridge/`: `engine.py` (one sync), `planner.py` (the add-on's Wi-Fi push
  recorded as steps), `ankiweb.py`, `server.py`.
- Tests (Anki's sync server stands in for AnkiWeb):
  `QT_QPA_PLATFORM=offscreen python bridge/tests/test_bridge.py`, and with an X3
  simulator build, `python bridge/tests/test_sim_sync.py` (the firmware's own sync code).
