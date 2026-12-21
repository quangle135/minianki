"""miniAnki bridge: syncs the reader with AnkiWeb without a computer (see bridge/README.md)."""

import os
import sys

# The add-on's modules (merge, export, the Wi-Fi transfer order) are the bridge's engine.
_ADDON = os.environ.get("MINIANKI_ADDON_DIR") or os.path.join(os.path.dirname(__file__), "..", "..", "addon")
if os.path.isdir(_ADDON) and os.path.abspath(_ADDON) not in map(os.path.abspath, sys.path):
    sys.path.insert(0, os.path.abspath(_ADDON))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # fonts and images are drawn with Qt, no screen
