"""One sync of the reader, the way the add-on's Wi-Fi sync does it (addon/x4proanki/
__init__.py `_sync` -> `_merge` -> `_write`/`_send`), with AnkiWeb before and after and
no questions:

1. settle the last plan (what the reader finished of it)
2. AnkiWeb -> the bridge's collection (and images)
3. the reader's snapshot -> the staging folder (wifi.pull)
4. the add-on's checks; which decks go on the reader (settings, less decks deleted there)
5. merge the reader's log; compare; export the changed decks (or only drop the merged log)
6. the bridge's collection -> AnkiWeb
7. what the reader must change, as a plan (wifi.push, recorded)

Where the add-on would ask: reviews Anki lost (a full download from AnkiWeb) are
added again; a reader holding another collection's decks, or an unfinished transfer
with reviews waiting, stops the sync with the reason.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

from x4proanki import backup, checks, exporter, fmt, merger, readerdecks, readerstate

from . import ankiweb, planner
from .settings import Settings, folders

LOCK = threading.Lock()  # one sync at a time: one collection, one reader


class SyncStopped(RuntimeError):
    """The sync stopped before changing the reader; the message says why (shown on the reader)."""


@dataclass
class Result:
    plan: dict
    reviews: int = 0
    exported: bool = False
    converted: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"{self.reviews} reviews added" if self.reviews else "no new reviews"]
        if self.exported:
            parts.append(f"decks updated ({self.converted} cards)")
        else:
            parts.append("decks up to date")
        return "; ".join(parts + self.notes)


def collection_path(d: str) -> str:
    return os.path.join(folders(d)["collection"], "collection.anki2")


def open_collection(d: str):
    from anki.collection import Collection
    return Collection(collection_path(d))


def _deck_ids(col, names: list[str]) -> list[int]:
    out = []
    for n in names:
        did = col.decks.id_for_name(n)
        if not did or not col.decks.get(did, default=False):
            raise SyncStopped(f"The deck '{n}' in the bridge settings is not in your collection.")
        out.append(did)
    return out


def choose_decks(col, root: str, rd: readerdecks.ReaderDecks, s: Settings, save_settings) -> str | None:
    """The settings' decks are the reader's; a deck deleted on the reader (its log's X
    lines, already applied to `rd`) is also taken out of the settings."""
    names = {did: col.decks.name(did) for did in readerdecks._names(col)}
    try:
        export = readerstate.reader_export(root)
    except (OSError, ValueError):
        export = None
    if export and "roots" in export:
        before = set(readerdecks.included(col, [i for i in export["roots"] if i in names],
                                          [i for i in export.get("excluded", []) if i in names]))
        after = set(readerdecks.included(col, rd.roots, rd.excluded))
        gone = before - after
        kept = [n for n in s.decks if col.decks.id_for_name(n) not in gone]
        if kept != s.decks:
            s.decks = kept
            save_settings(s)
            if not kept:
                return None  # every deck was deleted on the reader: it gets an export without decks
    wanted = _deck_ids(col, s.decks)
    if not wanted and not rd.roots:
        # Nothing to put on the reader; its log (if any) is still merged.
        return "no decks are set on the bridge (its decks add command)"
    if not s.decks:
        return None  # no list in the settings: the reader keeps what it has
    for did in wanted:
        if did not in rd.roots:
            readerdecks.add(col, rd, did)
    for did in list(rd.roots):
        if did not in wanted:
            readerdecks.remove(col, rd, did)
    return None


def run(d: str, s: Settings, snap: planner.Snapshot, save_settings, progress=lambda _t: None) -> Result:
    f = folders(d)
    root, state_dir = f["reader"], f["state"]
    with LOCK:
        done = planner.settle(d, root, snap)
        col = open_collection(d)
        try:
            notes: list[str] = []
            if done is not None:
                notes.append(f"finished the last transfer's first {done} steps" if done else
                             "the last transfer had not started")
            progress("Syncing with AnkiWeb...")
            ankiweb.sync(col, d, progress)
            progress("Reading the reader's files...")
            dev = planner.pull(snap, root)
            exporter.restore_interrupted(root)
            try:
                checks.before_sync(col, root, state_dir, snap.version, snap.clock)
            except checks.StopSync as e:
                raise SyncStopped(str(e)) from e
            try:
                rd = readerdecks.read(col, root, [])
            except readerdecks.ReaderDecksError as e:
                if e.unfinished and not merger.pending_count(col, root, state_dir):
                    rd = readerdecks.ReaderDecks()  # an unfinished transfer with nothing waiting: write anew
                else:
                    raise SyncStopped(str(e)) from e
            if rd.other_collection and _adopt_collection_id(col, root):
                rd = readerdecks.read(col, root, [])
            if rd.other_collection:
                raise SyncStopped("The reader holds decks of another Anki collection. Sync it from the computer "
                                  "that sent them (or clear its /anki folder) first.")
            deck_note = choose_decks(col, root, rd, s, save_settings)
            if deck_note:
                notes.append(deck_note)
            try:
                _n, readd = merger.missing_reviews(col, state_dir)
            except Exception:  # noqa: BLE001 — the kept logs are only a safety net
                readd = []
            progress("Adding the reader's reviews...")
            rep = merger.merge_log(col, root, state_dir, before_write=lambda: _backup(col, d, s),
                                   readd=readd, keep_logs=s.keep_logs)
            try:
                changes = exporter.compare(col, root, state_dir, rd.roots, rd.excluded, device=s.device)
            except Exception as e:  # noqa: BLE001 — cannot tell: make the export again
                changes = exporter.Changes([f"could not compare with the reader's export ({e})"], full=True)
            res = Result(plan={}, reviews=rep.reviews)
            if changes:
                progress("Converting cards for the reader...")
                try:
                    backup.save_reader(root, state_dir, s.keep_reader_backups)
                except OSError:
                    pass
                exp = exporter.export_decks(col, rd.roots, root, state_dir, font_file=s.font_file or None,
                                            excluded=rd.excluded, device=s.device, changes=changes,
                                            keep_logs=s.keep_logs)
                res.exported, res.converted = True, exp.converted
            else:
                exporter.finish_sync(root)
            # Always: besides the reviews, the export may have changed the collection (its
            # miniAnki collection id, unburied cards), and a change left here can be
            # replaced by another device's before it reaches AnkiWeb.
            progress("Sending the changes to AnkiWeb...")
            try:
                ankiweb.sync(col, d, progress, media=False)
            except ankiweb.AnkiWebError as e:
                notes.append(f"AnkiWeb gets these changes next sync ({e})")
            res.plan = planner.make_plan(dev, root, d)
            res.notes = notes
            return res
        finally:
            col.close()


def _adopt_collection_id(col, root: str) -> bool:
    """The collection lost its miniAnki id (set by the bridge's first export, then
    replaced by another device's settings before it reached AnkiWeb) while the reader
    holds this collection's decks (every deck id there is in it): takes the reader's id
    back. Never when the collection has an id of its own."""
    if fmt.collection_id(col):
        return False
    try:
        export = readerstate.reader_export(root) or {}
    except (OSError, ValueError):
        return False
    ids = [d.get("id") for d in export.get("decks", [])]
    if not export.get("collection") or not ids or not all(col.decks.get(i, default=False) for i in ids):
        return False
    col.set_config(fmt.COLLECTION_ID_KEY, export["collection"])
    return True


def _backup(col, d: str, s: Settings) -> None:
    if s.keep_collection_backups <= 0:
        return
    try:
        col.create_backup(backup_folder=folders(d)["backups"], force=True, wait_for_completion=True)
    except Exception:  # noqa: BLE001 — no room for a backup must not stop the reader's sync
        pass


def reader_clock(header: str | None) -> float | None:
    try:
        return float(header) - time.time() if header else None
    except ValueError:
        return None

