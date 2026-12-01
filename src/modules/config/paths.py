"""Single source of truth for filesystem paths.

All modules read paths from here, never recompute them. The same constants
work across three execution modes:

    dev          : `python main.py` from src/         ROOT = src/
    zuv bundle   : extracted at runtime               ROOT = extracted folder
    PyInstaller  : one-file frozen EXE                ROOT = MEIPASS (auto-wiped)

Writable user data lives in VOLUME: the zuv bundle's volume (kept between updates),
next to the EXE when frozen, src/data/ in dev.
"""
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
LANG = ROOT / "lang"
ICON_ICO = ROOT / VOLUME_NAME / "icon.ico"
ICON_PNG = ROOT / VOLUME_NAME / "icon.png"

# zuv bundle settings file (.zuv/fhds.json), passed by zuv >= 0.6.1. None when not running from the bundle.
ZUV_SETTINGS = Path(os.environ["ZUV_SETTINGS"]) if os.environ.get("ZUV_SETTINGS") else None
