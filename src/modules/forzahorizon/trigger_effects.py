"""Forza telemetry -> adaptive-trigger frames for L2 (brake) and R2 (throttle).

  TriggerEffects    - every effect (ABS, gear shift, rev limiter, resistance...) and which one each trigger
                      plays this tick (see L2() / R2() for the priority order).
  Redline           - where this car's rev limiter really is. rev_limit_ratio of it is the shift point, where
                      the redline buzz fires and the shift lights blink.
"""
import colorsys
import math
import statistics
import time

from modules.dualsense.adaptive_trigger import (
    RAW_MAX, off, rigid, vibrate, vibrate_zones, rigid_zones,
)

# Below this car speed (km/h) I trust raw wheel rotation instead of slip_ratio
# (slip_ratio degenerates near zero speed). Above it, slip_ratio is canonical.
LOW_SPEED_KMH = 5.0
# Wheel angular speed (rad/s) above which I count as spinning at standstill.
# ~30 rad/s = ~3 wheel revs/sec, clearly spun-up regardless of tire size.
BURNOUT_ROT_THRESHOLD = 30.0

# Forza drive_train enum -> wheels that receive engine torque.
DRIVEN_WHEELS = {0: ("fl", "fr"), 1: ("rl", "rr"), 2: ("fl", "fr", "rl", "rr")}


