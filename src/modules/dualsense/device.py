"""DualSense over HID: find controllers, write adaptive-trigger reports. Rumble bits stay Steam's."""
import logging
import struct
import sys
import threading
import time
import zlib

# The Linux hidapi wheel uses libusb, which can't claim the gamepad interface the hid-playstation
# driver owns, so Linux talks to /dev/hidraw directly.
if sys.platform.startswith("linux"):
    from . import _hidraw as hid
else:
    import hid

from . import hidhide
from .adaptive_trigger import M_RIGID, off

log = logging.getLogger("fhds.dualsense")

VENDOR_ID = 0x054C
PRODUCT_IDS = (0x0CE6, 0x0DF2)  # DualSense, DualSense Edge
TRIG_FLAGS = 0x04 | 0x08  # valid_flag0: right + left trigger

# Output report layout per transport: report id, valid_flag0/1/2, triggers, mic LED, LED dimming, player LEDs, lightbar.
USB = {"rid": 0x02, "flags": 1, "flags1": 2, "flags2": 39, "r": 11, "l": 22, "mic": 9, "dim": 43, "leds": 44,
       "rgb": 45, "size": 64, "bt": False}
BT = {k: v + 1 if isinstance(v, int) else v for k, v in USB.items()}  # the same block, one byte later
BT.update(rid=0x31, size=78, bt=True)
LIGHT_FLAGS, MIC_FLAG, DIM_FLAG = 0x04 | 0x10, 0x01, 0x01  # valid_flag1: lightbar + player LEDs, mic; flag2: dimming
_BT_CRC_SEED = zlib.crc32(b"\xA2")  # BT reports are CRC'd over 0xA2 + the first 74 bytes

# Windows hidapi gives USB DualSenses no serial; we read the BT MAC once per path (feature report 0x09).
# The lock keeps the UI thread and the I/O thread from opening the same device at once.
_mac_cache: dict[bytes, str] = {}
_mac_cache_lock = threading.Lock()


def report(lay, left, right, lights=(None, None)):
    """One output report that sets both triggers. Frames are (mode, params) from adaptive_trigger.
    lights = ((r, g, b, player_leds, dimming) or None, mic on or None); None leaves that light as it is."""
    buf = bytearray(lay["size"])
    buf[0] = lay["rid"]
    if lay["bt"]:
        buf[1] = 0x02
    buf[lay["flags"]] = TRIG_FLAGS
    for pos, (mode, params) in ((lay["r"], right), (lay["l"], left)):
        buf[pos] = mode
        buf[pos + 1:pos + 1 + len(params)] = params[:10]
    shift, mic = lights
    if shift:
        buf[lay["flags1"]] |= LIGHT_FLAGS
        buf[lay["flags2"]] |= DIM_FLAG
        buf[lay["rgb"]:lay["rgb"] + 3] = bytes(shift[:3])
        buf[lay["leds"]], buf[lay["dim"]] = shift[3], shift[4]
    if mic is not None:
        buf[lay["flags1"]] |= MIC_FLAG
        buf[lay["mic"]] = int(mic)
    if lay["bt"]:
        struct.pack_into("<I", buf, 74, zlib.crc32(memoryview(buf)[:74], _BT_CRC_SEED))
    return buf


HAPTICS_FRAMES = 32  # stereo frames per haptics report: 32 / 3000 s
_HAPTICS_CONFIG = bytes([0x91, 0x07, 0xFE, 0, 0, 0, 0, 0xFF])  # sub-packet 0x11 (sized, 7 bytes); counter follows


def haptics_report(seq, samples):
    """Bluetooth report 0x32: 32 interleaved stereo frames (bytes, s8 as 0-255) for the two actuators at 3 kHz."""
    buf = bytearray(142)
    buf[0] = 0x32
    buf[1] = (seq & 0x0F) << 4
    buf[2:10] = _HAPTICS_CONFIG
    buf[10] = seq & 0xFF  # counter, +1 per report
    buf[11:13] = b"\x92\x40"  # sub-packet 0x12, 64 bytes of samples
    buf[13:13 + 2 * HAPTICS_FRAMES] = samples
    struct.pack_into("<I", buf, 138, zlib.crc32(memoryview(buf)[:138], _BT_CRC_SEED))
    return buf


