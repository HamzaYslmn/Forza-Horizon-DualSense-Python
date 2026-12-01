"""DSX (DualSenseX) client over DSX's Mod System UDP transport ("Legacy protocol 2 UDP", DSX docs 2026-11).

Same set/open/close/connected surface as DualSense, so the loop can swap backends; while it's active DSX
owns the controller and HID is never touched. Following the DSX docs:
  - DSX drops a mod's changes ~60 s after its last packet, so the last frames are re-sent every few seconds;
  - DSX answers every packet: `connected` means "DSX answered lately", and its Diagnostics are logged
    (e.g. the user turned off "Let mods control adaptive triggers");
  - DSX writes its port to %LOCALAPPDATA%\\DSX\\DSX_UDP_PortNumber.txt; that wins over the setting.
https://github.com/Paliverse/DSX/tree/main/Mod%20System%20(DSX%20v3)
"""
import json
import logging
import os
import socket
import threading
import time
from pathlib import Path

from modules.dualsense.adaptive_trigger import off, rigid

from . import trigger_to_dsx

log = logging.getLogger("fhds.dsx")

MOD_ID = "FH-DualSense"  # shown in DSX's Mod System live feed
KEEPALIVE_S = 3.0  # DSX keeps mod changes ~60 s after the last packet; resend well inside that
ANSWER_TIMEOUT_S = 10.0  # no answer this long (3 keep-alives) = DSX isn't listening
PORT_FILE = Path(os.environ.get("LOCALAPPDATA", "")) / "DSX" / "DSX_UDP_PortNumber.txt"
HINTS = {  # DSX diagnostic code -> what the user can do about it
    "DisabledByUser": "turn on 'Let mods control adaptive triggers' in DSX: Settings > Networking > Mod system",
    "NotActivated": "DSX isn't licensed for controller output right now",
    "NoController": "DSX has no controller connected",
    "Unsupported": "the controller in DSX has no adaptive triggers",
}


def published_port():
    """The port DSX wrote to its port file, or None."""
    try:
        return int(PORT_FILE.read_text().strip())
    except (OSError, ValueError):
        return None


class DSXClient:
    is_dsx = True

    def __init__(self, host="127.0.0.1", port=6969, startup_pulse_force=180, enable_startup_pulse=True):
        dsx_port = published_port()
        self._port_source = "from DSX's port file" if dsx_port else "from settings"
        self._addr = (host, dsx_port or port)
        self._sock = None
        self._lock = threading.Lock()
        self._pulse_force = startup_pulse_force
        self._enable_pulse = enable_startup_pulse
        self._last_packet = None
        self._last_send = self._last_answer = 0.0
        self._reported = set()  # diagnostic codes already logged
        self.battery = None  # (percent, charging) as DSX reports it; DSX doesn't say if it's charging
        self._running = False
        self._sent = 0

    @property
    def connected(self):
        return time.monotonic() - self._last_answer < ANSWER_TIMEOUT_S

    def open(self):
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.settimeout(0.5)
        except OSError as e:
            log.warning("DSX client open failed: %s", e)
            return
        log.info("DSX client -> %s:%d (port %s)", *self._addr, self._port_source)
        self._running = True
        threading.Thread(target=self._listen, daemon=True).start()
        if self._enable_pulse:  # triggers only: the lightbar belongs to DSX
            pulse = rigid(self._pulse_force)
            self.set(pulse, pulse)
            time.sleep(0.2)
            self.set(off(), off())

    def close(self):
        self._running = False
        if self._sock is not None:
            self._send(trigger_to_dsx.reset_packet())
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        log.info("DSX client closed (%d packets sent)", self._sent)

    def set(self, left, right):
        self._last_packet = trigger_to_dsx.frames_to_packet(left, right)
        self._send(self._last_packet)

    # DSX owns the controller (reconnects, which one): the rest of the DualSense surface is a no-op here,
    # so the settings screens can call it either way.
    def set_lights(self, lights): pass  # the lights belong to DSX too
    def set_reconnect_enabled(self, enabled): pass
    def set_reconnect_interval(self, interval_s): pass
    def set_selection(self, lock_serial): pass
    def force_reconnect(self): pass

    def _send(self, packet):
        sock = self._sock
        if sock is None:
            return
        data = json.dumps({"ModId": MOD_ID, **packet}, separators=(",", ":")).encode("utf-8")
        with self._lock:
            try:
                sock.sendto(data, self._addr)
                self._sent += 1
                self._last_send = time.monotonic()
            except OSError as e:
                log.debug("DSX send failed: %s", e)

    def _listen(self):
        """Read DSX's answers, report its diagnostics once each, and keep our changes alive."""
        opened, state = time.monotonic(), "new"  # new -> answering / silent, each logged once per change
        while self._running:
            try:
                self._on_answer(self._sock.recv(65535))
            except (TimeoutError, BlockingIOError):
                pass
            except (OSError, AttributeError):  # closed, or Windows reports "port unreachable" as an error
                time.sleep(0.5)
            if self.connected and state != "answering":
                state = "answering"
                log.info("DSX is answering")
            elif not self.connected and state != "silent" and time.monotonic() - opened >= ANSWER_TIMEOUT_S:
                state = "silent"
                log.warning("No answer from DSX at %s:%d - is DSX running, with incoming UDP on under "
                            "Settings > Networking > Mod system?", *self._addr)
            if self._last_packet and time.monotonic() - self._last_send >= KEEPALIVE_S:
                self._send(self._last_packet)

    def _on_answer(self, data):
        self._last_answer = time.monotonic()
        try:
            answer = json.loads(data)
        except ValueError:
            return
        if isinstance(answer.get("BatteryLevel"), int) and answer.get("isControllerConnected"):
            self.battery = (answer["BatteryLevel"], False)
        for d in answer.get("Diagnostics") or []:
            code = d.get("Code", "")
            if code not in self._reported:
                self._reported.add(code)
                log.warning("DSX did not apply a trigger change (%s): %s", code, HINTS.get(code, d.get("Message", "")))
