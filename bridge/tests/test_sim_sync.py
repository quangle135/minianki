"""The firmware's Sync with AnkiWeb (src/anki/AnkiBridge.cpp) in the X3 simulator,
against the bridge and Anki's sync server standing in for AnkiWeb.

    SIM_BIN=firmware/.pio/build/simulator_x3/program QT_QPA_PLATFORM=offscreen \\
        python bridge/tests/test_sim_sync.py

The simulator's own client fetches plain http, so the bridge is reached without Tailscale Funnel.
Checks: a reader with decks syncs (its answers, all four ratings, reach "desktop"; a
desktop edit reaches the reader, whose files then match the bridge's export); a
reader with no decks yet gets them; a missing bridge file says how to add one.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "bridge" / "tests")]
import test_bridge as tb  # noqa: E402  (sets the paths, starts nothing)

from test_bridge import Collection, Reader, Server, SimReader, ankiweb, engine, free_port, server, settings  # noqa: E402

FW = REPO / "firmware"


def same(sd: str, root: str) -> dict:
    """As test_bridge.same, with state.json also the reader's: opening the decks after
    the sync rewrites it (today's counts), as after a Wi-Fi sync."""
    return {k: v for k, v in tb.same(sd, root).items() if not (k == "/anki/state.json" and v[0] and v[1])}
SIM = os.environ.get("SIM_BIN") or str(FW / ".pio/build/simulator_x3/program")


def run_sim(sd: str, keys: list[tuple[float, str]], until: float) -> list[str]:
    """Keys at seconds from start; returns the screens' text (one line per refresh)."""
    script = ";".join(f"{int(t * 1000)}:{k}" for t, k in keys) + f";{int(until * 1000)}:QUIT"
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", CROSSPOINT_SIM_SD=sd, CROSSPOINT_SIM_SCREEN_TEXT="1",
               CROSSPOINT_SIM_INPUT_SCRIPT=script, CROSSPOINT_SIM_WIFI_NETWORKS="Home:-40:open")
    r = subprocess.run([SIM], cwd=FW, env=env, capture_output=True, text=True, timeout=until + 120)
    out = r.stdout + r.stderr
    with open(os.path.join(os.path.dirname(sd), "sim.log"), "a") as f:
        f.write(out)
    return [line.split("SCREEN:", 1)[1].strip() for line in out.splitlines() if "SCREEN:" in line]


