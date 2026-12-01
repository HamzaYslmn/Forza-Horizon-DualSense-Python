"""UI translations. Each `<code>.py` here has NAME (shown in the Language tab) and STRINGS, a dict from the
English text to the translation. English is the source, so a missing entry shows in English. A new file is
picked up automatically. The language is chosen at startup; changing it takes effect after a restart.
"""
import importlib
import logging
from pathlib import Path

log = logging.getLogger("fhds")

DEFAULT_LANG = "en"
_catalogs: dict[str, dict] = {}
_names: dict[str, str] = {}
_active = DEFAULT_LANG


def _load():
    if _catalogs:
        return
    for f in sorted(Path(__file__).resolve().parent.glob("[!_]*.py")):  # works from source, zuv and PyInstaller
        try:
            m = importlib.import_module(f"{__name__}.{f.stem}")
        except Exception as e:  # a broken catalog must not crash the app
            log.warning("Skipping language '%s': %s", f.stem, e)
            continue
        _catalogs[f.stem] = dict(getattr(m, "STRINGS", {}))
        _names[f.stem] = str(getattr(m, "NAME", f.stem))
    _catalogs.setdefault(DEFAULT_LANG, {})
    _names.setdefault(DEFAULT_LANG, "English")


def available():
    """(code, name) pairs: English first, then by name."""
    _load()
    return sorted(_names.items(), key=lambda kv: (kv[0] != DEFAULT_LANG, kv[1].lower()))


def set_language(code):
    global _active
    _load()
    _active = code if code in _catalogs else DEFAULT_LANG


def t(text):
    """`text` in the active language. Format {placeholders} after translating."""
    _load()
    return _catalogs[_active].get(text, text)
