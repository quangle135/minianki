"""Syncing the bridge's copy of the collection with AnkiWeb, with Anki's own library
(the same sync code as Anki desktop). The bridge never uploads a whole collection:
when AnkiWeb asks for a full sync, the bridge takes AnkiWeb's copy (its own copy only
ever holds what the reader added, and those reviews are added again from the logs the
bridge keeps: merger.missing_reviews)."""

from __future__ import annotations

import json
import os
import time

from anki.collection import Collection
from anki.sync import SyncAuth
from anki.sync_pb2 import SyncCollectionResponse

Required = SyncCollectionResponse.ChangesRequired


class AnkiWebError(RuntimeError):
    pass


def auth_path(data_dir: str) -> str:
    return os.path.join(data_dir, "ankiweb-auth.json")


def login(col: Collection, data_dir: str, username: str, password: str, endpoint: str | None = None) -> None:
    """Signs in once and keeps only AnkiWeb's sync key (never the password)."""
    auth = col.sync_login(username=username, password=password, endpoint=endpoint or None)
    save_auth(data_dir, auth, username)


def save_auth(data_dir: str, auth: SyncAuth, username: str | None = None) -> None:
    path = auth_path(data_dir)
    old = load_raw(data_dir)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"hkey": auth.hkey, "endpoint": auth.endpoint or "",
                   "username": username or old.get("username", "")}, f)
    os.replace(tmp, path)


def load_raw(data_dir: str) -> dict:
    try:
        with open(auth_path(data_dir), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def load_auth(data_dir: str) -> SyncAuth:
    raw = load_raw(data_dir)
    if not raw.get("hkey"):
        raise AnkiWebError("The bridge is not signed in to AnkiWeb: run `minianki-bridge login` on the server.")
    auth = SyncAuth(hkey=raw["hkey"])
    if raw.get("endpoint"):
        auth.endpoint = raw["endpoint"]
    return auth


def sync(col: Collection, data_dir: str, progress=lambda _t: None, media: bool = True) -> str:
    """One normal sync both ways (or a full download when AnkiWeb asks for a full
    sync), then the media. Returns a short note of what happened."""
    auth = load_auth(data_dir)
    try:
        out = col.sync_collection(auth, sync_media=False)
    except Exception as e:  # noqa: BLE001 — AnkiWeb's own message says why (sign-in, network)
        raise AnkiWebError(f"AnkiWeb sync failed: {e}") from e
    if out.new_endpoint:
        auth.endpoint = out.new_endpoint
        save_auth(data_dir, auth)
    note = "AnkiWeb: no changes" if out.required == Required.NO_CHANGES else "AnkiWeb: synced"
    if out.required == Required.FULL_UPLOAD:
        # AnkiWeb holds nothing to download (a new or emptied account). The bridge's copy is
        # never the one to keep, so it does not upload it.
        raise AnkiWebError("AnkiWeb asks the bridge to upload a whole collection, which it never does. Sync "
                           "from Anki desktop or your phone first, then sync the reader again.")
    if out.required in (Required.FULL_SYNC, Required.FULL_DOWNLOAD):
        progress("Downloading your collection from AnkiWeb...")
        col.close_for_full_sync()
        try:
            col.full_upload_or_download(auth=auth, server_usn=out.server_media_usn, upload=False)
        finally:
            col.reopen(after_full_sync=True)
        note = "AnkiWeb: downloaded the whole collection"
    if media:
        progress("Syncing images with AnkiWeb...")
        sync_media(col, auth)
    return note


def sync_media(col: Collection, auth: SyncAuth, timeout: float = 3600) -> None:
    col.sync_media(auth)
    start = time.time()
    while col.media_sync_status().active:
        if time.time() - start > timeout:
            raise AnkiWebError("AnkiWeb image sync took over an hour; it goes on next time.")
        time.sleep(0.5)