def _amp_to_strength(amp_byte):
    return max(1, min(8, (max(0, int(amp_byte)) // 32) + 1))

def max_abs(t, prefix, wheels=("fl", "fr", "rl", "rr")):
    return max(abs(t[f"{prefix}_{w}"]) for w in wheels)

def _ramp(value, deadzone, baseline, max_force, curve, ceiling):
    """deadzone..ceiling -> baseline..max_force, curve = exponent."""
    if value < deadzone:
        return baseline
    r = min(1.0, (value - deadzone) / max(ceiling - deadzone, 1))
    return baseline + (max_force - baseline) * (r ** curve)

def _wall_state(value, engaged, engage_at, release_at):
    """Hysteresis: enter wall at >= engage_at, leave at < release_at."""
    return value >= release_at if engaged else value >= engage_at

def build_wall(zones):
    """Static firmware wall - top `zones` (1-9) maxed. Built once at startup."""
    n = max(1, min(9, int(zones)))
    return rigid_zones([0] * (10 - n) + [8] * n)

def build_brake_walls(static_at, force, wall_zones):
    """End wall (top `wall_zones`) plus a static wall from brake byte `static_at` down.

    From `static_at` to the bottom of travel every zone holds `force` (a 0-255 byte
    mapped to strength) so the resistance never lightens again past the threshold; the
    top `wall_zones` stay maxed as the end wall. Firmware-held, so a fast stab can't
    skip it."""
    n = max(1, min(9, int(wall_zones)))
    strength = _amp_to_strength(force)
    start = min(9, int(static_at) * 10 // 256)
    zones = [strength if i >= start else 0 for i in range(10)]
    for i in range(10 - n, 10):
        zones[i] = 8
    return rigid_zones(zones)


class Redline:
    """The rpm where Forza's limiter cuts power: 0 W with the throttle held, in a settled forward gear, between 80%
    of max_rpm (a traction-control cut sits lower) and max_rpm. Per car and tune, the median of the last 9 hits once
    there are 3, so one odd reading can't move it; until then estimated from max_rpm (PR #87's measure)."""

    def __init__(self):
        self._car = self._gear = None
        self._gear_at = self._hit_at = 0.0
        self.hits = []

    def update(self, t, now):
        car = (t["car_ordinal"], t["car_performance_index"])
        if car != self._car:
            self._car, self.hits = car, []
        if t["gear"] != self._gear:
            self._gear, self._gear_at = t["gear"], now
        top = t["max_rpm"]
        if (t["power"] <= 0 and t["accel"] >= 160 and 1 <= t["gear"] <= 10 and now - self._gear_at > 0.5
                and top * 0.8 < t["rpm"] <= top and now - self._hit_at > 1):  # 1/s: one long hold is one hit
            self._hit_at = now
            self.hits = self.hits[-8:] + [t["rpm"]]
        if len(self.hits) >= 3:
            return statistics.median(self.hits)
        return top * max(0.80, min(0.98, 0.85 + (top - 5000) * 0.122 / 5500))  # 5000 rpm -> 85%, 10500 -> 97.2%


SWEEP_FROM = 0.6  # share of the idle..shift point span where the color sweep and the rev bar start
IDLE = (10, 10, 10, 0, 0)  # not racing, or a light handed back: very dim white, player LEDs off


def shift_lights(t, now, brightness):
    """report()'s (r, g, b, player LEDs, their dimming 0-2). The lightbar sweeps green -> yellow -> red up to the
    shift point while the player LEDs fill left to right like a rev bar; past it both blink at 5 Hz."""
    span = t.get("shift_rpm", 0) - t["idle_rpm"]
    if not t["on"] or t["rpm"] <= 0 or span <= 0:
        return IDLE if brightness else (0, 0, 0, 0, 2)  # already dim: brightness doesn't scale it, 0% is off
    x = ((t["rpm"] - t["idle_rpm"]) / span - SWEEP_FROM) / (1 - SWEEP_FROM)
    x = int(min(1.0, max(0.0, x)) * 16) / 16  # 16 steps: a new report only when the light visibly changes
    if x < 1:
        rgb, leds = colorsys.hsv_to_rgb((1 - x) / 3, 1, 1), 0b11111 << (5 - math.ceil(x * 5)) & 0b11111
    else:
        rgb, leds = ((1, 0, 0), 0b11111) if int(now * 10) % 2 else ((0, 0, 0), 0)
    k = brightness / 100
    return *(round(c * 255 * k) for c in rgb), leds if k else 0, 0 if k > 2 / 3 else 1 if k > 1 / 3 else 2


def handed_back(lights):
    """What the lights the app drove go back to: the idle lightbar (very dim white), player LEDs and mic LED off.
    A switched-off light then leaves nothing bright behind."""
    return IDLE if lights[0] else None, False if lights[1] is not None else None


def abs_active(t, s):
    """Brake held at speed with a wheel locking: what ABS rumble and the ABS light show."""
    return (t["brake"] >= max(1, s.abs_brake_threshold) and t["speed"] >= s.abs_min_speed_kmh
            and (max_abs(t, "tire_slip_ratio") >= s.abs_slip_ratio_threshold
                 or max_abs(t, "tire_combined_slip") >= s.abs_combined_slip_threshold))


# --- Trigger effects ------------------------------------------------------

class TriggerEffects:
    """(L2, R2) frames per tick. Each trigger plays the FIRST effect in its chain that has something to say;
    the order (numbered in L2() and R2()) is hand-tuned so the most informative effect wins. The effect
    methods return a frame or None."""

    def __init__(self):
        self.redline = Redline()
        self.abs_led = False  # the ABS light (mic LED) this tick
        self._abs_since = None
        self._l2_in_wall = self._r2_in_wall = False
        self._prev_gear = None
        self._shift_until = self._rev_until = 0.0

    def arm_shift(self, t, s, now):
        gear = t["gear"]
        if self._prev_gear is not None and gear != self._prev_gear:
            self._shift_until = now + s.gear_shift_duration_ms / 1000.0
        self._prev_gear = gear

    def shift_burst(self, s, now, pedal, wall_engage_at):
        if now >= self._shift_until:
            return None
        # Wall 0hz for kickback, else normal vibrate.
        if pedal >= (wall_engage_at + RAW_MAX) // 2:
            return vibrate_zones(_amp_to_strength(s.gear_shift_amp), 0, s.wall_zones)
        return vibrate(s.gear_shift_freq, s.gear_shift_amp)

    def rev_buzz(self, t, s, now):
        # Brief hold so rpm bouncing against the limit doesn't stutter.
        if not s.enable_rev_limiter:
            return None
        handbrake_full_throttle = (
            t["accel"] >= RAW_MAX * 0.8 and
            t["handbrake"] > 16 and t["speed"] < 1)
        if handbrake_full_throttle:
            return vibrate(s.rev_limit_freq, s.rev_limit_amp)
        if t["accel"] >= s.accel_deadzone:
            if 0 < t["shift_rpm"] <= t["rpm"]:
                self._rev_until = now + s.rev_limit_hold_ms / 1000.0
        if now < self._rev_until:
            return vibrate(s.rev_limit_freq, s.rev_limit_amp)
        return None

    def idle_buzz(self, t, s, now):
        # Software-oscillated idle: alternate vibrate amp every half-period for a chug feel.
        if not s.enable_idle_buzz:
            return None
        if t["speed"] >= s.idle_max_speed_kmh:
            return None
        if not (1 <= t["accel"] <= s.idle_accel_max):
            return None
        loud = (now / s.idle_period_s) % 1.0 < 0.5
        amp = s.idle_amp_high if loud else s.idle_amp_low
        return vibrate(s.idle_freq, amp)

    def wheelspin_buzz(self, t, s):
        # R2 buzz when tires lose grip (wheelspin or drift).
        # At speed: tire_combined_slip catches both longitudinal + lateral slip.
        # At standstill: slip values degenerate, so trust raw wheel rotation.
        if not s.enable_wheelspin_buzz:
            return None
        if t["accel"] < s.accel_deadzone:
            return None
        wheels = DRIVEN_WHEELS.get(t["drive_train"], ("fl", "fr", "rl", "rr"))
        if t["speed"] < LOW_SPEED_KMH:
            if max_abs(t, "wheel_rotation_speed", wheels) < BURNOUT_ROT_THRESHOLD:
                return None
        elif max_abs(t, "tire_combined_slip", wheels) < 1.0:
            return None
        # Surface profile: tarmac amp is the reference, others scale off it.
        amp = s.wheelspin_amp
        if any(t[f"wheel_in_puddle_{w}"] > 0 for w in wheels):
            return vibrate(130, 1)            # water: tarmac freq, slippery -> barely any
        rumble = max_abs(t, "surface_rumble", wheels)
        if rumble > 0.30:                                    # gravel / rocks: chunky thump
            return vibrate(15, min(255, amp * 3))
        if rumble > 0.10:                                    # dirt / loose: low rumble
            return vibrate(45, min(255, int(amp * 2)))
        return vibrate(130, amp)                             # tarmac: sharp squeal

    def abs_pulse(self, t, s):
        return vibrate(s.abs_freq, s.abs_amp) if s.enable_abs and abs_active(t, s) else None

    def brake_resistance(self, t, s):
        handbrake = s.enable_handbrake_bonus and t["handbrake"]
        if not s.enable_brake_resistance:
            return rigid(s.handbrake_bonus) if handbrake else off()
        force = _ramp(t["brake"], s.brake_deadzone, s.brake_baseline_force,
                      s.brake_max_force, s.brake_curve, s.brake_wall_engage_at)
        if handbrake:
            force += s.handbrake_bonus
        return rigid(force)

    def throttle_ramp(self, t, s):
        if not s.enable_throttle_resistance:
            return off()
        return rigid(_ramp(t["accel"], s.accel_deadzone, s.throttle_baseline_force,
                           s.throttle_max_force, s.throttle_curve, s.throttle_wall_engage_at))


    def update(self, t, s):
        if not t["on"]:
            self.abs_led, self._abs_since = False, None
            return off(), off()
        now = time.monotonic()
        t["shift_rpm"] = s.rev_limit_ratio * self.redline.update(t, now)  # also read by shift_lights()
        if abs_active(t, s):  # the ABS light blinks with the rumble: on for the first half of each abs_freq period
            self._abs_since = self._abs_since or now
            self.abs_led = int((now - self._abs_since) * s.abs_freq * 2) % 2 == 0
        else:
            self.abs_led, self._abs_since = False, None
        if s.enable_gear_shift or s.enable_gear_shift_brake:
            self.arm_shift(t, s, now)
        return self.L2(t, s, now), self.R2(t, s, now)

    def L2(self, t, s, now):
        brake = t["brake"]

        # 1. Gear shift thump - brief burst on shift, masks everything below
        if s.enable_gear_shift_brake:
            shift = self.shift_burst(s, now, brake, s.brake_wall_engage_at)
            if shift:
                return shift

        # 2. ABS pulse - tire lockup under hard braking
        pulse = self.abs_pulse(t, s)
        if pulse:
            return pulse

        # 3. Firmware end wall - hard wall near 100% travel (latched via hysteresis); part of the shift thump
        self._l2_in_wall = s.enable_gear_shift_brake and _wall_state(brake, self._l2_in_wall,
                                                                     s.brake_wall_engage_at, s.brake_wall_release_at)
        if self._l2_in_wall:
            return build_wall(s.wall_zones)

        # 4. Static brake wall - optional fixed wall mid-travel; replaces ramp
        if s.enable_brake_static_wall:
            return build_brake_walls(s.brake_static_wall_at, s.brake_static_wall_force, s.wall_zones)

        # 5. Brake resistance - default rigid ramp
        return self.brake_resistance(t, s)

    def R2(self, t, s, now):
        accel = t["accel"]

        # 1. Gear shift thump - brief burst on shift, masks everything below
        if s.enable_gear_shift:
            shift = self.shift_burst(s, now, accel, s.throttle_wall_engage_at)
            if shift:
                return shift

        # 2. Idle buzz - stationary with light throttle
        idle = self.idle_buzz(t, s, now)
        if idle is not None:
            return idle

        # 3. Rev limiter buzz - rpm at/over the shift point, or handbrake-burnout
        rev = self.rev_buzz(t, s, now)
        if rev:
            return rev

        # 4. Wheelspin buzz - driven wheels spinning, surface-aware amp/freq
        spin = self.wheelspin_buzz(t, s)
        if spin is not None:
            return spin

        # 5. Firmware end wall - hard wall near 100% travel (latched via hysteresis); part of the shift thump
        self._r2_in_wall = s.enable_gear_shift and _wall_state(accel, self._r2_in_wall,
                                                               s.throttle_wall_engage_at, s.throttle_wall_release_at)
        if self._r2_in_wall:
            return build_wall(s.wall_zones)

        # 6. Throttle resistance - default rigid ramp
        return self.throttle_ramp(t, s)