def battery(data):
    """(percent, charging) from a full input report (USB 0x01, Bluetooth 0x31), else None.
    The status byte: low nibble = level 0-10, high nibble = 0 discharging, 1 charging, 2 full."""
    pos = {0x01: 53, 0x31: 54}.get(data[0])  # Bluetooth adds one byte before the same layout
    if pos is None or len(data) <= pos:  # e.g. the short Bluetooth report before full mode
        return None
    level, state = data[pos] & 0x0F, data[pos] >> 4
    if state == 2:
        return 100, True
    return (min(level * 10 + 5, 100), state == 1) if state in (0, 1) else None  # 0xA/0xB: battery error


def find_controllers():
    """Gamepad interfaces of connected DualSenses (usage page 1 / usage 5), each with a serial when known.
    A controller on both USB and BT is listed once: wired wins."""
    devices = [d for d in hid.enumerate(VENDOR_ID, 0)
               if d.get("product_id") in PRODUCT_IDS and d.get("usage_page", 1) == 1 and d.get("usage", 5) == 5]
    for d in devices:
        if d.get("serial_number"):
            continue
        path = d["path"]
        with _mac_cache_lock:
            mac = _mac_cache.get(path)
            if mac is None:
                dev = hid.device()
                try:
                    dev.open_path(path)
                    data = dev.get_feature_report(0x09, 64)
                except OSError as e:
                    log.warning("feature 0x09 read failed on %r: %s", path, e)
                    dev.close()
                    continue
                dev.close()
                if len(data) < 7:  # hidapi can return [] on a BT timeout: don't cache a bad serial
                    continue
                mac = "".join(f"{b:02x}" for b in data[6:0:-1])  # bytes 1-6: MAC, little-endian
                _mac_cache[path] = mac
        d["serial_number"] = mac
    wired = {d["serial_number"] for d in devices if d.get("serial_number") and not is_bluetooth(d)}
    return [d for d in devices if not (is_bluetooth(d) and d.get("serial_number") in wired)]


def is_bluetooth(info):
    bus_type = info.get("bus_type")  # Windows: USB 1, BT 2. Linux hidraw: USB 3, BT 5
    if bus_type in (2, 5):
        return True
    if bus_type in (1, 3):
        return False
    path = info.get("path", b"")
    path = (path.encode() if isinstance(path, str) else path).upper()
    return b"BTHENUM" in path or b"BLUETOOTH" in path


def identify_pulse(info, force=180):
    """Buzz both triggers of one controller (a find_controllers() entry) for 0.2 s."""
    lay = BT if is_bluetooth(info) else USB
    dev = hid.device()
    try:
        dev.open_path(info["path"])
    except OSError as e:
        log.warning("identify_pulse: open_path failed on %r: %s", info.get("path"), e)
        return
    try:
        pulse = (M_RIGID, (0, force))
        dev.write(report(lay, pulse, pulse))
        time.sleep(0.2)
        dev.write(report(lay, off(), off()))
    except OSError as e:
        log.warning("identify_pulse: write failed on %r: %s", info.get("path"), e)
    finally:
        dev.close()


