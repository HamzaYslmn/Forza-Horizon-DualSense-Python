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
    return dualsense.DualSense(s, startup_pulse)


class Session:
    def __init__(self, settings, on_exit=lambda: None):
        self.settings = settings
        self.on_exit = on_exit
        self.ds = None
        self.error = ""  # shown by status() until the next start/restart
        self._listener = None
        self._thread = None
        self._stop = threading.Event()
        self.watcher = forzahorizon.GameWatcher()  # outlives backend restarts: game_status() reads it

    def start(self):
        s = self.settings
        try:
            self.ds = make_backend(s, s.enable_startup_pulse)
            self.ds.open()
            self._listener = forzahorizon.UDPListener(s.udp_host, s.udp_port, s.udp_timeout,
                                                      s.udp_forward_to, s.udp_forward).open()
        except OSError:
            log.exception("UDP bind failed on %s port %d", s.udp_host, s.udp_port)
            self.error = t("Can't listen on {host} port {port}: the port is in use or the address isn't this PC's. "
                           "Change it in the System tab.").format(host=s.udp_host, port=s.udp_port)
            return
        except Exception as exc:
            log.exception("Backend startup failed")
            self.error = t("Backend failed: {error}").format(error=exc)
            return
        shown = "this PC's network IP" if s.udp_host.strip("[] ") in ("0.0.0.0", "::") else s.udp_host
        log.info("In game: HUD & Gameplay -> Data Out: ON, IP %s, Port %d", shown, s.udp_port)
        self._start_loop()

    def _stop_backend(self):
        """Stop the loop (and with it haptics), then the controller; the UDP port stays."""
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
        threading.Thread(target=swap, daemon=True).start()

    def _start_loop(self):
        def run():
            try:
                loop.run(self.ds, self._listener, self.settings, self._stop, self.watcher)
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
        elif attr == "check_for_updates":
            preferences.apply_update_check(value)  # zuv reads it on the next start
        return True  # the controller reads its own settings (reconnect, lock) live

    def lock_controller(self, serial, devices):
        """Use this controller ("" = first found): buzz it so you can see which one it is, then switch."""
        info = next((d for d in devices if serial and d.get("serial_number") == serial), None)
        if info:
            threading.Thread(target=dualsense.identify_pulse, args=(info,),
                             kwargs={"force": self.settings.startup_pulse_force}, daemon=True).start()
        self.set("controller_lock_serial", serial)
        if self.ds and serial and serial != self.attached_serial():
            self.ds.force_reconnect()

    def attached_serial(self):
        return getattr(self.ds, "dev_serial", "") if self.ds and self.ds.connected else ""

    def game_status(self):
        """The Game detection line, e.g. "Running: forzahorizon6.exe (PID 26392), since 21:42"."""
        w, clock = self.watcher, lambda epoch: time.strftime("%H:%M", time.localtime(epoch))
        if w.game:
            name, pid, started = w.game
            return t("Running: {name} (PID {pid}), since {time}").format(name=name, pid=pid, time=clock(started))
        return t("Closed at {time}").format(time=clock(w.closed_at)) if w.closed_at else t("Not running")

    def status(self):
        """(color, text) for the status line; color is "blue", "green" or "red"."""
        ds = self.ds
        if self.error:
            return "red", self.error
        level = getattr(ds, "battery", None)  # (percent, charging); None until reported
        battery = f" · {'⚡' if level[1] else '🪫' if level[0] <= 20 else '🔋'} {level[0]}%" if level else ""
        if self.settings.use_dsx:
            return ("blue", t("DSX: active") + battery) if ds and ds.connected else ("red", t("DSX: off"))
        if ds and getattr(ds, "persistent", False):
            return "green", f"{t('connected')} - {t('latched')}" + battery
        if ds and ds.connected:
            return "green", t("connected") + battery
        return "red", t("waiting")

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
