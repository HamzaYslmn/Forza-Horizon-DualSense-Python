import argparse
import logging
import os
import sys
import threading
import traceback
from datetime import datetime

from dotenv import load_dotenv

load_dotenv("./dev.env")

from modules.config import Settings, paths, preferences  # noqa: E402

log = logging.getLogger("fhds")
CRASH_LOG = paths.VOLUME / "crash.log"  # written only on an unhandled exception


def _excepthook(exc_type, exc, tb):
    if issubclass(exc_type, KeyboardInterrupt):
        print("\nInterrupted.", file=sys.stderr)
        return
    try:
        paths.VOLUME.mkdir(parents=True, exist_ok=True)
        with open(CRASH_LOG, "w", encoding="utf-8") as f:
            f.write(f"Crash at {datetime.now():%Y-%m-%d %H:%M:%S}\n\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
    except OSError:
        pass
    log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))


def run_headless(s, debug):
    """Console logs only. Ctrl+C quits."""
    if os.name == "nt":
        os.system("")  # turn on ANSI colors in the Windows console
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="\033[92m%(asctime)s %(message)s\033[0m", force=True)
    from modules.session import Session
    game_closed = threading.Event()
    session = Session(s, on_exit=game_closed.set)
    session.start()
    if session.error:
        log.error(session.error)
        return
    log.info("Running | Ctrl+C to quit")
    try:
        while not game_closed.wait(0.5):  # a timed wait, so Ctrl+C gets through on Windows
            pass
    finally:
        session.stop()


def _confirm(prompt):
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="FH DualSense adaptive triggers (Steam keeps rumble)")
    p.add_argument("--host", default="127.0.0.1", help="UDP bind address")
    p.add_argument("--port", type=int, default=None, help="UDP port")
    p.add_argument("--debug", action="store_true", help="Verbose per-packet logs (--headless)")
    p.add_argument("--headless", action="store_true", help="No window: console logs only")
    p.add_argument("--tui", action="store_true", help="Terminal UI instead of the window")
    p.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)  # the default; older launchers pass it
    p.add_argument("--prerelease", action="store_true", help=argparse.SUPPRESS)  # passed by zuv 0.5 bundles
    args = p.parse_args()

    settings = Settings()
    try:
        preferences.load(settings)
    except preferences.PreferencesError as e:
        print(f"\n{e}", file=sys.stderr)
        if not _confirm(f"Reset {preferences.PATH.name} to defaults? "
                        f"(backup saved as {preferences.PATH.name}.bak) [y/N]: "):
            print("Aborted. Please fix or delete the file manually, then retry.", file=sys.stderr)
            sys.exit(1)
        preferences.reset_file()
        preferences.load(settings)
    settings.udp_host = args.host
    if args.port is not None:
        settings.udp_port = args.port

    preferences.apply_update_check(settings.check_for_updates)  # zuv reads it on the next start
    sys.excepthook = _excepthook
    print(f"ZUV: {'detected' if paths.ZUV_SETTINGS else 'not detected'}", file=sys.stderr, flush=True)

    try:
        if args.headless:
            run_headless(settings, args.debug)
        elif args.tui:
            from modules.tui import TriggerTUI
            TriggerTUI(settings).run()
        else:
            from modules.gui import TriggerGUI
            TriggerGUI(settings).run()
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
