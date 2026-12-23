"""The bridge's settings and files, all under one data folder (MINIANKI_BRIDGE_DATA,
default ./data):

    settings.json        decks for the reader, reader model, font, keep counts, token hash
    ankiweb-auth.json    AnkiWeb's sync key (mode 600; never the password)
    collection/          the bridge's copy of the collection (collection.anki2, media)
    reader/              what the reader holds (the add-on's Wi-Fi staging folder)
    state/               the add-on's reader state, kept logs and reader backups
    backups/             collection backups made before each merge
    plans/               the current plan for the reader
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import asdict, dataclass, field


@dataclass
class Settings:
    decks: list[str] = field(default_factory=list)  # deck names (with their subdecks) to put on the reader
    device: str = "x3"
    font_file: str = ""  # a .ttf/.otf for the cards; empty: the note type's font, else the system's
    keep_logs: int = 30
    keep_reader_backups: int = 10
    keep_collection_backups: int = 20
    token_sha256: str = ""
    public_url: str = ""  # https://<your domain>: written into the reader's minianki-bridge.txt
    max_upload_mb: int = 16


def data_dir() -> str:
    return os.path.abspath(os.environ.get("MINIANKI_BRIDGE_DATA", "data"))


def _path(d: str) -> str:
    return os.path.join(d, "settings.json")


def load(d: str | None = None) -> Settings:
    d = d or data_dir()
    try:
        with open(_path(d), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = {}
    known = Settings.__dataclass_fields__
    return Settings(**{k: v for k, v in raw.items() if k in known})


def save(s: Settings, d: str | None = None) -> None:
    d = d or data_dir()
    os.makedirs(d, exist_ok=True)
    tmp = _path(d) + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(asdict(s), f, indent=2)
    os.replace(tmp, _path(d))


def new_token(s: Settings) -> str:
    """A new reader token; only its hash is kept."""
    token = secrets.token_urlsafe(24)
    s.token_sha256 = hashlib.sha256(token.encode()).hexdigest()
    return token


def token_ok(s: Settings, token: str) -> bool:
    if not s.token_sha256 or not token:
        return False
    return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), s.token_sha256)


def folders(d: str) -> dict[str, str]:
    out = {k: os.path.join(d, k) for k in ("collection", "reader", "state", "backups", "plans")}
    for p in out.values():
        os.makedirs(p, exist_ok=True)
    return out
