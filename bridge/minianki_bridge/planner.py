"""The reader as the add-on's Wi-Fi code sees it, run against a snapshot the reader
uploaded, so that the add-on's own pull and push (addon/x4proanki/wifi.py) decide what
the reader must change, in their careful order.

`wifi.pull` reads the snapshot (the reader's /anki listing and its export.json,
sending.json, state.json and reviews.log). `wifi._push` then "sends": every request
it would make of the reader is recorded as one step of a Plan instead, which the
reader carries out in order (see PROTOCOL.md for the step lines).

The list of files the reader holds (the staging folder's wifi-manifest.json) is
updated by push as it goes. Each change to it is tagged with how many steps came
before it, so that when the reader reports it finished only k steps, the list can be
put back to exactly what it holds (settle()): the next sync then sends the rest, as
a Wi-Fi sync taken up again does.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass, field

from x4proanki import fontgen, wifi

ANKI = wifi.ANKI


class SnapshotError(ValueError):
    pass


@dataclass
class Snapshot:
    """What the reader uploaded at the start of a sync."""
    files: dict[str, bytes] = field(default_factory=dict)  # name in /anki -> content
    listing: dict[str, dict[str, dict]] | None = None  # folder ("/anki", "/anki/decks/1") -> its entries
    # (None: the reader has no /anki)
    version: str | None = None  # its firmware version
    clock: float | None = None  # its clock less the bridge's (seconds)
    plan: str = ""  # the last plan it was given
    done: int = 0  # how many steps of that plan it finished


def parse_upload(body: bytes) -> tuple[dict[str, bytes], dict[str, dict[str, dict]] | None]:
    """The sync request body: parts of `<name>\\t<size>\\n` then <size> bytes.
    The part `listing` (one line per entry anywhere under /anki: `<path from /anki>\\t<d|f>\\t<size>`;
    absent: no /anki on the reader) is the listing, every other part a file of /anki."""
    files: dict[str, bytes] = {}
    listing: dict[str, dict[str, dict]] | None = None
    i = 0
    while i < len(body):
        nl = body.find(b"\n", i)
        if nl < 0:
            raise SnapshotError("cut short")
        try:
            name, size = body[i:nl].decode().split("\t")
            size_n = int(size)
        except ValueError as e:
            raise SnapshotError(f"bad part header {body[i:nl][:80]!r}") from e
        data = body[nl + 1:nl + 1 + size_n]
        if len(data) != size_n:
            raise SnapshotError(f"part {name} cut short")
        i = nl + 1 + size_n
        if name == "listing":
            listing = {ANKI: {}}
            for line in data.decode("utf-8", "replace").splitlines():
                if not line:
                    continue
                rel, kind, sz = (line.split("\t") + ["0", "0"])[:3]
                rel = rel.strip("/")
                if not rel or ".." in rel.split("/"):
                    continue
                folder, _, n = (ANKI + "/" + rel).rpartition("/")
                listing.setdefault(folder, {})[n] = {"isDirectory": kind == "d", "size": int(sz or 0)}
                if kind == "d":
                    listing.setdefault(folder + "/" + n, {})
        elif "/" in name or name.startswith(".") or not name:
            raise SnapshotError(f"bad file name {name!r}")
        else:
            files[name] = data
    return files, listing


class SnapshotDevice:
    """wifi.Device for the pull: answers from the snapshot. For the push it records
    the requests as plan steps."""

    def __init__(self, snap: Snapshot, plan: "PlanBuilder | None" = None):
        self.snap, self.plan = snap, plan
        self.clock = snap.clock
        self.notify = self.cancelled = None

    # ---- read (pull)
    def listdir(self, path: str) -> dict[str, dict] | None:
        if self.snap.listing is None:
            return None
        return self.snap.listing.get(path.rstrip("/"))  # None: no such folder

    def download(self, path: str) -> bytes:
        name = path[len(ANKI) + 1:] if path.startswith(ANKI + "/") else None
        if name is None or name not in self.snap.files:
            raise wifi.HttpError(f"404 {path}")
        return self.snap.files[name]

    def status(self) -> dict:
        return {}

    # ---- write (push): plan steps
    def mkdir(self, parent: str, name: str) -> None:
        self.plan.step(("M", (parent.rstrip("/") + "/" + name)))

    def delete(self, paths: list[str]) -> None:
        for p in paths:
            self.plan.step(("D", p))

    def upload(self, folder: str, name: str, data: bytes) -> None:
        self.plan.put(folder.rstrip("/") + "/" + name, data)

    def upload_font(self, family: str, name: str, data: bytes) -> None:
        self.plan.put(f"/.fonts/{family}/{name}", data)

    def delete_font(self, family: str) -> None:
        self.plan.step(("R", f"/.fonts/{family}"))


class PlanUploader:
    """Stands in for wifi.Uploader in the push: every upload is a step."""
    fast = False  # the reader replaces files itself: nothing is removed before it is sent again

    def __init__(self, dev: SnapshotDevice):
        self.dev = dev

    def put(self, folder: str, name: str, data: bytes, make_folder) -> None:
        self.dev.upload(folder, name, data)

    def close(self) -> None:
        pass


class LoggedManifest(dict):
    """The list of sent files; every change is noted with the number of steps before it."""

    def __init__(self, data: dict, plan: "PlanBuilder"):
        super().__init__(data)
        self.plan, self.changes = plan, []

    def __setitem__(self, k, v):
        self.changes.append([len(self.plan.steps), k, v])
        super().__setitem__(k, v)

    def pop(self, k, *default):
        if k in self:
            self.changes.append([len(self.plan.steps), k, None])
        return super().pop(k, *default)

    def __delitem__(self, k):
        self.changes.append([len(self.plan.steps), k, None])
        super().__delitem__(k)


class PlanBuilder:
    """Steps (tuples): ("P", path, size, source) write a file; ("D", path) delete a file;
    ("M", path) make a folder; ("R", path) remove a folder with all in it;
    ("K", folder, [names]) remove everything in a folder but these names."""

    def __init__(self, root: str, dir_: str):
        self.root, self.dir, self.steps = root, dir_, []
        self.blobs = os.path.join(dir_, "blobs")
        os.makedirs(self.blobs, exist_ok=True)
        self.local = wifi._local_files(root)  # SD path -> file in the staging folder

    def step(self, s: tuple) -> None:
        self.steps.append(s)

    def put(self, sd: str, data: bytes) -> None:
        path = self.local.get(sd)
        if path is None or os.path.getsize(path) != len(data):
            # Made for this send only (sending.json): kept with the plan.
            path = os.path.join(self.blobs, str(len(self.steps)))
            with open(path, "wb") as f:
                f.write(data)
        self.steps.append(("P", sd, len(data), path))


def _keep_only(dev: SnapshotDevice, folder: str, names: set[str]) -> None:
    dev.plan.step(("K", folder, sorted(names)))


def _remove_folder(dev: SnapshotDevice, path: str) -> None:
    dev.plan.step(("R", path))


# ------------------------------------------------------------------ plans on disk

def _plans_dir(data_dir: str) -> str:
    return os.path.join(data_dir, "plans")


def _current(data_dir: str) -> dict | None:
    try:
        with open(os.path.join(_plans_dir(data_dir), "current.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_plan(data_dir: str, plan_id: str) -> dict | None:
    cur = _current(data_dir)
    if not cur or cur.get("id") != plan_id:
        return None
    with open(os.path.join(_plans_dir(data_dir), plan_id, "steps.json"), encoding="utf-8") as f:
        cur["steps"] = json.load(f)
    return cur


def pull(snap: Snapshot, root: str) -> SnapshotDevice:
    dev = SnapshotDevice(snap)
    wifi.pull(dev, root)
    return dev


def make_plan(dev: SnapshotDevice, root: str, data_dir: str) -> dict:
    """The push as a plan; the staging folder's list of sent files becomes the one after it."""
    plan_id = uuid.uuid4().hex[:16]
    pdir = os.path.join(_plans_dir(data_dir), plan_id)
    builder = PlanBuilder(root, pdir)
    dev.plan = builder
    before = wifi._load_manifest(root)
    manifest = LoggedManifest(before, builder)
    # _push asks the reader for these two through module functions, not the device.
    saved = (wifi._keep_only, wifi._remove_folder)
    wifi._keep_only, wifi._remove_folder = _keep_only, _remove_folder
    try:
        sent = wifi._push(dev, root, manifest, PlanUploader(dev), lambda _t: None, lambda: False)
    finally:
        wifi._keep_only, wifi._remove_folder = saved
    wifi._save_manifest(root, dict(manifest))
    with open(os.path.join(pdir, "steps.json"), "w", encoding="utf-8") as f:
        json.dump(builder.steps, f)
    with open(os.path.join(pdir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"before": before, "changes": manifest.changes}, f)
    # The step that writes the new export.json: a reader holding that export has done it.
    export_step = next((i for i, st in enumerate(builder.steps) if st[0] == "P" and st[1] == wifi.EXPORT), None)
    export_id = None
    if export_step is not None:
        try:
            with open(builder.steps[export_step][3], encoding="utf-8") as f:
                export_id = json.load(f).get("export_id")
        except (OSError, ValueError):
            export_step = None
    cur = {"id": plan_id, "count": len(builder.steps), "sent": sent, "done": None,
           "export_step": export_step, "export_id": export_id}
    _write_current(data_dir, cur)
    for old in os.listdir(_plans_dir(data_dir)):  # only the current plan is kept
        if old not in (plan_id, "current.json"):
            shutil.rmtree(os.path.join(_plans_dir(data_dir), old), ignore_errors=True)
    return cur


