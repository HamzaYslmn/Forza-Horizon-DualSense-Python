"""One widget per tab. Settings change through app.session.set(), which saves, logs and applies them."""
import asyncio
import logging

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, ListItem, ListView, Log, RadioButton, RadioSet, Static, Switch

from lang import available, t
from modules.config import paths, preferences, profiles
from modules.config.schema import (CONTROL_SECTIONS, RANGES, SETTING_SECTIONS, SYSTEM_SECTIONS, TRIGGER_CONTROLS,
                                   TYPED_ONLY)
from modules.dualsense import find_controllers, is_bluetooth

from .widgets import RangeSlider

log = logging.getLogger("fhds")


def as_text(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def _parse(raw, current):
    """Typed text as the setting's type (int, float or text); ValueError if it isn't one."""
    if isinstance(current, int):
        return int(float(raw))
    return float(raw) if isinstance(current, float) else raw


class SettingsTab(VerticalScroll):
    """Sections of switches, sliders and boxes; the System and Controls tabs are the same with other sections."""
    SECTIONS = SETTING_SECTIONS

    def compose(self) -> ComposeResult:
        for section, fields in self.SECTIONS:
            yield Label(t(section), classes="section")
            for attr, label, lo, hi, hint in fields:
                value = getattr(self.app.settings, attr)
                with Horizontal(classes="row"):
                    if isinstance(value, bool):
                        yield Switch(value=value, id=attr)
                        yield Label(t(label))
                    else:
                        yield Label(t(label), classes="field")
                        if lo is None or attr in TYPED_ONLY:
                            yield Label("", classes="spacer")  # keeps the box in the slider rows' box column
                        else:  # integers snap to 5 when dragged
                            yield RangeSlider(value, lo, hi, step=5 if isinstance(value, int) else None,
                                              id=f"slider-{attr}")
                        yield Input(as_text(value), id=f"set-{attr}", classes="wide" if lo is None else "",
                                    type="integer" if isinstance(value, int) else "number" if lo is not None
                                    else "text")
                if hint:
                    yield Label(t(hint), classes="hint")
        if self.SECTIONS is SETTING_SECTIONS:
            yield Button(t("Reset to defaults"), id="reset-settings", variant="error")

    def on_switch_changed(self, event: Switch.Changed):
        if not self.app.loading:
            self.app.session.set(event.switch.id, event.value)

    def on_range_slider_changed(self, event: RangeSlider.Changed):
        if self.app.loading:
            return
        attr = event.slider.id.removeprefix("slider-")
        new = round(event.value) if isinstance(getattr(self.app.settings, attr), int) else event.value
        self.app.session.set(attr, new)
        self.query_one(f"#set-{attr}", Input).value = as_text(new)

    def on_input_submitted(self, event: Input.Submitted):
        self._commit(event.input, strict=True)

    def on_input_changed(self, event: Input.Changed):
        if not self.app.loading:
            self._commit(event.input, strict=False)  # live while typing; half-typed values are skipped

    def _commit(self, box, strict):
        if not (box.id or "").startswith("set-") or not box.value.strip():
            return
        attr = box.id.removeprefix("set-")
        current = getattr(self.app.settings, attr)
        try:
            new = _parse(box.value.strip(), current)
        except ValueError:
            if strict:
                box.value = as_text(current)
            return
        if attr in RANGES:
            lo, hi = RANGES[attr]
            clamped = type(current)(max(lo, min(hi, new)))
            if clamped != new:
                if not strict:
                    return
                new = clamped
                box.value = as_text(new)
        if self.app.session.set(attr, new):
            for slider in self.query(f"#slider-{attr}"):
                slider.value = float(new)

    def on_button_pressed(self, event: Button.Pressed):
        button = event.button
        if button.id != "reset-settings":
            return
        self.reset_armed = not getattr(self, "reset_armed", False)  # the first click only arms it
        button.label = t("Click again to confirm reset") if self.reset_armed else t("Reset to defaults")
        if self.reset_armed:
            self.set_timer(4, lambda: self._disarm(button))
            return
        preferences.reset(self.app.settings)
        self.app.reload_widgets()
        log.info("Settings reset to defaults.")

    def _disarm(self, button):
        self.reset_armed = False
        button.label = t("Reset to defaults")


class ControlsTab(SettingsTab):
    SECTIONS = CONTROL_SECTIONS
    BUZZ = {attr for _title, toggles in TRIGGER_CONTROLS for attr, _label in toggles}

    def compose(self) -> ComposeResult:
        with Horizontal(classes="grid"):
            for title, toggles in TRIGGER_CONTROLS:
                with Vertical(classes="column"):
                    yield Label(t(title), classes="section")
                    for attr, label in toggles:
                        with Horizontal(classes="row"):
                            yield Switch(value=getattr(self.app.settings, attr), id=attr)
                            yield Label(t(label))
        yield from super().compose()

    def on_switch_changed(self, event: Switch.Changed):
        super().on_switch_changed(event)
        if not self.app.loading and event.switch.id in self.BUZZ:
            self.app.session.haptic(event.value)


class SystemTab(SettingsTab):
    SECTIONS = SYSTEM_SECTIONS

    def compose(self) -> ComposeResult:
        self._devices = []
        yield Label(t("Controller"), classes="section")
        with Vertical(id="controller-hid-section"):  # hidden while DSX owns the controller
            yield Label(t("Lock the app to a specific DualSense, or let it pick the first one."), classes="hint")
            yield RadioSet(*self._radio_buttons(), id="controller-radio")
            yield Button(t("Rescan"), id="controller-rescan")
        yield Label(t("DSX is active - controller managed by DSX. Disable DSX to select a controller here."),
                    id="dsx-controller-note", classes="hint")
        yield Label(t("Updates"), classes="section")
        if paths.ZUV_SETTINGS is None:
            yield Label(t("ZUV not found: this build is not running inside a ZUV bundle, so the update toggle "
                          "has nothing to control. Run the bundled .zuv.py to manage updates."), classes="hint")
        else:
            with Horizontal(classes="row"):
                yield Switch(value=self.app.settings.check_for_updates, id="check_for_updates")
                yield Label(t("Check for updates at launch"))
            yield Label(t("When off, ZUV will not prompt for updates on startup. "
                          "Toggle on and restart the app to check for a new release."), classes="hint")
        yield from super().compose()  # Game detection is the last section: its status line follows
        yield Label("", id="game-status", classes="hint")

    def on_mount(self):
        self._show_dsx_state()
        self._show_game()
        self.set_interval(1.0, self._show_game)

    def _show_game(self):
        self.query_one("#game-status", Label).update(self.app.session.game_status())

    def _show_dsx_state(self):
        self.query_one("#controller-hid-section").display = not self.app.settings.use_dsx
        self.query_one("#dsx-controller-note").display = self.app.settings.use_dsx

    async def on_show(self):
        if not self.app.settings.use_dsx:
            await self._rescan()

    def _radio_buttons(self):
        attached = self.app.session.attached_serial()
        lock = self.app.settings.controller_lock_serial
        buttons = [RadioButton(t("Auto (first found)"), id="ctrl-auto", value=lock == "")]
        for i, d in enumerate(self._devices):  # ids by index: a serial can hold ':', which an id can't
            serial, transport = d.get("serial_number") or "", "BT" if is_bluetooth(d) else "USB"
            if serial:
                mark = f"  < {t('attached now')}" if serial == attached else ""
                buttons.append(RadioButton(f"\\[{transport}] {serial}{mark}", id=f"ctrl-{i}",
                                           value=serial == lock))
            else:
                buttons.append(RadioButton(f"\\[{transport}] {t('(no serial - not selectable)')}", disabled=True))
        return buttons

    async def _rescan(self):
        self._devices = await asyncio.to_thread(find_controllers)  # HID I/O would freeze the event loop
        radio = self.query_one("#controller-radio", RadioSet)
        await radio.remove_children()  # before mount(), or the ids collide
        await radio.mount_all(self._radio_buttons())

    async def on_radio_set_changed(self, event: RadioSet.Changed):
        pressed = event.pressed
        for rb in event.radio_set.query(RadioButton):  # clear stale checks left by the remount
            if rb is not pressed and rb.value:
                rb.value = False
        if pressed is None or not (pressed.id or "").startswith("ctrl-"):
            return
        index = pressed.id.removeprefix("ctrl-")
        serial = "" if index == "auto" else self._devices[int(index)]["serial_number"]
        self.app.session.lock_controller(serial, self._devices)
        await self._rescan()

    async def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "controller-rescan":
            await self._rescan()

    def on_switch_changed(self, event: Switch.Changed):
        super().on_switch_changed(event)
        if event.switch.id == "use_dsx":
            self._show_dsx_state()


class ProfilesTab(Vertical):
    def compose(self) -> ComposeResult:
        yield ListView(id="profile-list")
        with Horizontal(classes="buttons"):
            yield Button(t("Load"), id="profile-load", variant="primary")
            yield Button(t("Rename"), id="profile-rename")
            yield Button(t("Delete"), id="profile-delete", variant="error")
        with Horizontal(classes="buttons"):
            yield Input(placeholder=t("Name (for Save or Rename)"), id="profile-name")
            yield Button(t("Save profile"), id="profile-save", variant="success")
        yield Static(t("The Default profile resets on every launch to pick up new features and tuning. System tab "
                       "settings are preserved. Save a named profile to keep your own tuning."), classes="warn")
        yield Label(t("Share profile"), classes="section")
        with Horizontal(classes="buttons"):
            yield Input(placeholder="FHDS:...", id="share-code")
            yield Button(t("Export & Copy"), id="share-export")
            yield Button(t("Import"), id="share-import", variant="success")
        yield Static(t("File: {path}").format(path=preferences.PATH), classes="hint")

    def on_mount(self):
        self.refresh_list()

    def refresh_list(self):
        store = profiles.load_profiles()
        lv = self.query_one("#profile-list", ListView)
        lv.clear()
        names = profiles.list_profile_names(store)
        for name in names:
            label = f"{name}  [dim]({t('active')})[/]" if name == store["active"] else name
            lv.append(ListItem(Static(label, markup=True), name=name))
        if store["active"] in names:  # keep a selection, so Rename/Delete/Export work right after a change
            lv.index = names.index(store["active"])
        self.app.refresh_profile()

    def _selected(self):
        item = self.query_one("#profile-list", ListView).highlighted_child
        if not (item and item.name):
            self.app.notify(t("No profile selected."), severity="warning", timeout=4)
            return ""
        return item.name

    def _input(self, box_id):
        return self.query_one(f"#{box_id}", Input)

    def _save(self):
        if profiles.save_profile(self._input("profile-name").value, self.app.settings):
            self._input("profile-name").value = ""
            self.refresh_list()

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "profile-name":
            self._save()

    def on_button_pressed(self, event: Button.Pressed):
        action = {"profile-save": self._save, "profile-load": self._load, "profile-delete": self._delete,
                  "profile-rename": self._rename, "share-export": self._export, "share-import": self._import}
        action.get(event.button.id, lambda: None)()

    def _load(self):
        name = self._selected()
        if name and profiles.apply_profile(name, self.app.settings):
            self.app.reload_widgets()
            self.refresh_list()

    def _delete(self):
        name = self._selected()
        if name and profiles.delete_profile(name):
            self.refresh_list()

    def _rename(self):
        old = self._selected()
        if old and profiles.rename_profile(old, self._input("profile-name").value):
            self._input("profile-name").value = ""
            self.refresh_list()

    def _notify(self, msg, severity="information"):
        self.app.notify(msg, title=t("Share profile"), severity=severity, timeout=4)

    def _export(self):
        name = self._selected()
        if not name:
            return
        code = profiles.export_profile(name)
        if not code:
            self._notify(t("Export failed."), "warning")
            return
        self._input("share-code").value = code
        self.app.copy_to_clipboard(code)
        self._notify(t("Copied {name} to clipboard.").format(name=name))
        log.info("Exported profile %s (%d chars)", name, len(code))

    def _import(self):
        code = self._input("share-code").value.strip()
        final = profiles.import_profile(code) if code else ""
        if not final:
            self._notify(t("Invalid share code.") if code else t("Paste a code first."), "warning")
            return
        self._input("share-code").value = ""
        self.refresh_list()
        self._notify(t("Imported as {name}.").format(name=final))
        log.info("Imported profile as %s", final)


class LangTab(VerticalScroll):
    def compose(self) -> ComposeResult:
        yield ListView(id="lang-list")
        yield Label(t("Restart the app to apply your choice."), id="lang-note", classes="hint")

    def on_mount(self):
        self._refresh()

    def _refresh(self):
        lv = self.query_one("#lang-list", ListView)
        lv.clear()
        for code, name in available():
            mark = f"  [dim]({t('active')})[/]" if code == self.app.settings.language else ""
            lv.append(ListItem(Static(f"{name}{mark}", markup=True), name=code))

    def on_list_view_selected(self, event: ListView.Selected):
        if self.app.session.set("language", event.item.name):
            self._refresh()
            self.query_one("#lang-note", Label).update(t("Restart the app to apply the new language."))


class LogsTab(Vertical):
    LEVELS = ("WARNING", "INFO", "DEBUG")

    def compose(self) -> ComposeResult:
        with Horizontal(classes="toolbar"):
            yield Label(t("Level"), classes="caption")
            yield Static("info", id="log-level", classes="tb-action")
            yield Static(t("resume"), id="log-pause", classes="tb-action -active")  # paused until asked for
            yield Static(t("clear"), id="log-clear", classes="tb-action")
        yield Log(id="logs", highlight=False, max_lines=2000, auto_scroll=True)
        yield Label(t("Paused: only warnings and errors are kept. Press resume to see everything."),
                    id="log-paused", classes="hint")

    paused = True  # paused: only warnings and errors are kept

    def write(self, msg, level):
        if not self.paused or level >= logging.WARNING:
            self.query_one("#logs", Log).write_line(msg)

    def on_click(self, event):
        clicked = getattr(event.widget, "id", None)
        logs = self.query_one("#logs", Log)
        if clicked == "log-level":
            level = self.LEVELS[(self.LEVELS.index(logging.getLevelName(logging.getLogger().level)) + 1) % 3]
            logging.getLogger().setLevel(level)
            self.query_one("#log-level", Static).update(level.lower())
            log.info("Log level: %s", level)
        elif clicked == "log-pause":
            self.paused = not self.paused
            pause = self.query_one("#log-pause", Static)
            pause.update(t("resume") if self.paused else t("pause"))
            pause.set_class(self.paused, "-active")
            self.query_one("#log-paused", Label).display = self.paused
        elif clicked == "log-clear":
            logs.clear()
