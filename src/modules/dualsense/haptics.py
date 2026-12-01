"""The game's sound on the DualSense's haptic actuators: feel the engine. USB and Bluetooth.

The speaker output is captured as it is (loopback). Loopback is taken before the volume knob (measured:
speakers at 36% still capture at full level), so a quiet speaker volume doesn't weaken the haptics.
Both links play the same thing (same source, strength and racing gate); only the way out differs:
  Bluetooth: resampled by the OS to 3 kHz, sent as report 0x32, 32 stereo frames every 32/3000 s.
  USB: the controller is a 4-channel sound card whose channels 3-4 drive the actuators; played there at 48 kHz.
It only plays while racing (telemetry says so). Forza's own vibration wins while it runs.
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
    """Runs while haptics are on and the app drives the controller. update(t) is fed by the telemetry loop."""

    def __init__(self, settings, ds):
        self.settings = settings
        self.ds = ds
        self._audio = collections.deque(maxlen=RATE // 10)  # <=100 ms of captured frames; old ones drop
        self._prev = [(0.0, 0.0)] * HAPTICS_FRAMES  # the last block, to cover a late capture
        self._racing_until = 0.0
        self._speaker_checked = 0.0
        self._running = False
        self.late = self.sent = self.gaps = 0

    def start(self):
        self._running = True
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)  # 1 ms sleeps for the 10.7 ms pace
        threading.Thread(target=self._audio_loop, name="fhds-haptics-audio", daemon=True).start()
        threading.Thread(target=self._send_bt, name="fhds-haptics-bt", daemon=True).start()
        log.info("Haptics on: game sound -> controller")

    def stop(self):
        if not self._running:
            return
        self._running = False
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.winmm.timeEndPeriod(1)
        log.info("Haptics off (%d blocks sent, %d late, %d covered gaps)", self.sent, self.late, self.gaps)

    def update(self, t):
        if t["on"]:
            self._racing_until = time.monotonic() + RACING_HOLD_S

    def _link(self):
        """"bt", "usb" or None: how the controller is connected right now."""
        return ("bt" if self.ds.lay["bt"] else "usb") if self.ds.connected else None

    def _racing(self):
        return time.monotonic() < self._racing_until

    def _gain(self):
        return self.settings.haptics_engine_gain / 100

    def _audio_loop(self):
        """soundcard needs COM in the thread that uses it, but sets it up only in the thread that first imports it
        (and fails its import in a thread that already has it). So: import first, then COM for this thread;
        without it, haptics switched off and on again fail with CO_E_NOTINITIALIZED."""
        try:
            import soundcard as sc
        except Exception as e:
            log.warning("Haptics: audio capture unavailable (%s)", e)
            return
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.ole32.CoInitializeEx(None, 0)  # multithreaded, like soundcard's; S_FALSE if it just did
        try:
            self._route_audio(sc)
        finally:
            if sys.platform == "win32":
                ctypes.windll.ole32.CoUninitialize()

    def _route_audio(self, sc):
        """Capture the default speaker and stream it for the current link; follow link and device changes."""
        # soundcard warns on every capture gap (start-up, a busy CPU); a gap is just a short silence here.
        warnings.filterwarnings("ignore", "data discontinuity", module="soundcard")
        warned = False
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

    def _still(self, sc, speaker, link):
        """Keep going? Not when stopped or the link changed; every 2 s also check the default speaker."""
        if not self._running or self._link() != link:
            return False
        now = time.monotonic()
        if now - self._speaker_checked < 2:
            return True
        self._speaker_checked = now
        return sc.default_speaker().id == speaker.id

    def _stream(self, sc, link, pad):
        """Capture the default speaker's channels 1-2 (if the controller is the default speaker, our channels 3-4
        must not loop back in). Bluetooth: into the queue _send_bt paces out. USB: straight to the pad's channels
        3-4; WASAPI opens only channels 0..n-1, so all 4 are opened and 1-2 get silence (mixed with other apps')."""
        import numpy as np
        speaker = sc.default_speaker()
        # By id on Windows: a name can also match a real microphone. PulseAudio's loopback (monitor) has its own id,
        # so there the name it shares with the speaker finds it.
        mic = sc.get_microphone(speaker.id if sys.platform == "win32" else str(speaker.name), include_loopback=True)
        rate, block = (USB_RATE, USB_BLOCK) if pad else (RATE, HAPTICS_FRAMES)
        log.info("Haptics over %s, listening to %s%s", "USB" if pad else "Bluetooth", speaker.name,
                 f", playing on {pad.name} channels 3-4" if pad else "")
        with mic.recorder(samplerate=rate, channels=[0, 1], blocksize=block) as rec, \
                (pad.player(samplerate=rate, channels=4, blocksize=block) if pad else contextlib.nullcontext()) as out:
            while self._still(sc, speaker, link):
                data = rec.record(numframes=None)
                if not len(data):
                    pass
                elif not pad:
                    self._audio.extend(map(tuple, data.tolist()))
                elif self._racing():  # not racing: nothing written, the device plays silence
                    quad = np.zeros((len(data), 4), dtype=np.float32)
                    quad[:, 2:] = np.clip(data * self._gain(), -1.0, 1.0)
                    out.play(quad)
                    self.sent += 1
                time.sleep(0.001)

    def _send_bt(self):
        seq, quiet_since = 0, time.monotonic()
        nxt = time.perf_counter()
        while self._running:
            if self._link() != "bt":  # USB plays through the sound device instead
                time.sleep(0.2)
                nxt = time.perf_counter()
                continue
            nxt += PERIOD
            pause = nxt - time.perf_counter()
            if pause > 0:
                time.sleep(pause)
            else:
                self.late += 1
                if pause < -0.1:  # fell far behind (sleep, debugger): resync instead of bursting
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

    def _take_audio(self, n):
        """n captured frames, kept close to real time: drop what has fallen behind, cover what is late."""
        a = self._audio
        if len(a) > 3 * n:  # more than ~32 ms queued: drop the oldest, keep two reports of slack
            for _ in range(len(a) - 2 * n):
                a.popleft()
        frames = [a.popleft() for _ in range(min(n, len(a)))]
        if len(frames) < n:  # capture is late: continue the last block's waveform, quieter, instead of a gap
            self.gaps += 1
            frames += [(x * 0.7, y * 0.7) for x, y in self._prev[len(frames):]]
        self._prev = frames
        return frames

    def _mix(self):
        """One report's samples, interleaved left/right, -1..1."""
        audio = self._take_audio(HAPTICS_FRAMES)
        if not self._racing():  # not racing: nothing plays
            return [0.0] * (2 * HAPTICS_FRAMES)
        gain = self._gain()
        return [max(-1.0, min(1.0, gain * x)) for frame in audio for x in frame]  # 8-bit range: clip, nothing else
