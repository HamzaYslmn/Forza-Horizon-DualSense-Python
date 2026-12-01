"""The game's sound on the DualSense's haptic actuators while racing, over USB or Bluetooth.

The speaker output is captured before the volume knob (loopback; measured on Windows), so the speaker volume
doesn't matter. Bluetooth: 3 kHz, sent as report 0x32. USB: the controller is a
4-channel sound card whose channels 3-4 drive the actuators. The controller plays either this or a game's
rumble, never both, so Forza's vibration takes over while it runs.
"""
import collections
import contextlib
import logging
import sys
import threading
import time
import warnings

from .device import HAPTICS_FRAMES

log = logging.getLogger("fhds.haptics")
RATE = 3000  # Bluetooth stream
PERIOD = HAPTICS_FRAMES / RATE  # 10.667 ms
USB_RATE, USB_BLOCK = 48000, 256  # 5.3 ms blocks
PAD_NAMES = ("DualSense", "Wireless Controller")  # the controller's sound device, by name (Windows, Linux)
RACING_HOLD_S = 1.0  # keep playing this long after the last racing telemetry packet
QUIET_HOLD_S = 0.3  # stop sending this long after silence, so the controller's own rumble returns


class Haptics:
    """One per switch-on; update(t) is fed by the telemetry loop."""

    def __init__(self, settings, ds):
        self.settings = settings
        self.ds = ds
        self._audio = collections.deque(maxlen=RATE // 10)  # <=100 ms of captured frames; old ones drop
        self._racing_until = 0.0
        self._running = False
        self.sent = 0

    def start(self):
        self._running = True
        threading.Thread(target=self._audio_loop, name="fhds-haptics-audio", daemon=True).start()
        threading.Thread(target=self._send_bt, name="fhds-haptics-bt", daemon=True).start()
        log.info("Haptics on: game sound -> controller")

    def stop(self):
        self._running = False
        log.info("Haptics off (%d blocks sent)", self.sent)

    def update(self, t):
        if t["on"]:
            self._racing_until = time.monotonic() + RACING_HOLD_S

    def _link(self):
        return ("bt" if self.ds.lay["bt"] else "usb") if self.ds.connected else None

    def _racing(self):
        return time.monotonic() < self._racing_until

    def _gain(self):
        return self.settings.haptics_engine_gain / 100

    def _audio_loop(self):
        """Capture for the current link; follow link and speaker changes. soundcard sets up COM only in the thread
        that first imports it, so import first, then COM for this thread (else a second switch-on fails)."""
        try:
            import soundcard as sc
        except Exception as e:
            log.warning("Haptics: audio capture unavailable (%s)", e)
            return
        # A capture gap (busy CPU, closing the app) is just a short silence. After the import: soundcard's own
        # import puts an "always show" rule for it in front of any earlier one.
        warnings.filterwarnings("ignore", "data discontinuity", module="soundcard")
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # multithreaded, like soundcard's
        warned = False
        try:
            while self._running:
                link = self._link()
                try:
                    pad = None
                    if link == "usb":
                        pad = next((d for d in sc.all_speakers()
                                    if any(n in d.name for n in PAD_NAMES) and d.channels >= 4), None)
                        if not pad and not warned:
                            warned = True
                            log.warning("Haptics over USB need the controller's 4-channel sound device "
                                        "(on Linux: its 'Analog Surround 4.0' profile)")
                    if link == "bt" or pad:
                        self._stream(sc, link, pad)
                    time.sleep(0.5)
                except Exception as e:
                    log.warning("Haptics: audio failed (%s); retrying", e)
                    time.sleep(2)
        finally:
            if sys.platform == "win32":
                ctypes.windll.ole32.CoUninitialize()

    def _stream(self, sc, link, pad):
        """Capture the default speaker's channels 1-2 (so the pad's own 3-4 never loop back in). Bluetooth: into the
        queue _send_bt paces out. USB: to the pad's channels 3-4 (all 4 opened; 1-2 get silence)."""
        import numpy as np
        speaker = sc.default_speaker()
        # By id on Windows (a name can match a real microphone); PulseAudio's monitor shares the speaker's name.
        mic = sc.get_microphone(speaker.id if sys.platform == "win32" else str(speaker.name), include_loopback=True)
        rate, block = (USB_RATE, USB_BLOCK) if pad else (RATE, HAPTICS_FRAMES)
        log.info("Haptics over %s, listening to %s", "USB" if pad else "Bluetooth", speaker.name)
        checked = time.monotonic()
        with mic.recorder(samplerate=rate, channels=[0, 1], blocksize=block) as rec, \
                (pad.player(samplerate=rate, channels=4, blocksize=block) if pad else contextlib.nullcontext()) as out:
            while self._running and self._link() == link:
                if time.monotonic() - checked > 2:  # default speaker changed: reopen
                    if sc.default_speaker().id != speaker.id:
                        return
                    checked = time.monotonic()
                data = rec.record(numframes=None)  # blocks until the device has frames
                if not pad:
                    self._audio.extend(map(tuple, data.tolist()))
                elif self._racing():  # not racing: nothing written, the device plays silence
                    quad = np.zeros((len(data), 4), dtype=np.float32)
                    quad[:, 2:] = np.clip(data * self._gain(), -1.0, 1.0)
                    out.play(quad)
                    self.sent += 1

    def _send_bt(self):
        seq, quiet_since = 0, time.monotonic()
        nxt = time.perf_counter()
        while self._running:
            if self._link() != "bt":  # USB plays through the sound device instead
                time.sleep(0.2)
                nxt = time.perf_counter()
                continue
            nxt += PERIOD  # absolute deadlines: a late wake-up doesn't add up
            pause = nxt - time.perf_counter()
            if pause > 0:
                time.sleep(pause)
            elif pause < -0.1:  # fell far behind (sleep, debugger): resync instead of bursting
                nxt = time.perf_counter()
            frames = self._mix()
            now = time.monotonic()
            if max(abs(x) for x in frames) * 127 >= 1:
                quiet_since = now
            elif now - quiet_since > QUIET_HOLD_S:
                continue  # silent: send nothing, so the controller's own rumble works (menus, pause)
            if self.ds.send_haptics(seq, bytes(round(x * 127) & 0xFF for x in frames)):
                seq += 1
                self.sent += 1

    def _mix(self):
        """One report's samples, interleaved left/right, -1..1, kept near real time. A late capture plays silence:
        repeating old audio would add a frequency the game never made."""
        a, n = self._audio, HAPTICS_FRAMES
        if len(a) > 3 * n:  # more than ~32 ms queued: drop the oldest, keep two reports of slack
            for _ in range(len(a) - 2 * n):
                a.popleft()
        frames = [a.popleft() if a else (0.0, 0.0) for _ in range(n)]
        if not self._racing():
            return [0.0] * (2 * n)
        gain = self._gain()
        return [max(-1.0, min(1.0, gain * x)) for frame in frames for x in frame]  # 8-bit range: clip, nothing else
