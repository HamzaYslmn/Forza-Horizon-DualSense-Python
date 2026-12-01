"""Find Forza Horizon's process: shown in the System tab, and the app can exit when it closes. psutil works the same on
Windows, Linux and macOS; Proton (Steam Deck, Linux) and Wine-based layers keep the Windows process name."""
import logging
import os
import time

import psutil

log = logging.getLogger("fhds")


class GameWatcher:
    def __init__(self, name_contains=("forza",)):
        self.needles = tuple(n.lower() for n in name_contains)
        self._last_check = 0.0
        self.game = None  # (name, pid, started: epoch seconds) while it runs
        self.closed_at = None  # epoch seconds the last seen game closed

    def _find(self):
        for p in psutil.process_iter(["name", "exe", "create_time"]):  # .info is prefetched: reading it doesn't raise
            name = p.info.get("name") or ""
            exe = os.path.basename(p.info.get("exe") or "")
            if any(needle in f"{name} {exe}".lower() for needle in self.needles):
                return name or exe, p.pid, p.info.get("create_time") or time.time()
        return None

    def poll(self, interval_s):
        """Look again once interval_s has passed. True when the game seen before has just closed."""
        now = time.monotonic()
        if now - self._last_check < interval_s:
            return False
        self._last_check = now
        try:
            found = self._find()
        except Exception as e:  # psutil/OS trouble must never stop the telemetry loop
            log.warning("Game watcher failed: %s", e)
            return False
        if found and not self.game:
            self.game, self.closed_at = found, None
            log.info("Detected game process '%s' (PID %d).", *found[:2])
        elif self.game and not found:
            log.info("Game process '%s' closed.", self.game[0])
            self.game, self.closed_at = None, time.time()
            return True
        return False
