"""`python -m lang [code ...]` from src: sync the catalogs with the code. New strings are appended as blanks for
translators, strings gone from the code are dropped, a new code creates its file. Exits 1 on a translation whose
{placeholders} differ from the English (it would crash .format). CI: run it, then `git diff --exit-code src/lang`.

Source strings are the literal t("...") calls plus the labels and hints in modules/config/schema.py, in code
order. Text that reaches t() through a variable (the page names) is kept while any catalog has it.
"""
import ast
import json
import string
import sys
from dataclasses import fields

from lang import DIR
from modules.config.settings import Settings

MODULES = DIR.parent / "modules"


def _is_str(n):
    return isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value


def scan():
    """(needed, literals): strings to translate in code order, and every string literal in the code."""
    needed, literals = {}, set()
    attrs = {f.name for f in fields(Settings)}
    for f in sorted(MODULES.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        found = [n.args[0] for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "t" and n.args and _is_str(n.args[0])]
        if f.name == "schema.py":
            body = tree.body[1:] if ast.get_docstring(tree) else tree.body
            found += [n for n in ast.walk(ast.Module(body, [])) if _is_str(n) and n.value not in attrs]
        needed |= dict.fromkeys(n.value for n in sorted(found, key=lambda n: (n.lineno, n.col_offset)))
        literals |= {n.value for n in ast.walk(tree) if _is_str(n)}
    return list(needed), literals


def placeholders(text):
    try:
        return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}
    except ValueError:  # a stray { or }
        return None


def sync(codes=()):
    needed, literals = scan()
    files = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in sorted(DIR.glob("*.json"))}
    known = dict.fromkeys(needed + [k for d in files.values() for k in d["strings"] if k in literals])
    bad = False
    for code in codes or files:
        data = files.get(code) or {"name": code, "strings": {}}
        old = data["strings"]
        new = data["strings"] = {k: v for k, v in old.items() if k in literals} | {k: "" for k in known if k not in old}
        broken = [k for k, v in new.items() if v and placeholders(k) != placeholders(v)]
        print(f"{code}: {len(new)} strings, {sum(not v for v in new.values())} untranslated, "
              f"+{len(new.keys() - old.keys())} -{len(old.keys() - new.keys())}, {len(broken)} bad placeholders")
        for k in broken:
            print(f"  {k!r} -> {new[k]!r}")
        bad |= bool(broken)
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        (DIR / f"{code}.json").write_text(text, encoding="utf-8", newline="\n")
    return bad


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # a Windows console can't show every script
    sys.exit(sync(sys.argv[1:]))
