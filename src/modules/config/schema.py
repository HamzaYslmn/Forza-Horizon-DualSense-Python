"""What the settings screens show, shared by the GUI and the TUI. Texts are English source strings for lang.t().

A field is (attr, label, min, max, hint): min/max None = switch (bool) or text box (str).
"""

# Per-trigger effect switches, highest priority first (the order forzahorizon.TriggerEffects applies them).
TRIGGER_CONTROLS = [
    ("L2 - Brake", [
        ("enable_gear_shift_brake", "Shift thump"),
        ("enable_abs", "ABS rumble"),
        ("enable_brake_static_wall", "Static brake wall"),
        ("enable_brake_resistance", "Brake stiffness"),
        ("enable_handbrake_bonus", "Handbrake stiffness bonus"),
    ]),
    ("R2 - Throttle", [
        ("enable_gear_shift", "Shift thump"),
        ("enable_rev_limiter", "Redline buzz"),
        ("enable_wheelspin_buzz", "Wheelspin buzz"),
        ("enable_idle_buzz", "Idle buzz"),
        ("enable_throttle_resistance", "Throttle stiffness"),
    ]),
]

# Shown under the trigger switches on the Controls tab.
CONTROL_SECTIONS = [
    ("Lights", [
        ("enable_shift_lights", "Shift lights", None, None,
         "The lightbar turns from green to red as the revs climb, "
         "the player LEDs fill up like a rev bar, and both blink at the limiter."),
        ("enable_abs_light", "ABS light", None, None, "The mic LED blinks with the ABS rumble."),
        ("light_brightness", "Light brightness (%)", 0, 100,
         "0% turns them off."),
    ]),
    ("Haptics", [
        ("enable_haptics", "Engine sound on the controller", None, None,
         "Feel the game's sound through the controller while racing. When Forza vibrates, you feel Forza instead."),
        ("haptics_engine_gain", "Engine sound strength (%)", 0, 500,
         "100% = the game's full sound."),
    ]),
]

SETTING_SECTIONS = [
    ("Pedal dead zones", [
        ("accel_deadzone", "Gas trigger dead zone", 0, 255, ""),
        ("brake_deadzone", "Brake trigger dead zone", 0, 255, ""),
    ]),
    ("Left trigger - Brake force", [
        ("brake_baseline_force", "Resting stiffness", 0, 255, ""),
        ("brake_max_force", "Hard-press stiffness", 0, 255, ""),
        ("brake_curve", "Stiffness curve shape", 0.1, 20.0, ""),
        ("handbrake_bonus", "Handbrake extra stiffness", 0, 255, ""),
    ]),
    ("Left trigger - Static wall (optional)", [
        ("brake_static_wall_at", "Wall position on the trigger", 0, 255, ""),
        ("brake_static_wall_force", "Wall hardness", 0, 255, ""),
    ]),
    ("Right trigger - Gas force", [
        ("throttle_baseline_force", "Resting stiffness", 0, 255, ""),
        ("throttle_max_force", "Hard-press stiffness", 0, 255, ""),
        ("throttle_curve", "Stiffness curve shape", 0.1, 20.0, ""),
    ]),
    ("ABS (anti-lock brake) rumble", [
        ("abs_brake_threshold", "Only when braking harder than", 0, 255, ""),
        ("abs_min_speed_kmh", "Only when faster than (km/h)", 0.0, 500.0, ""),
        ("abs_slip_ratio_threshold", "Wheel slip sensitivity", 0.0, 10.0, ""),
        ("abs_combined_slip_threshold", "Tire grip sensitivity", 0.0, 10.0, ""),
        ("abs_freq", "Rumble speed (Hz)", 0, 255, ""),
        ("abs_amp", "Rumble strength", 0, 255, ""),
    ]),
    ("Redline (rev limiter) buzz", [
        ("rev_limit_ratio", "Shift point (share of redline)", 0.0, 1.0,
         "Learned per car. The buzz and blink start here."),
        ("rev_limit_freq", "Buzz speed (Hz)", 0, 255, ""),
        ("rev_limit_amp", "Buzz strength", 0, 255, ""),
        ("rev_limit_hold_ms", "Buzz hold time (ms)", 0.0, 1000.0, ""),
    ]),
    ("Wheelspin buzz", [("wheelspin_amp", "Buzz strength", 0, 255, "")]),
    ("Idle buzz", [("idle_amp_high", "Idle strength", 0, 255, "")]),
    ("Gear shift thump", [
        ("gear_shift_freq", "Thump speed (Hz)", 0, 255, ""),
        ("gear_shift_amp", "Thump strength", 0, 255, ""),
        ("gear_shift_duration_ms", "Thump length (ms)", 0.0, 2000.0, ""),
    ]),
]

SYSTEM_SECTIONS = [
    ("DSX", [
        ("use_dsx", "DSX integration", None, None,
         "Send triggers to DualSenseX over UDP. Takes effect immediately."),
        ("dsx_host", "Host", None, None, "Default 127.0.0.1. Must match the host in DSX."),
        ("dsx_port", "Port", 1, 65535, "Default 6969. Used only when DSX doesn't publish its own port."),
    ]),
    ("Forza telemetry (applies on next launch)", [
        ("udp_host", "Data Out IP Address", None, None,
         "127.0.0.1 = Forza on this PC. 0.0.0.0 = Forza on another PC too (enter this PC's network IP in Forza). "
         "For IPv6 write ::1, or :: for every address."),
        ("udp_port", "Data Out IP Port", 1, 65535,
         "In Forza: Settings > HUD and Gameplay. Turn Data Out on and enter the same address and port there."),
        ("udp_forward", "Forward telemetry", None, None,
         "Send a copy of every packet to other apps (e.g. SimHub), so they can read Forza at the same time."),
        ("udp_forward_to", "Forward to", None, None,
         "host:port, separate several with commas. Default 127.0.0.1:5301."),
    ]),
    ("Startup pulse", [("startup_pulse_force", "Startup buzz strength", 0, 255, "")]),
    ("Reconnect", [
        ("enable_reconnect", "Auto-reconnect when controller drops", None, None, ""),
        ("reconnect_interval_s", "Reconnect check interval (s)", 0.1, 60.0, ""),
    ]),
    ("Game detection", [
        ("exit_on_game_close", "Auto-exit when the game closes", None, None, ""),
        ("game_poll_interval_s", "Game-watch check interval (s)", 0.1, 60.0, ""),
    ]),
]

TYPED_ONLY = ("udp_port", "dsx_port")  # numbers you type, not drag

RANGES = {attr: (lo, hi) for sections in (CONTROL_SECTIONS, SETTING_SECTIONS, SYSTEM_SECTIONS)
          for _, fields in sections for attr, _label, lo, hi, _hint in fields if lo is not None}
