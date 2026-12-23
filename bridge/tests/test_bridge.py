"""The bridge end to end, with Anki's own sync server standing in for AnkiWeb.

- "desktop": a collection (tools/make_test_collection.py) uploaded to the sync server
- the bridge: signs in, serves the reader API on a local port
- the reader: a folder as its SD card, driven by SimReader (PROTOCOL.md, as the
  firmware does it) and answering cards with tools/test_merge.Reader (the firmware's
  scheduler through ankicore)

Checks: the reader ends up with exactly the bridge's export; its reviews (all four
ratings) reach "desktop" through the sync server; a desktop change reaches the reader;
a transfer cut short at any step (reported or not) is finished by the next sync.

    QT_QPA_PLATFORM=offscreen python bridge/tests/test_bridge.py
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "bridge"), str(REPO / "tools"), str(REPO / "addon")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import minianki_bridge  # noqa: E402,F401  (sets up the add-on path)
from minianki_bridge import ankiweb, engine, planner, server, settings  # noqa: E402

from anki.collection import Collection  # noqa: E402
from test_anki_sync import Server, free_port  # noqa: E402
from test_merge import FIRMWARE, Reader  # noqa: E402
from x4proanki import wifi  # noqa: E402

ok = True


def check(cond, msg, seen=None) -> None:
    global ok
    ok &= bool(cond)
    print(("ok   " if cond else "FAIL ") + msg + ("" if cond else f": {seen}"))


class Cut(Exception):
    pass


class SimReader:
    """The firmware's side of PROTOCOL.md, on a folder."""

    def __init__(self, sd: str, base: str, token: str):
        self.sd, self.base, self.token = sd, base, token
        self.plan, self.done = "", 0  # what the firmware keeps in /.minianki/bridge-progress

    def _req(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None) -> bytes:
        req = urllib.request.Request(self.base + path, data=body, method=method,
                                     headers={"Authorization": f"Bearer {self.token}", **(headers or {})})
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.read()

    @staticmethod
    def _kv(data: bytes) -> dict:
        return dict(line.split("\t", 1) for line in data.decode().splitlines() if "\t" in line)

    def snapshot(self) -> bytes:
        anki = os.path.join(self.sd, "anki")
        parts = []
        if os.path.isdir(anki):
            lines = []  # everything under /anki, as the firmware lists it
            for dp, dirs, fs in os.walk(anki):
                rel = os.path.relpath(dp, anki)
                for n in sorted(dirs):
                    lines.append(f"{n if rel == '.' else rel + '/' + n}\td\t0")
                for n in sorted(fs):
                    lines.append(f"{n if rel == '.' else rel + '/' + n}\tf\t{os.path.getsize(os.path.join(dp, n))}")
            parts.append(("listing", "".join(x + "\n" for x in lines).encode()))
            for n in ("export.json", "sending.json", "state.json", "reviews.log"):
                p = os.path.join(anki, n)
                if os.path.isfile(p):
                    parts.append((n, open(p, "rb").read()))
        return b"".join(f"{n}\t{len(d)}\n".encode() + d for n, d in parts)

    def sync(self, stop_after: int | None = None, report: bool = True) -> dict:
        body = self.snapshot()
        job = self._kv(self._req("POST", "/api/sync", body, {
            "X-Minianki-Version": FIRMWARE, "X-Minianki-Time": str(int(time.time())),
            "X-Minianki-Plan": self.plan, "X-Minianki-Done": str(self.done)}))["job"]
        while True:
            st = self._kv(self._req("GET", f"/api/job/{job}"))
            if st["state"] != "running":
                break
            time.sleep(0.2)
        if st["state"] == "error":
            return st
        self.plan, self.done = st["plan"], 0
        count = int(st["count"])
        i = 0
        while i < count:
            lines = self._req("GET", f"/api/plan/{self.plan}/steps?from={i}&count=50").decode().splitlines()
            j = 0
            while j < len(lines):
                if stop_after is not None and i >= stop_after:
                    if report:
                        self._req("POST", f"/api/plan/{self.plan}/done", str(self.done).encode())
                    raise Cut()
                f = lines[j].split("\t")
                j += 1
                names = []
                if f[0] == "K":
                    names = self._req("GET", f"/api/plan/{self.plan}/file/{i}").decode().splitlines()
                    assert len(names) == int(f[2])
                self.apply(i, f, names)
                i += 1
                self.done = i
        self._req("POST", f"/api/plan/{self.plan}/done", str(self.done).encode())
        return st

    def apply(self, i: int, f: list[str], names: list[str]) -> None:
        local = os.path.join(self.sd, f[1].lstrip("/"))
        if f[0] == "P":
            data = self._req("GET", f"/api/plan/{self.plan}/file/{i}")
            assert len(data) == int(f[2])
            os.makedirs(os.path.dirname(local), exist_ok=True)
            with open(local + ".part", "wb") as fh:
                fh.write(data)
            os.replace(local + ".part", local)
        elif f[0] == "D":
            if os.path.isfile(local):
                os.remove(local)
        elif f[0] == "M":
            os.makedirs(local, exist_ok=True)
        elif f[0] == "R":
            shutil.rmtree(local, ignore_errors=True)
        elif f[0] == "K":
            if os.path.isdir(local):
                for n in os.listdir(local):
                    if n not in names:
                        p = os.path.join(local, n)
                        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        else:
            raise AssertionError(f"unknown step {f}")


