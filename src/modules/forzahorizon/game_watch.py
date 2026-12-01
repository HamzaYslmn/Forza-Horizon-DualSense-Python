"""Notice when Forza Horizon closes, so the app can exit with it. Windows and Linux/Proton (Proton runs the
Windows binary, so the process name is the same)."""
import logging
import os
import time

import psutil

log = logging.getLogger("fhds")


class GameWatcher:
    def __init__(self, name_contains=("forza",), poll_interval_s=1.0):
        self.needles = tuple(n.lower() for n in name_contains)
        self.poll_interval = poll_interval_s
        self._last_check = 0.0
        self._matched = None  # the process name we locked onto

    def _find(self):
        for p in psutil.process_iter(["name", "exe"]):  # .info is prefetched: reading it doesn't raise
            name = p.info.get("name") or ""
            exe = os.path.basename(p.info.get("exe") or "")
            if any(needle in f"{name} {exe}".lower() for needle in self.needles):
                return name or exe
        return None

    def game_closed(self):
        """True once the game has been seen and then disappeared. One real check per poll interval."""
        now = time.monotonic()
        if now - self._last_check < self.poll_interval:
            return False
        self._last_check = now
        try:
            found = self._find()
        except Exception as e:  # psutil/OS trouble must never stop the telemetry loop
            log.warning("Game watcher failed: %s", e)
            return False
        if found and not self._matched:
            self._matched = found
            log.info("Detected game process '%s' - will exit when it closes.", found)
        elif self._matched and not found:
            log.info("Game process '%s' closed.", self._matched)
            return True
        return False
