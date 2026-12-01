"""The running app minus the UI: trigger backend + telemetry loop. Shared by the GUI, the TUI and --headless.

The loop runs in a worker thread. on_exit is called from that thread when the loop ends by itself (the
game closed), so a UI must hand it to its own thread. Errors don't raise: status() shows them.
"""
import contextlib
import logging
import threading
import time

from lang import set_language, t
from modules import dsx, dualsense, forzahorizon, loop
from modules.config import preferences
from modules.dualsense.adaptive_trigger import off, vibrate

log = logging.getLogger("fhds")

SPONSOR_URL = "https://github.com/sponsors/HamzaYslmn"
CHANGELOG_URL = "https://github.com/HamzaYslmn/Forza-Horizon-DualSense-Python/releases/latest"


def make_backend(s, startup_pulse):
    """DualSense over HID, or DSXClient over UDP: same set/open/close/connected surface."""
    if s.use_dsx:
        return dsx.DSXClient(s.dsx_host, s.dsx_port, s.startup_pulse_force, startup_pulse)
    return dualsense.DualSense(s.startup_pulse_force, startup_pulse, s.reconnect_interval_s,
                               s.enable_reconnect, s.controller_lock_serial)


class Session:
    def __init__(self, settings, on_exit=lambda: None):
        self.settings = settings
        self.on_exit = on_exit
        self.ds = None
        self.error = ""  # shown by status() until the next start/restart
        self.haptics = None  # dualsense.haptics.Haptics while it runs
        self._listener = None
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        s = self.settings
        try:
            self.ds = make_backend(s, s.enable_startup_pulse)
            self.ds.open()
            self._listener = forzahorizon.UDPListener(s.udp_host, s.udp_port, s.udp_timeout,
                                                      s.udp_forward_to, s.udp_forward).open()
        except OSError:
            log.exception("UDP bind failed on %s:%d", s.udp_host, s.udp_port)
            self.error = t("UDP port {port} is in use. Close the other listener or change the port in the "
                           "System tab.").format(port=s.udp_port)
            return
        except Exception as exc:
            log.exception("Backend startup failed")
            self.error = t("Backend failed: {error}").format(error=exc)
            return
        log.info("In game: HUD & Gameplay -> Data Out: ON, IP %s, Port %d", s.udp_host, s.udp_port)
        self._start_loop()
        self._sync_haptics()

    def _sync_haptics(self):
        """Run the haptics stream when it's switched on and the app drives the controller itself (not DSX)."""
        want = self.settings.enable_haptics and self.ds is not None and not getattr(self.ds, "is_dsx", False)
        if want and self.haptics is None:
            from modules.dualsense.haptics import Haptics  # loads soundcard/numpy only when used
            self.haptics = Haptics(self.settings, self.ds)
            self.haptics.start()
        elif not want and self.haptics is not None:
            self.haptics.stop()
            self.haptics = None
        if self.settings.enable_haptics and getattr(self.ds, "is_dsx", False):
            log.info("Haptics are off in DSX mode: DSX owns the controller")

    def _feed_haptics(self, t):
        if self.haptics:
            self.haptics.update(t)

    def _stop_backend(self):
        """Stop haptics (they write to the controller), the loop, and the controller; the UDP port stays."""
        if self.haptics:
            self.haptics.stop()
            self.haptics = None
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        with contextlib.suppress(Exception):  # nothing useful to do with a close error here
            if self.ds:
                self.ds.close()

    def stop(self):
        self._stop_backend()
        if self._listener:
            self._listener.close()
        self._listener = self.ds = None

    def restart_backend(self):
        """Swap HID <-> DSX in the background, keeping the UDP port."""
        def swap():
            self._stop_backend()
            self._stop.clear()
            self.error = ""
            try:
                self.ds = make_backend(self.settings, False)  # no startup pulse on a hot swap
                self.ds.open()
            except Exception as exc:
                log.exception("Backend restart failed")
                self.error = t("Backend failed: {error}").format(error=exc)
                return
            if not self.settings.use_dsx:
                log.info("HID mode: writing direct to DualSense")
            self._start_loop()
            self._sync_haptics()
        threading.Thread(target=swap, daemon=True).start()

    def _start_loop(self):
        def run():
            try:
                loop.run(self.ds, self._listener, self.settings, self._stop, self._feed_haptics)
            except Exception:
                log.exception("Telemetry loop crashed")
            if not self._stop.is_set():  # ended by itself: the game closed
                self.on_exit()
        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def set(self, attr, value):
        """Change a setting: save it, log it, and apply it to the running backend. True if it changed."""
        s = self.settings
        if getattr(s, attr) == value:
            return False
        setattr(s, attr, value)
        preferences.save(s)
        log.info("%s = %r", attr, value)
        ds = self.ds
        if attr == "use_dsx" and ds:
            self.restart_backend()
        elif attr == "language":
            set_language(value)
        elif attr == "enable_haptics":
            self._sync_haptics()
        elif attr == "check_for_updates":
            preferences.apply_update_check(value)  # zuv reads it on the next start
        elif ds and attr == "enable_reconnect":
            ds.set_reconnect_enabled(value)  # the DSX client ignores these
        elif ds and attr == "reconnect_interval_s":
            ds.set_reconnect_interval(value)
        return True

    def lock_controller(self, serial, devices):
        """Use this controller ("" = first found): buzz it so you can see which one it is, then switch."""
        info = next((d for d in devices if serial and d.get("serial_number") == serial), None)
        if info:
            threading.Thread(target=dualsense.identify_pulse, args=(info,),
                             kwargs={"force": self.settings.startup_pulse_force}, daemon=True).start()
        self.set("controller_lock_serial", serial)
        if self.ds:
            self.ds.set_selection(serial)
            if serial and serial != self.attached_serial():
                self.ds.force_reconnect()

    def attached_serial(self):
        return getattr(self.ds, "dev_serial", "") if self.ds and self.ds.connected else ""

    def status(self):
        """(color, text) for the status line; color is "blue", "green" or "red"."""
        ds = self.ds
        if self.error:
            return "red", self.error
        if self.settings.use_dsx:
            return ("blue", t("DSX: active") + self._battery()) if ds and ds.connected else ("red", t("DSX: off"))
        if ds and getattr(ds, "persistent", False):
            return "green", f"{t('connected')} - {t('latched')}" + self._battery()
        if ds and ds.connected:
            return "green", t("connected") + self._battery()
        return "red", t("waiting")

    def _battery(self):
        """Battery suffix for the status, e.g. " · 65%" with a bolt while charging; empty until reported."""
        level = getattr(self.ds, "battery", None)
        return f" · {level[0]}%{'⚡' if level[1] else ''}" if level else ""

    def haptic(self, on):
        """Short buzz on both triggers so a switch can be felt: stronger for on."""
        ds = self.ds
        if not (ds and ds.connected):
            return

        def buzz():
            v = vibrate(40, 200 if on else 120)
            ds.set(v, v)
            time.sleep(0.1)
            ds.set(off(), off())
        threading.Thread(target=buzz, daemon=True).start()
