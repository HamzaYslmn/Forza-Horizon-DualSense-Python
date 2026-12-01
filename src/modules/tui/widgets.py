"""A mouse-draggable slider for the terminal (Textual has none)."""
from rich.text import Text
from textual import events
from textual.message import Message
from textual.reactive import reactive
from textual.widget import Widget


class RangeSlider(Widget, can_focus=True):
    """Bar over [min, max]: click or drag to set; Left/Right step, PageUp/PageDown ten steps, Home/End ends."""

    DEFAULT_CSS = "RangeSlider { height: 3; padding: 1 0; width: 1fr; min-width: 8; color: $accent; }"
    value: reactive[float] = reactive(0.0)

    class Changed(Message):
        def __init__(self, slider, value):
            super().__init__()
            self.slider = slider
            self.value = value

    def __init__(self, value, min_val=0.0, max_val=1.0, step=None, id=None):
        super().__init__(id=id)
        self.min_val, self.max_val = float(min_val), float(max_val)
        span = self.max_val - self.min_val
        self.step = float(step) if step else (1.0 if span > 50 and span.is_integer() else span / 200 or 1.0)
        self.value = self._clamp(float(value))

    def _clamp(self, v):
        return max(self.min_val, min(self.max_val, v))

    def render(self):
        span = self.max_val - self.min_val
        width = max(self.size.width, 1)
        filled = max(0, min(width, round(width * (self.value - self.min_val) / span))) if span else 0
        return Text("█" * filled + "─" * (width - filled))

    def watch_value(self, _old, _new):
        self.refresh()

    def _emit(self, new):
        new = self._clamp(new)
        if abs(new - self.value) > 1e-9:
            self.value = new
            self.post_message(self.Changed(self, new))

    def _from_x(self, x):
        width = max(self.size.width - 1, 1)
        v = self.min_val + max(0, min(width, x)) / width * (self.max_val - self.min_val)
        return round((v - self.min_val) / self.step) * self.step + self.min_val

    def on_mouse_down(self, event: events.MouseDown):
        self._emit(self._from_x(event.x))
        self.capture_mouse()

    def on_mouse_move(self, event: events.MouseMove):
        if event.button:  # dragging
            self._emit(self._from_x(event.x))

    def on_mouse_up(self, _event):
        self.release_mouse()

    def on_key(self, event: events.Key):
        moves = {"left": -self.step, "right": self.step, "pagedown": -10 * self.step, "pageup": 10 * self.step}
        if event.key in moves:
            self._emit(self.value + moves[event.key])
        elif event.key in ("home", "end"):
            self._emit(self.min_val if event.key == "home" else self.max_val)
        else:
            return
        event.stop()
