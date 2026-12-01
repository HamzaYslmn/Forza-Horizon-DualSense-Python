"""Is HidHide installed? (Windows.) It can cloak the controller mid-session, so DualSense then keeps its
handle after the first connect instead of reconnecting. HidHide itself is never called."""
import functools
import os
import shutil
import sys
from pathlib import Path


@functools.cache
def is_detected() -> bool:
    if sys.platform != "win32":
        return False
    env = os.environ.get("HIDHIDE_CLI")
    if env and Path(env).is_file():
        return True
    if shutil.which("HidHideCLI.exe"):
        return True
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return (Path(pf) / "Nefarius Software Solutions" / "HidHide" / "x64"
            / "HidHideCLI.exe").is_file()

