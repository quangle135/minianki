"""minianki-bridge: the commands run on the server.

    minianki-bridge login                  sign in to AnkiWeb (asks; keeps only AnkiWeb's sync key)
    minianki-bridge pull                   download your collection from AnkiWeb now (checks the sign-in)
    minianki-bridge decks                  the decks set for the reader, and all your decks
    minianki-bridge decks add NAME...      put decks (with their subdecks) on the reader
    minianki-bridge decks remove NAME...   take decks off the reader
    minianki-bridge token                  make a new reader token (the old one stops working)
    minianki-bridge serve [--port 8080]    run the service
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys

from . import ankiweb, engine, server, settings


def _col(d: str):
    settings.folders(d)
    return engine.open_collection(d)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="minianki-bridge", description="miniAnki AnkiWeb bridge")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("login")
    lg.add_argument("--endpoint", default=os.environ.get("MINIANKI_BRIDGE_ENDPOINT", ""),
                    help="a self-hosted Anki sync server instead of AnkiWeb (testing)")
    sub.add_parser("pull")
    dk = sub.add_parser("decks")
    dk.add_argument("action", nargs="?", choices=["add", "remove"])
    dk.add_argument("names", nargs="*")
    sub.add_parser("token")
    sv = sub.add_parser("serve")
    sv.add_argument("--host", default=os.environ.get("MINIANKI_BRIDGE_HOST", "127.0.0.1"))
    sv.add_argument("--port", type=int, default=int(os.environ.get("MINIANKI_BRIDGE_PORT", "8080")))
    a = ap.parse_args(argv)
    d = settings.data_dir()
    s = settings.load(d)

    if a.cmd == "login":
        user = input("AnkiWeb email: ").strip()
        password = getpass.getpass("AnkiWeb password (not stored): ")
        col = _col(d)
        try:
            ankiweb.login(col, d, user, password, a.endpoint or None)
        except Exception as e:  # noqa: BLE001
            print(f"Sign-in failed: {e}", file=sys.stderr)
            return 1
        finally:
            col.close()
        print("Signed in. Next: `minianki-bridge pull`, then `minianki-bridge decks add NAME`.")
        return 0

    if a.cmd == "pull":
        col = _col(d)
        try:
            print(ankiweb.sync(col, d, progress=print))
            print(f"{col.card_count()} cards, {len(col.decks.all_names_and_ids())} decks.")
        except ankiweb.AnkiWebError as e:
            print(e, file=sys.stderr)
            return 1
        finally:
            col.close()
        return 0

    if a.cmd == "decks":
        col = _col(d)
        try:
            names = sorted(n.name for n in col.decks.all_names_and_ids())
            if a.action:
                for n in a.names:
                    if a.action == "add" and n not in names:
                        print(f"No deck named '{n}'. Run `minianki-bridge pull` first if it is new.",
                              file=sys.stderr)
                        return 1
                if a.action == "add":
                    s.decks += [n for n in a.names if n not in s.decks]
                else:
                    s.decks = [n for n in s.decks if n not in a.names]
                settings.save(s, d)
            print("On the reader:", ", ".join(s.decks) or "(none set)")
            if not a.action:
                print("\nYour decks:")
                for n in names:
                    print("  " + n)
        finally:
            col.close()
        return 0

    if a.cmd == "token":
        token = settings.new_token(s)
        settings.save(s, d)
        print("Reader token (enter it on the reader once; it is not shown again):\n\n  " + token + "\n")
        return 0

    if a.cmd == "serve":
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        if not s.token_sha256:
            print("No reader token yet: run `minianki-bridge token` first.", file=sys.stderr)
            return 1
        server.serve(d, a.host, a.port)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