def tree(root: str) -> dict[str, str]:
    """SD path -> sha1 of the export's files (what wifi sends)."""
    return {sd: hashlib.sha1(open(p, "rb").read()).hexdigest() for sd, p in wifi._local_files(root).items()}


def reader_tree(sd: str) -> dict[str, str]:
    out = tree(sd)
    out.pop("/anki/firmware.txt", None)
    return out


def same(sd: str, root: str) -> dict:
    """Where the reader's files differ from the bridge's export. A deck's cards.bin is
    rewritten on the reader as it answers (the firmware's own records), so for a deck
    that was not sent again only its size must match, as with a Wi-Fi sync."""
    a, b = reader_tree(sd), tree(root)
    diff = {}
    for k in set(a) | set(b):
        if a.get(k) == b.get(k):
            continue
        if k.endswith("/cards.bin") and k in a and k in b and \
                os.path.getsize(os.path.join(sd, k.lstrip("/"))) == os.path.getsize(os.path.join(root, k.lstrip("/"))):
            continue
        diff[k] = (a.get(k), b.get(k))
    return diff


def desktop_sync(col, srv) -> None:
    auth = col.sync_login("u", "p", srv.endpoint)
    out = col.sync_collection(auth, False)
    assert out.required in (out.NO_CHANGES, out.NORMAL_SYNC), out.required
    col.sync_media(auth)
    while col.media_sync_status().active:
        time.sleep(0.2)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="bridge-test-")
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
        desktop_sync(desk, srv)

        d = os.path.join(tmp, "bridge")
        s = settings.Settings(decks=["Science", "한국어"], device="x3")
        token = settings.new_token(s)
        settings.save(s, d)
        settings.folders(d)
        col = engine.open_collection(d)
        ankiweb.login(col, d, "u", "p", srv.endpoint)
        col.close()
        check(oct(os.stat(ankiweb.auth_path(d)).st_mode)[-3:] == "600", "the AnkiWeb key is readable by its owner only")
        saved = json.load(open(ankiweb.auth_path(d)))
        check(set(saved) == {"hkey", "endpoint", "username"}, "only AnkiWeb's key is stored, not the password", saved)

        port = free_port()
        server.Handler.data_dir = d
        httpd = server.ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"

        # A wrong token is refused.
        try:
            urllib.request.urlopen(urllib.request.Request(base + "/api/ping",
                                                          headers={"Authorization": "Bearer nope"}))
            check(False, "a wrong token is refused")
        except urllib.error.HTTPError as e:
            check(e.code == 401, "a wrong token is refused", e.code)

        sd = os.path.join(tmp, "sd")
        os.makedirs(sd)
        rd = SimReader(sd, base, token)

        # 1. First sync: the reader gets the decks.
        st = rd.sync()
        check(st["state"] == "done", "first sync finishes", st)
        root = settings.folders(d)["reader"]
        check(reader_tree(sd) == tree(root) and tree(root), "the reader holds exactly the bridge's export",
              same(sd, root))
        check(any(p.endswith(".pxc") for p in reader_tree(sd)), "card images reached the reader")
        check(os.path.isdir(os.path.join(sd, ".fonts")), "the card font reached the reader")

        # 1b. A desktop change before the bridge's next sync (its first export's settings were
        # not on AnkiWeb yet) must not make the reader's decks look like another collection's.
        n0 = desk.db.scalar("select id from notes limit 1")
        n0n = desk.get_note(n0)
        n0n.fields[-1] += " "
        desk.update_note(n0n)
        desktop_sync(desk, srv)
        st = rd.sync()
        check(st["state"] == "done", "a desktop change right after the first sync is fine", st)

        # 2. A sync with nothing new changes nothing.
        before = reader_tree(sd)
        st = rd.sync()
        check(st["state"] == "done" and reader_tree(sd) == before, "a sync with nothing new keeps the decks", st)

        # 3. The reader answers cards with all four ratings; the reviews reach "desktop".
        r = Reader(sd)
        cids = list(r.cards)[:4]
        now = int(time.time() * 1000)
        for k, cid in enumerate(cids):
            r.answer(cid, k + 1, now + k * 1000)
        r.write()
        st = rd.sync()
        check(st["state"] == "done" and "4 reviews added" in st.get("summary", ""), "the reader's 4 reviews merged", st)
        check(not os.path.exists(os.path.join(sd, "anki", "reviews.log")), "the merged log left the reader")
        desktop_sync(desk, srv)
        got = {cid: desk.db.scalar("select ease from revlog where cid = ? order by id desc limit 1", cid) for cid in cids}
        check(got == {cid: k + 1 for k, cid in enumerate(cids)}, "desktop has the reviews (Again, Hard, Good, Easy)", got)

        # 4. A change on desktop reaches the reader.
        nid = desk.db.scalar("select n.id from notes n join cards c on c.nid = n.id join decks d on d.id = c.did "
                             "where d.name = 'Science' limit 1")
        note = desk.get_note(nid)
        note.fields[0] = note.fields[0] + " (edited on desktop)"
        desk.update_note(note)
        desktop_sync(desk, srv)
        st = rd.sync()
        texts = b"".join(open(os.path.join(dp, fn), "rb").read() for dp, _, fs in os.walk(os.path.join(sd, "anki"))
                         for fn in fs if fn == "text.bin")
        check(st["state"] == "done" and b"edited on desktop" in texts, "a desktop edit reached the reader", st)
        check(not same(sd, root), "the reader still holds the bridge's export", same(sd, root))

        # 5. Transfers cut short at every kind of point are finished by the next sync.
        for k, report in ((1, True), (3, False), (6, True), (10, False)):
            note.fields[0] = note.fields[0] + f" cut{k}"
            desk.update_note(note)
            desktop_sync(desk, srv)
            try:
                rd.sync(stop_after=k, report=report)
                cut = False
            except Cut:
                cut = True
            st = rd.sync()
            check(st["state"] == "done" and not same(sd, root),
                  f"a transfer cut after {k} steps ({'reported' if report else 'not reported'}"
                  f"{'' if cut else ', it was shorter'}) is finished next sync",
                  same(sd, root))

        # 6. Reviews made while a cut transfer left the old export whole still arrive.
        note.fields[0] = note.fields[0] + " again"
        desk.update_note(note)
        desktop_sync(desk, srv)
        try:
            rd.sync(stop_after=1)
        except Cut:
            pass
        if os.path.exists(os.path.join(sd, "anki", "export.json")):
            r = Reader(sd)
            cid = cids[0]
            r.answer(cid, 3, int(time.time() * 1000) + 60_000)
            r.write(append=True)
            st = rd.sync()
            desktop_sync(desk, srv)
            n = desk.db.scalar("select count() from revlog where cid = ?", cid)
            check(st["state"] == "done" and n >= 2, "a review made after a cut transfer reaches desktop", (st, n))

        # 7. A deck deleted on the reader leaves the bridge settings (and is not sent again).
        check(settings.load(d).decks == ["Science", "한국어"], "deck settings unchanged so far")
        exp = json.load(open(os.path.join(sd, "anki", "export.json")))
        di = [x["name"] for x in exp["decks"]].index("Science")
        with open(os.path.join(sd, "anki", "reviews.log"), "a") as fh:
            fh.write(f"X,{exp['export_id']},9001,{di},{int(time.time() * 1000)}\n")
        st = rd.sync()
        exp = json.load(open(os.path.join(sd, "anki", "export.json")))
        names = [x["name"] for x in exp["decks"]]
        check(st["state"] == "done" and settings.load(d).decks == ["한국어"] and "Science" not in names,
              "a deck deleted on the reader leaves it and the bridge settings", (st, settings.load(d).decks, names))
        st = rd.sync()
        check("Science" not in [x["name"] for x in json.load(open(os.path.join(sd, "anki", "export.json")))["decks"]],
              "the deleted deck does not come back")
        # 8. A power cut at every step, the reader having saved its progress only every
        # 8 steps (as the firmware does): each next sync finishes, and the bridge keeps its copy.
        knid = desk.db.scalar("select n.id from notes n join cards c on c.nid = n.id join decks d on d.id = c.did "
                              "where d.name like '한국어%' limit 1")
        note = desk.get_note(knid)
        k = 1
        while True:
            note.fields[0] = note.fields[0] + f" p{k}"
            desk.update_note(note)
            desktop_sync(desk, srv)
            try:
                rd.sync(stop_after=k, report=False)
                break  # the plan was shorter than k: every cut point was tried
            except Cut:
                pass
            rd.done = (rd.done // 8) * 8
            st = rd.sync()
            ok_k = st["state"] == "done" and not same(sd, root) and any(p.endswith("/cards.bin") for p in tree(root))
            check(ok_k, f"a power cut after {k} steps (progress saved every 8) is finished next sync",
                  (st, same(sd, root), sorted(tree(root))[:5]))
            k += 1

        # 9. The bridge loses its list of what the reader holds: images already there are not sent again.
        os.remove(os.path.join(root, "wifi-manifest.json"))
        note.fields[0] = note.fields[0] + " again2"
        desk.update_note(note)
        desktop_sync(desk, srv)
        st = rd.sync()
        steps = planner.load_plan(d, st["plan"])["steps"]
        images = [x for x in steps if x[0] == "P" and x[1].endswith((".png", ".pxc"))]
        check(st["state"] == "done" and not images and not same(sd, root),
              "images the reader has are not sent again", (st, [x[1] for x in images], same(sd, root)))

        # 10. Every deck deleted on the reader: the sync goes on, and the reader has no decks.
        exp = json.load(open(os.path.join(sd, "anki", "export.json")))
        with open(os.path.join(sd, "anki", "reviews.log"), "a") as fh:
            for di in range(len(exp["decks"])):
                fh.write(f"X,{exp['export_id']},{9100 + di},{di},{int(time.time() * 1000)}\n")
        st = rd.sync()
        left = [x["name"] for x in json.load(open(os.path.join(sd, "anki", "export.json")))["decks"]]
        check(st["state"] == "done" and settings.load(d).decks == [] and not left,
              "deleting every deck on the reader leaves it without decks", (st, settings.load(d).decks, left))
        st = rd.sync()
        check(st["state"] == "done", "and the next sync still works", st)

        httpd.shutdown()
        desk.close()
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    # Qt (fonts and images, drawn in the server's threads) can crash while Python shuts
    # down after the result is printed; the result is the exit code.
    os._exit(code)
