"""Every filesystem path, for all three ways the app runs: from source (src/), as the zuv bundle (its
extracted folder) and as the PyInstaller EXE (MEIPASS). Writable user data lives in VOLUME."""
import os
import sys
from pathlib import Path

# ROOT: package root containing main.py + bundled assets (icons, lang, pyproject).
ROOT = Path(__file__).resolve().parent.parent.parent

# VOLUME: writable user data (user_preferences.json, crash.log, ...).
# Frozen EXE -> next to the executable (MEIPASS is wiped on exit). Dev / zuv -> under ROOT.
VOLUME_NAME = "data"  # must match [tool.zuv] volume in pyproject.toml
if getattr(sys, "frozen", False):
    VOLUME = Path(sys.executable).resolve().parent / VOLUME_NAME
else:
    VOLUME = ROOT / VOLUME_NAME

# Read-only bundled assets (shipped inside the volume folder as its first-run seed).
PYPROJECT = ROOT / "pyproject.toml"
ICON_ICO = ROOT / VOLUME_NAME / "icon.ico"
ICON_PNG = ROOT / VOLUME_NAME / "icon.png"

# zuv bundle settings file (.zuv/fhds.json), passed by zuv >= 0.6.1. None when not running from the bundle.
ZUV_SETTINGS = Path(os.environ["ZUV_SETTINGS"]) if os.environ.get("ZUV_SETTINGS") else None