SYNC = [(2.5, "ENTER"), (5.0, "LEFT"), (6.5, "ENTER"), (11.0, "ENTER")]  # decks, Menu, Sync with AnkiWeb, the network


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="sim-sync-")
    srv = Server(os.path.join(tmp, "syncserver"))
    try:
        import make_test_collection
        make_test_collection.main(os.path.join(tmp, "desk"))
        desk = Collection(os.path.join(tmp, "desk", "test.anki2"))
        auth = desk.sync_login("u", "p", srv.endpoint)
        out = desk.sync_collection(auth, False)
        desk.close_for_full_sync()
        desk.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=True)
        desk.reopen(after_full_sync=True)
        tb.desktop_sync(desk, srv)

        d = os.path.join(tmp, "bridge")
        s = settings.Settings(decks=["Science", "한국어"], device="x3")
        token = settings.new_token(s)
        settings.save(s, d)
        col = engine.open_collection(d)
        ankiweb.login(col, d, "u", "p", srv.endpoint)
        col.close()
        port = free_port()
        server.Handler.data_dir = d
        httpd = server.ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        root = settings.folders(d)["reader"]

        # A reader whose decks came over a sync before (here: the protocol in Python).
        sd = os.path.join(tmp, "sd")
        os.makedirs(sd)
        SimReader(sd, base, token).sync()

        # 1. No bridge file: the screen says how to add one.
        screens = run_sim(sd, SYNC[:3] + [(9.0, "BACK")], 12)
        tb.check(any("No bridge set up" in x for x in screens), "without the bridge file the reader says so",
                 screens[-5:])

        # 1b. A file without a token: the screen says what is wrong with it, and keeps it.
        with open(os.path.join(sd, "minianki-bridge.txt"), "w") as f:
            f.write(f"url={base}\n")
        screens = run_sim(sd, SYNC[:3] + [(9.0, "BACK")], 12)
        tb.check(any("No token in minianki-bridge.txt" in x for x in screens) and
                 os.path.exists(os.path.join(sd, "minianki-bridge.txt")),
                 "a file without a token says so", screens[-3:])

        # 2. Answers on the reader, an edit on desktop, then Sync with AnkiWeb on the reader.
        with open(os.path.join(sd, "minianki-bridge.txt"), "w") as f:
            f.write(f"url={base}\ntoken={token}\nverify=0\n")
        r = Reader(sd)
        cids = list(r.cards)[:4]
        now = int(time.time() * 1000)
        for k, cid in enumerate(cids):
            r.answer(cid, k + 1, now + k * 1000)
        r.write()
        nid = desk.db.scalar("select n.id from notes n join cards c on c.nid = n.id join decks d on d.id = c.did "
                             "where d.name = 'Science' limit 1")
        note = desk.get_note(nid)
        note.fields[0] += " (edited on desktop)"
        desk.update_note(note)
        tb.desktop_sync(desk, srv)
        screens = run_sim(sd, SYNC + [(60.0, "BACK")], 66)
        tb.check(any("Synced" in x for x in screens), "the reader shows Synced", [x for x in screens if "ync" in x][-6:])
        tb.desktop_sync(desk, srv)
        got = {c: desk.db.scalar("select ease from revlog where cid = ? order by id desc limit 1", c) for c in cids}
        tb.check(got == {c: k + 1 for k, c in enumerate(cids)}, "desktop has the reader's 4 reviews", got)
        texts = b"".join(open(os.path.join(dp, fn), "rb").read() for dp, _, fs in os.walk(os.path.join(sd, "anki"))
                         for fn in fs if fn == "text.bin")
        tb.check(b"edited on desktop" in texts, "the desktop edit reached the reader")
        tb.check(not same(sd, root), "the reader's files match the bridge's export", same(sd, root))
        tb.check(not os.path.exists(os.path.join(sd, "anki", "reviews.log")), "the merged log left the reader")
        tb.check(not os.path.exists(os.path.join(sd, "minianki-bridge.txt")) and
                 os.path.exists(os.path.join(sd, ".crosspoint", "anki-bridge.txt")),
                 "the bridge file moved into the reader's protected settings")
        prog = open(os.path.join(sd, ".crosspoint", "anki-bridge-progress")).read().split("\t")
        cur = json.load(open(os.path.join(d, "plans", "current.json")))
        tb.check(prog[0] == cur["id"] and int(prog[1]) == cur["count"] == cur["done"],
                 "the reader and bridge agree the transfer finished", (prog, cur))
        tb.check(any("miniAnki" in x for x in screens[-3:]), "Back returns to the deck list", screens[-3:])

        # 3. A reader with no decks yet (only the bridge file) gets them.
        fresh = os.path.join(tmp, "fresh")
        os.makedirs(fresh)
        shutil.copy(os.path.join(sd, ".crosspoint", "anki-bridge.txt"), os.path.join(fresh, "minianki-bridge.txt"))
        shutil.copy(os.path.join(sd, "Anki.x3anki"), fresh)  # what goToAnki makes on a reader without decks
        # A new reader for the same account: the bridge's staging folder starts over.
        screens = run_sim(fresh, SYNC + [(60.0, "BACK")], 66)
        tb.check(any("Synced" in x for x in screens) and os.path.exists(os.path.join(fresh, "anki", "export.json")),
                 "a reader with no decks gets them", [x for x in screens if "ync" in x][-6:])
        tb.check(not same(fresh, root), "its files match the bridge's export", same(fresh, root))
        httpd.shutdown()
        desk.close()
    finally:
        srv.stop()
        print("logs in", tmp)
    print("PASS" if tb.ok else "FAILED")
    return 0 if tb.ok else 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    # Qt (fonts and images, drawn in the server's threads) can crash while Python shuts
    # down after the result is printed; the result is the exit code.
    os._exit(code)