def _write_current(data_dir: str, cur: dict) -> None:
    tmp = os.path.join(_plans_dir(data_dir), "current.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in cur.items() if k != "steps"}, f)
    os.replace(tmp, os.path.join(_plans_dir(data_dir), "current.json"))


def report_done(data_dir: str, plan_id: str, done: int) -> bool:
    """The reader finished `done` steps of the plan. True: the plan is known."""
    cur = _current(data_dir)
    if not cur or cur.get("id") != plan_id:
        return False
    cur["done"] = max(0, min(int(done), cur["count"]))
    _write_current(data_dir, cur)
    return True


def settle(data_dir: str, root: str, snap: Snapshot) -> int | None:
    """Before a new sync: if the last plan was not finished, the list of sent files is
    put back to what the reader holds (its steps up to the one it says it finished).
    Returns the number of steps taken as done (None: no plan was waiting)."""
    cur = _current(data_dir)
    if not cur or cur.get("done") == cur.get("count"):
        return None
    done = snap.done if snap.plan == cur["id"] else (cur.get("done") or 0)
    # The reader saves its progress every few steps: a reader that already holds the
    # plan's new export.json (written near the end) finished every step up to it.
    if cur.get("export_step") is not None and cur.get("export_id"):
        try:
            there = json.loads(snap.files.get("export.json") or b"null") or {}
        except ValueError:
            there = {}
        if there.get("export_id") == cur["export_id"]:
            done = max(int(done), cur["export_step"] + 1)
    done = max(0, min(int(done), cur["count"]))
    if done < cur["count"]:
        with open(os.path.join(_plans_dir(data_dir), cur["id"], "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        manifest = dict(m["before"])
        for tag, k, v in m["changes"]:
            if tag > done:
                break
            if v is None:
                manifest.pop(k, None)
            else:
                manifest[k] = v
        wifi._save_manifest(root, manifest)
    cur["done"] = cur["count"] if done == cur["count"] else done
    _write_current(data_dir, cur)
    return done


def step_lines(steps: list, start: int, count: int) -> str:
    """The steps start..start+count as PROTOCOL.md lines."""
    out = []
    for i in range(start, min(len(steps), start + count)):
        s = steps[i]
        if s[0] == "P":
            out.append(f"P\t{s[1]}\t{s[2]}")
        elif s[0] == "K":
            out.append(f"K\t{s[1]}\t{len(s[2])}")  # the names: GET .../file/<step>
        else:
            out.append(f"{s[0]}\t{s[1]}")
    return "".join(line + "\n" for line in out)


FONT_PREFIX = f"/.fonts/{fontgen.FAMILY}/"
