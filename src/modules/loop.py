"""The per-packet loop: telemetry in, trigger frames out (only on change), haptics fed, exit when the game is gone."""
import logging
import time

from modules.dualsense.adaptive_trigger import off
from modules.dualsense.haptics import Haptics
from modules.forzahorizon import GameWatcher, TriggerEffects, parse_packet
from modules.forzahorizon.trigger_effects import handed_back, max_abs, shift_lights

log = logging.getLogger("fhds")


def run(ds, listener, s, stop_event, watcher=None):
    """Until stop_event is set, the game closes, or telemetry stops for s.telemetry_lost_exit_s."""
    OFF = off()
    effects = TriggerEffects()
    watcher = watcher or GameWatcher()  # the session's, so the System tab can show what it found
    haptics = None  # Haptics while switched on; a new one each time, so a stopped one's threads just end
    prev = None
    prev_lights = (None, None)
    last_pkt = time.monotonic()
    last_log = 0.0
    pkt_count = 0
    lost = False
    if s.enable_haptics and ds.is_dsx:
        log.info("Haptics are off in DSX mode: DSX owns the controller")

    def show(lights):
        """Send lights that changed; a light that just went off (None) is handed back."""
        nonlocal prev_lights
        if lights != prev_lights:
            ds.set_lights(tuple(b if a is None else a for a, b in zip(lights, handed_back(prev_lights))))
            prev_lights = lights

    try:
        while not stop_event.is_set():
            now = time.monotonic()
            if watcher.poll(s.game_poll_interval_s) and s.exit_on_game_close:
                log.info("Game process closed - exiting.")
                break
            want = s.enable_haptics and not ds.is_dsx  # follows the switch within one recv timeout
            if want and not haptics:
                haptics = Haptics(s, ds)
                haptics.start()
            elif haptics and not want:
                haptics.stop()
                haptics = None

            pkt, addr = listener.recv_latest()
            if pkt is None:
                idle = now - last_pkt
                if idle > 5.0 and not pkt_count and not lost:  # never got one: a setup problem
                    log.warning("No UDP packets yet - check Forza Horizon Data Out IP/port and Windows Firewall")
                    lost = True
                if idle > 1.0 and prev != (OFF, OFF):
                    ds.set(OFF, OFF)
                    prev = (OFF, OFF)
                if idle > 1.0:  # game paused or gone: lights too
                    show((None, None))
                # Telemetry flowed, then stopped this long: the game was killed (or the watcher missed it).
                if pkt_count > 0 and idle > s.telemetry_lost_exit_s:
                    log.info("Telemetry lost for %.0fs - exiting.", idle)
                    break
                continue

            pkt_count += 1
            last_pkt = now
            if pkt_count == 1:
                log.info("First packet from %s:%d (%d bytes)%s", addr[0], addr[1], len(pkt),
                         " [DSX]" if ds.is_dsx else "")
            try:
                t = parse_packet(pkt)
            except ValueError as e:
                log.warning("Bad packet from %s:%d (%d bytes): %s", addr[0], addr[1], len(pkt), e)
                continue

            if haptics:
                haptics.update(t)
            try:  # a trigger-effect bug must not stop the loop: skip the frame
                left, right = effects.update(t, s)
            except Exception as e:
                log.warning("trigger effects failed: %s", e)
                continue

            if (left, right) != prev:
                try:
                    ds.set(left, right)
                    prev = (left, right)
                except Exception as e:  # HID write can fail on disconnect; the reconnect logic retries
                    log.debug("ds.set failed: %s", e)
            show((shift_lights(t, now, s.light_brightness) if s.enable_shift_lights else None,
                  effects.abs_led if s.enable_abs_light else None))

            if now - last_log >= 1.0:
                last_log = now
                log.debug("[%s] %6.1f km/h | gear %d | gas %3d R=%s | brake %3d L=%s | slip %.2f combined %.2f",
                          "RACE" if t["on"] else "MENU", t["speed"], t["gear"], t["accel"], right, t["brake"], left,
                          max_abs(t, "tire_slip_ratio"), max_abs(t, "tire_combined_slip"))
    finally:
        if haptics:
            haptics.stop()
        show((None, None))
