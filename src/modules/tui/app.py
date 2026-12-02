"""Textual terminal UI. The backend is a Session; worker threads reach widgets only through call_from_thread."""
import logging
import threading
import webbrowser

from rich.markup import escape
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Input, Static, Switch, TabbedContent, TabPane

from lang import set_language, t
from modules.config import preferences, profiles
from modules.session import CHANGELOG_URL, SPONSOR_URL, Session

from .pages import ControlsTab, LangTab, LogsTab, ProfilesTab, SettingsTab, SystemTab, as_text
from .widgets import RangeSlider

STATUS_COLORS = {"blue": "dodgerblue", "green": "green", "red": "red"}


class _LogHandler(logging.Handler):
    def __init__(self, app):
        super().__init__()
        self.app = app

    def handle(self, record):
        # Without the handler lock: emit waits for the UI thread, which may be logging itself (deadlock).
        if self.filter(record):
            self.emit(record)

    def emit(self, record):
        if self.app.tearing_down:  # call_from_thread on a stopped app raises
            return
        msg = self.format(record)
        if threading.get_ident() == self.app._thread_id:
            self.app.write_log(msg, record.levelno)
        else:
            self.app.call_from_thread(self.app.write_log, msg, record.levelno)


class TriggerTUI(App):
    CSS = """
    Screen { background: $surface; }
    #topbar, #bottombar { height: 1; background: $boost; }
    #topbar { dock: top; height: auto; max-height: 4; }
    #status { height: auto; }
    #bottombar { dock: bottom; }
    #profile { width: auto; padding: 0 2; color: $accent; text-style: bold; }
    #status { width: 1fr; padding: 0 2; text-align: center; }
    #version { width: auto; padding: 0 2; color: $text-muted; }
    #version:hover { color: $accent; text-style: underline; }
    #bb-spacer { width: 1fr; }
    .bb-btn { height: 1; min-height: 1; width: auto; min-width: 0; padding: 0 2; margin: 0; border: none;
              background: transparent; color: $text-muted; }
    .bb-btn:hover { background: $accent 30%; color: $text; }
    #bb-sponsor { background: hotpink; color: white; text-style: bold; }
    #bb-changelog { color: $accent; text-style: bold; }
    Tabs { align-horizontal: center; }
    TabPane { padding: 0; }

    ControlsTab, SettingsTab, SystemTab, ProfilesTab, LangTab { padding: 1 2; }
    .section { text-style: bold; color: $accent; padding: 1 0 0 1; }
    .row { height: 3; width: 1fr; align-vertical: middle; padding: 0 1; }
    .row Switch { margin-right: 2; }
    .row Label { height: 3; content-align: left middle; }
    .row Label.field { width: 32; }
    .row .spacer { width: 1fr; }
    .row RangeSlider { width: 1fr; min-width: 20; height: 1; padding: 0; margin: 1 1; }
    .row Input { width: 10; height: 3; }
    .row Input.wide { width: 24; }
    .hint { width: 1fr; height: auto; color: $text-muted; padding: 0 1 1 3; }
    .warn { width: 1fr; height: auto; color: $warning; padding: 1 0; }
    ControlsTab .grid, ControlsTab .column { height: auto; }
    ControlsTab .column { width: 1fr; padding: 0 1; }
    ControlsTab .column .row Label { width: 1fr; }
    .-narrow ControlsTab .grid { layout: vertical; }
    .-narrow .row Label.field { width: 20; }
    .-narrow .row RangeSlider { min-width: 8; }
    #reset-settings { width: 1fr; margin: 2 0 1 0; }
    #controller-hid-section, #controller-radio { height: auto; }
    #controller-hid-section > * { margin: 0 1; }
    ListView { height: auto; min-height: 5; max-height: 20; border: round $accent 40%; margin: 0 0 1 0; }
    ListView > ListItem { padding: 0 1; }
    .buttons { height: auto; margin: 0 0 1 0; }
    .buttons Input { width: 1fr; }
    .buttons Button { margin: 0 0 0 1; }
    LogsTab .toolbar { height: 1; padding: 0 1; background: $boost; }
    LogsTab .caption { color: $text-muted; padding: 0 1 0 0; }
    LogsTab .tb-action { width: auto; padding: 0 2; margin: 0 1 0 0; background: $panel; }
    LogsTab .tb-action:hover { background: $accent 30%; }
    LogsTab .tb-action.-active { color: $background; background: $accent; text-style: bold; }
    LogsTab Log { padding: 0 1; border-top: hkey $foreground 20%; }
    """
    BINDINGS = [("q", "quit", "Quit"), ("s", "open_url('sponsor')", "♥ Sponsor")]
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (80, "-normal"), (120, "-wide")]

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        set_language(settings.language)
        self.session = Session(settings, on_exit=lambda: self.call_from_thread(self.exit))
        self.loading = False  # reload_widgets is moving widgets: handlers mustn't save
        self.tearing_down = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("", id="profile")
            yield Static("", id="status")
            yield Static(f"v{preferences.version() or '?'}", id="version")
        with TabbedContent(initial="tab-controls"):
            for key, tab_id, page in (("Controls", "controls", ControlsTab), ("Profiles", "profiles", ProfilesTab),
                                      ("Settings", "settings", SettingsTab), ("System", "system", SystemTab),
                                      ("Language", "lang", LangTab)):
                with TabPane(t(key), id=f"tab-{tab_id}"):
                    yield page()
            with TabPane(t("Logs"), id="tab-logs"):
                yield LogsTab()
        with Horizontal(id="bottombar"):
            yield Button(f"q  {t('Quit')}", id="bb-quit", classes="bb-btn")
            yield Static(id="bb-spacer")
            yield Button(t("Changelog"), id="bb-changelog", classes="bb-btn")
            yield Button(f"♥ {t('Sponsor')}", id="bb-sponsor", classes="bb-btn")

    def on_mount(self):
        self.title = "FH DualSense"
        handler = _LogHandler(self)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().handlers[:] = [handler]
        logging.getLogger().setLevel(logging.INFO)
        self.refresh_status()
        self.refresh_profile()
        self._status_timer = self.set_interval(1.0, self.refresh_status)
        self.call_after_refresh(self.session.start)

    async def relabel(self):
        """After a language change: rebuild every tab in the new language, back on the Language tab."""
        await self.recompose()
        self.query_one(TabbedContent).active = "tab-lang"
        self.refresh_status()
        self.refresh_profile()

    def on_unmount(self):
        self.tearing_down = True  # backend shutdown logs; those records must not reach unmounted widgets
        self._status_timer.stop()
        logging.getLogger().handlers.clear()
        self.session.stop()

    def refresh_status(self):
        color, text = self.session.status()
        for status in self.query("#status"):  # none while the app is shutting down and the timer fires late
            status.update(f"DualSense: [bold {STATUS_COLORS[color]}]{escape(text)}[/]")

    def refresh_profile(self):
        active = profiles.load_profiles().get("active") or t("(none)")
        self.query_one("#profile", Static).update(f"{t('Profile')}: {escape(active)}")

    def write_log(self, msg, level):
        for tab in self.query(LogsTab):
            tab.write(msg, level)

    def reload_widgets(self):
        """After a profile load or reset: show the new values without saving them again."""
        s = self.settings
        self.loading = True
        try:
            for sw in self.query(Switch):
                if hasattr(s, sw.id or ""):
                    sw.value = getattr(s, sw.id)
            for box in self.query(Input):
                attr = (box.id or "").removeprefix("set-")
                if box.id != attr and hasattr(s, attr):
                    box.value = as_text(getattr(s, attr))
            for slider in self.query(RangeSlider):
                slider.value = float(getattr(s, slider.id.removeprefix("slider-")))
        finally:
            self.loading = False

    def action_open_url(self, which):
        url = SPONSOR_URL if which == "sponsor" else CHANGELOG_URL
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()  # can block on a cold start

    def on_click(self, event):
        if getattr(event.widget, "id", None) == "version":
            self.action_open_url("changelog")

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "bb-quit":
            self.exit()
        elif event.button.id in ("bb-sponsor", "bb-changelog"):
            self.action_open_url(event.button.id.removeprefix("bb-"))
