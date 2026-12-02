"""UI translations: `<code>.json` = {"name": shown in the Language tab, "strings": {English text: translation}}.
English is built in; a missing or blank entry shows in English. A new file is picked up automatically.
`python -m lang` (from src) syncs the files with the code.
"""
import json
import logging
from pathlib import Path

log = logging.getLogger("fhds")

DIR = Path(__file__).resolve().parent  # source, zuv and PyInstaller (both specs ship lang/ as data)
_langs: dict[str, tuple[str, dict]] = {}  # code -> (name, strings)
_strings: dict[str, str] = {}  # the active language


def available():
    """(code, name) pairs: English first, then by name."""
    if not _langs:
        _langs["en"] = ("English", {})
        for f in DIR.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                _langs[f.stem] = (str(data["name"]), {k: v for k, v in data["strings"].items() if v})
            except Exception as e:  # a broken catalog must not crash the app
                log.warning("Skipping language '%s': %s", f.stem, e)
    return sorted(((code, name) for code, (name, _) in _langs.items()), key=lambda c: (c[0] != "en", c[1].lower()))


def set_language(code):
    global _strings
    available()
    _strings = _langs.get(code, _langs["en"])[1]


def t(text):
    """`text` in the active language. Format {placeholders} after translating."""
    return _strings.get(text, text)