class DualSense:
    """Trigger writer that survives a missing or dropped controller: an I/O thread connects, writes the
    latest frame, and watches the input stream to notice drops."""

    INPUT_IDLE_TIMEOUT_S = 3.0  # DualSense streams input at hundreds of Hz; silence this long = gone
    is_dsx = False

    def __init__(self, startup_pulse_force=180, enable_startup_pulse=True, reconnect_interval_s=5.0,
                 enable_reconnect=False, controller_lock_serial=""):
        self.dev = None
        self.dev_serial = None
        self.lay = USB
        self._lock = threading.Lock()  # the queued frames
        self._write_lock = threading.Lock()  # one writer at a time: trigger reports and the haptics stream
        self._left = self._right = off()
        self._lights = (None, None)
        self._dirty = False
        self._running = False
        self._thread = None
        self._wake = threading.Event()  # set() and close() wake the I/O thread instead of polling
        self._pulse_force = startup_pulse_force
        self._enable_startup_pulse = enable_startup_pulse
        self._reconnect_interval = reconnect_interval_s
        self._enable_reconnect = enable_reconnect
        self._lock_serial = controller_lock_serial  # "" = first found; falls back to that if missing
        self._ever_connected = False
        self._open_hinted = self._waiting_hinted = False
        self._last_attempt = -1e9
        self._last_input_at = 0.0
        self._last_enum_count = -1
        self.battery = None  # (percent, charging) from the controller's input reports

    @property
    def connected(self):
        return self.dev is not None

    @property
    def persistent(self):
        """Latched: keep the handle after the first connect and ignore drops. On with HidHide (which can
        cloak the device mid-session) or when auto-reconnect is off."""
        return self._ever_connected and (hidhide.is_detected() or not self._enable_reconnect)

    def open(self):
        """Start the I/O thread. Never raises if the controller is absent."""
        log.info("HidHide: %s", "detected" if hidhide.is_detected() else "not detected")
        if hidhide.is_detected() or not self._enable_reconnect:
            log.info("Latched mode: handle held silently after connect (HidHide detected or auto-reconnect off).")
        else:
            log.info("Reconnect mode: auto-reconnect every %.0fs after drops", self._reconnect_interval)
        self._running = True
        self._thread = threading.Thread(target=self._io, daemon=True)
        self._thread.start()

    def close(self):
        self._running = False
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._disconnect()

    def set(self, left, right):
        with self._lock:
            self._left, self._right, self._dirty = left, right, True
        self._wake.set()

    def set_lights(self, lights):
        """See report(). Sent once, with the next report: the LEDs keep it, and later trigger reports leave them
        alone (so whoever else sets them, e.g. Steam, isn't overridden)."""
        with self._lock:
            self._lights, self._dirty = lights, True
        self._wake.set()

    def set_reconnect_enabled(self, enabled):
        if bool(enabled) == self._enable_reconnect:
            return
        self._enable_reconnect = bool(enabled)
        self._wake.set()
        if enabled:
            log.info("Auto-reconnect enabled - drops will retry every %.0fs.", self._reconnect_interval)
        else:
            log.info("Auto-reconnect disabled%s.",
                     " (HidHide detected - device will latch after connect)" if hidhide.is_detected() else "")

    def set_reconnect_interval(self, interval_s):
        if float(interval_s) == self._reconnect_interval:
            return
        self._reconnect_interval = float(interval_s)
        self._wake.set()
        log.info("Reconnect interval = %.1fs", self._reconnect_interval)

    def set_selection(self, lock_serial):
        """Controller to use on the next connect; force_reconnect() switches now."""
        self._lock_serial = lock_serial

    def force_reconnect(self):
        """Drop the handle and reconnect now, even with auto-reconnect off (clears latched for one cycle)."""
        self._ever_connected = False
        self._last_attempt = -1e9
        self._disconnect("user-initiated switch")
        self._wake.set()

    def send_haptics(self, seq, samples):
        """One haptics report (see haptics_report). Bluetooth only; False if it can't be sent now.
        A failed write is ignored: the I/O thread's watchdog decides about drops, not the stream."""
        with self._write_lock:
            if self.dev is None or not self.lay["bt"]:
                return False
            try:
                return self.dev.write(haptics_report(seq, samples)) > 0
            except Exception:
                return False

    def _write(self, buf):
        with self._write_lock:
            return self.dev.write(buf)

    def _safe_write(self, buf):
        """For pulses and the off-frame on disconnect, when the device may already be gone."""
        try:
            self._write(buf)
        except Exception:
            pass

    def _try_connect(self):
        devices = find_controllers()
        if len(devices) != self._last_enum_count:  # log only changes: shows when the OS hides the device
            self._last_enum_count = len(devices)
            if devices:
                log.info("HID enumerate: %d DualSense interface(s): %s", len(devices), ", ".join(
                    f"[pid=0x{d.get('product_id', 0):04x} up={d.get('usage_page')} u={d.get('usage')} "
                    f"bus={d.get('bus_type')}]" for d in devices))
            else:
                log.info("HID enumerate: 0 DualSense interfaces visible "
                         "(controller off, cable loose, or hidden by HidHide/Steam Input).")
        if not devices:
            if not self._waiting_hinted:
                log.info("Waiting for DualSense - retrying every %.0fs", self._reconnect_interval)
                self._waiting_hinted = True
            return False
        info = next((d for d in devices if self._lock_serial and d.get("serial_number") == self._lock_serial),
                    devices[0])
        try:
            dev = hid.device()
            dev.open_path(info["path"])
            dev.set_nonblocking(True)
        except OSError as e:
            if not self._open_hinted:
                self._open_hinted = True
                if sys.platform.startswith("linux"):  # almost always the udev rule is missing
                    log.error("DualSense open failed (%s). Install the udev rule:\n"
                              "  sudo cp packaging/linux/70-dualsense.rules /etc/udev/rules.d/\n"
                              "  sudo udevadm control --reload-rules && sudo udevadm trigger\n"
                              "Then unplug/replug (USB) or re-pair (Bluetooth).", e)
                else:
                    log.warning("DualSense open failed (%s) - another app (Steam Input, SISR, reWASD) "
                                "may hold it exclusively.", e)
            return False
        with self._write_lock:  # send_haptics reads dev and lay together
            self.lay = BT if is_bluetooth(info) else USB
            self.dev = dev
            self.dev_serial = info.get("serial_number") or ""
        self._open_hinted = self._waiting_hinted = False
        self._ever_connected = True
        self._last_input_at = time.monotonic()
        log.info("DualSense connected (%s)%s", "BT" if self.lay["bt"] else "USB",
                 " - latched" if self.persistent else "")
        if self._enable_startup_pulse:
            pulse = (M_RIGID, (0, self._pulse_force))
            self._safe_write(report(self.lay, pulse, pulse))
            time.sleep(0.2)
            self._safe_write(report(self.lay, off(), off()))
        return True

    def _disconnect(self, reason=""):
        if self.persistent and self._running:  # latched: keep the handle through transient errors
            return
        was_connected = self.dev is not None
        if was_connected:  # with lights still queued, e.g. the loop handing them back on exit
            self._safe_write(report(self.lay, off(), off(), self._lights))
            self._lights = (None, None)
        with self._write_lock:  # the haptics stream must not write to a closing handle
            try:
                if self.dev is not None:
                    self.dev.close()
            except Exception:
                pass
            self.dev = self.dev_serial = None
        self.battery = None  # the next controller reports its own
        if was_connected and self._running:  # not on shutdown
            suffix = f" ({reason})" if reason else ""
            if self._enable_reconnect:
                log.warning("DualSense disconnected%s - retrying every %.0fs", suffix, self._reconnect_interval)
            else:
                log.warning("DualSense disconnected%s - auto-reconnect is disabled "
                            "(enable it in the System tab to recover automatically).", suffix)

    def _io(self):
        while self._running:
            now = time.monotonic()
            if not self.connected:
                # The first connect always retries; reconnects after a drop only with auto-reconnect on.
                if (self._enable_reconnect or not self._ever_connected) and \
                        now - self._last_attempt >= self._reconnect_interval:
                    self._last_attempt = now
                    self._try_connect()
                self._wake.wait(0.5)
                self._wake.clear()
                continue

            persistent = self.persistent
            # Drain one input report for the drop watchdog. timeout_ms=0: set_nonblocking() is unreliable
            # on Windows Bluetooth, where read() would block ~30 s after a drop.
            try:
                data = self.dev.read(self.lay["size"], timeout_ms=0)
            except OSError as e:
                if not persistent:
                    self._disconnect(f"read failed: {e}")
                    continue
                data = None
            if data:
                self._last_input_at = now
                self.battery = battery(data) or self.battery
            elif not persistent and now - self._last_input_at >= self.INPUT_IDLE_TIMEOUT_S:
                self._disconnect(f"no input for {self.INPUT_IDLE_TIMEOUT_S:.0f}s")
                continue

            with self._lock:
                dirty, left, right, lights = self._dirty, self._left, self._right, self._lights
                self._dirty, self._lights = False, (None, None)
            if dirty:
                try:
                    n = self._write(report(self.lay, left, right, lights))
                except Exception as e:
                    if not persistent:
                        self._disconnect(f"write failed: {e}")
                        continue
                    n = None
                if not persistent and n is not None and n <= 0:
                    self._disconnect(f"write returned {n}")
                    continue
            self._wake.wait(0.5)
            self._wake.clear()
