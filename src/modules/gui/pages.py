"""One class per sidebar entry. Setting controls come from app.toggle/number/text_box, which save and reload them."""
import html
import logging
import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QRadioButton, QScrollArea, QVBoxLayout, QWidget)

from lang import available, t
from modules.config import paths, preferences, profiles
from modules.config.schema import SETTING_SECTIONS, SYSTEM_SECTIONS, TRIGGER_CONTROLS, TYPED_ONLY
from modules.dualsense import find_controllers, is_bluetooth

from . import widgets as W

log = logging.getLogger("fhds")


class Page(QScrollArea):
    """Scrollable column of cards."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.settings = app.settings
        self.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("scrollBody")
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(28, 4, 28, 28)
        self.column.setSpacing(16)
        self.setWidget(body)

    def add_sections(self, sections):
        for title, fields in sections:
            card = W.Card(t(title))
            for attr, text, lo, hi, hint in fields:
                value = getattr(self.settings, attr, None)
                if value is None:
                    continue
                hint = t(hint) if hint else ""
                if isinstance(value, bool):
                    card.row(t(text), self.app.toggle(attr), hint=hint)
                elif lo is None:
                    card.row(t(text), self.app.text_box(attr), hint=hint)
                elif attr in TYPED_ONLY:
                    card.row(t(text), self.app.number(attr, lo, hi)[1], hint=hint)
                else:
                    card.row(t(text), *self.app.number(attr, lo, hi), hint=hint)
            self.column.addWidget(card)


class ControlsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        row = QHBoxLayout()
        row.setSpacing(16)
        for title, toggles in TRIGGER_CONTROLS:
            card = W.Card(t(title), label_width=0)
            for attr, text in toggles:
                card.row(t(text), app.toggle(attr, haptic=True))
            row.addWidget(card, 1, Qt.AlignTop)
        self.column.addLayout(row)
        self.column.addStretch()


class ProfilesPage(Page):
    def __init__(self, app):
        super().__init__(app)
        top = self.top = QBoxLayout(QBoxLayout.LeftToRight)
        top.setSpacing(16)

        saved = W.Card(t("Saved profiles"))
        self.list = QListWidget()
        self.list.setMinimumHeight(200)
        saved.box.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        for text, slot, kind in ((t("Load"), self.load, "primary"), (t("Rename"), self.rename, None),
                                 (t("Delete"), self.delete, "danger")):
            buttons.addWidget(W.button(text, slot, kind))
        saved.box.addLayout(buttons)
        top.addWidget(saved, 3)

        new = W.Card(t("Save current settings"))
        self.name = QLineEdit(placeholderText=t("New profile name"))
        self.name.returnPressed.connect(self.save)
        new.box.addWidget(self.name)
        new.box.addWidget(W.button(t("Save profile"), self.save, "primary"))
        new.box.addWidget(W.label(t("The Default profile resets on every launch to pick up new features and tuning. "
                                    "System tab settings are preserved. Save a named profile to keep your own tuning."),
                                  "warn", wrap=True))
        path = str(preferences.PATH).replace(os.sep, os.sep + chr(0x200B))  # zero-width space: the path may wrap
        new.box.addWidget(W.label(t("File: {path}").format(path=path), "hint", wrap=True))
        new.box.addStretch()
        top.addWidget(new, 2)
        self.column.addLayout(top)

        share = W.Card(t("Share profile"))
        share.box.addWidget(W.label(t("Export the selected profile as a short code (copied to your clipboard), "
                                      "or paste a code below and import it."), "hint", wrap=True))
        self.code = QLineEdit(placeholderText="FHDS:...")
        share.box.addWidget(self.code)
        buttons = QHBoxLayout()
        buttons.addWidget(W.button(t("Export & Copy"), self.export, "primary"))
        buttons.addWidget(W.button(t("Import"), self.import_code))
        buttons.addStretch()
        share.box.addLayout(buttons)
        self.column.addWidget(share)
        self.column.addStretch()
        self.refresh()

    def resizeEvent(self, event):  # side by side when wide, stacked when narrow
        self.top.setDirection(QBoxLayout.LeftToRight if event.size().width() >= 760 else QBoxLayout.TopToBottom)
        super().resizeEvent(event)

    def refresh(self):
        store = profiles.load_profiles()
        active = store.get("active", "")
        self.list.clear()
        for name in profiles.list_profile_names(store):
            item = QListWidgetItem(f"{name}   ({t('active')})" if name == active else name)
            item.setData(Qt.UserRole, name)
            self.list.addItem(item)
            if name == active:
                self.list.setCurrentItem(item)
        self.app.refresh_profile()

    def selected(self):
        item = self.list.currentItem()
        if item is None:
            log.warning("No profile selected.")
            return ""
        return item.data(Qt.UserRole)

    def save(self):
        name = self.name.text().strip()
        if not name:
            log.warning("Profile name is empty.")
            return
        final = profiles.save_profile(name, self.settings)
        self.name.clear()
        self.refresh()
        log.info("Saved profile: %s%s", final, " (renamed, name taken)" if final != name else "")

    def load(self):
        name = self.selected()
        if name and profiles.apply_profile(name, self.settings):
            self.app.reload_widgets()
            self.refresh()
            log.info("Loaded profile: %s", name)

    def delete(self):
        name = self.selected()
        if name == preferences.DEFAULT_PROFILE_NAME:
            log.warning("Default profile cannot be deleted.")
        elif name and profiles.delete_profile(name):
            self.refresh()
            log.info("Deleted profile: %s", name)

    def rename(self):
        old, new = self.selected(), self.name.text().strip()
        if not old:
            return
        if old == preferences.DEFAULT_PROFILE_NAME:
            log.warning("Default profile cannot be renamed.")
        elif not new:
            log.warning("Type the new name in the name field first.")
        elif final := profiles.rename_profile(old, new):
            self.name.clear()
            self.refresh()
            log.info("Renamed profile: %s -> %s%s", old, final, " (name taken)" if final != new else "")
        else:
            log.warning("Rename failed.")

    def export(self):
        item = self.list.currentItem()
        if item is None:
            self.app.toast(t("No profile selected."))
            return
        name = item.data(Qt.UserRole)
        code = profiles.export_profile(name)
        if not code:
            self.app.toast(t("Export failed."))
            return
        self.code.setText(code)
        self.app.qt.clipboard().setText(code)
        self.app.toast(t("Copied {name} to clipboard.").format(name=name))
        log.info("Exported profile %s (%d chars)", name, len(code))

    def import_code(self):
        code = self.code.text().strip()
        if not code:
            self.app.toast(t("Paste a code first."))
            return
        final = profiles.import_profile(code)
        if not final:
            self.app.toast(t("Invalid share code."))
            return
        self.code.clear()
        self.refresh()
        self.app.toast(t("Imported as {name}.").format(name=final))
        log.info("Imported profile as %s", final)


class SettingsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.add_sections(SETTING_SECTIONS)
        self.reset_btn = W.button(t("Reset to defaults"), self.reset, "danger")
        self.reset_armed = False
        self.column.addWidget(self.reset_btn)
        self.column.addStretch()

    def reset(self):
        self.reset_armed = not self.reset_armed  # the first click only arms it
        self.reset_btn.setText(t("Click again to confirm reset") if self.reset_armed else t("Reset to defaults"))
        if self.reset_armed:
            return
        preferences.reset(self.settings)
        self.app.reload_widgets()
        log.info("Settings reset to defaults.")


class SystemPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.devices = []
        self.controller = W.Card(t("Controller"))
        self.controller.box.addWidget(W.label(t("Lock the app to a specific DualSense, or let it pick the first one."),
                                              "hint", wrap=True))
        self.radios = QVBoxLayout()
        self.radio_group = QButtonGroup(self)
        self.controller.box.addLayout(self.radios)
        rescan = W.button(t("Rescan"), self.scan)
        self.controller.box.addWidget(rescan, 0, Qt.AlignLeft)
        self.dsx_note = W.label(t("DSX is active - controller managed by DSX. "
                                  "Disable DSX to select a controller here."), "hint", wrap=True)
        self.column.addWidget(self.controller)
        self.column.addWidget(self.dsx_note)

        updates = W.Card(t("Updates"))
        if paths.ZUV_SETTINGS is None:
            updates.box.addWidget(W.label(t("ZUV not found: this build is not running inside a ZUV bundle, so the "
                                            "update toggle has nothing to control. Run the bundled .zuv.py to "
                                            "manage updates."), "hint", wrap=True))
        else:
            updates.row(t("Check for updates at launch"), app.toggle("check_for_updates"),
                        hint=t("When off, ZUV will not prompt for updates on startup. "
                               "Toggle on and restart the app to check for a new release."))
        self.column.addWidget(updates)
        self.add_sections(SYSTEM_SECTIONS)
        self.column.addStretch()

        app.changed.connect(self.on_changed)
        self.on_changed("use_dsx")
        self.scan()

    def on_changed(self, attr):
        if attr in ("use_dsx", ""):  # DSX owns the controller: nothing to pick here
            self.controller.setVisible(not self.settings.use_dsx)
            self.dsx_note.setVisible(self.settings.use_dsx)
        if attr in ("controller_lock_serial", ""):
            self.show_devices(self.devices)

    def scan(self):
        def work():
            try:
                devices = find_controllers()
            except Exception:
                log.exception("controller enumeration failed")
                devices = []
            self.app.call.emit(lambda: self.show_devices(devices))
        threading.Thread(target=work, daemon=True).start()

    def show_devices(self, devices):
        self.devices = devices
        for radio in self.radio_group.buttons():
            self.radio_group.removeButton(radio)
            radio.deleteLater()
        attached = self.app.session.attached_serial()
        entries = [("", t("Auto (first found)"))]
        for d in devices:
            serial, transport = d.get("serial_number") or "", "BT" if is_bluetooth(d) else "USB"
            mark = f"   ← {t('attached now')}" if serial and serial == attached else ""
            entries.append((serial or None, f"[{transport}] {serial or t('(no serial - not selectable)')}{mark}"))
        for serial, text in entries:
            radio = QRadioButton(text)
            radio.setEnabled(serial is not None)
            radio.setChecked(serial == (self.settings.controller_lock_serial or ""))
            radio.clicked.connect(lambda _=False, s=serial: self.lock(s))  # clicks only, not setChecked
            self.radio_group.addButton(radio)
            self.radios.addWidget(radio)

    def lock(self, serial):
        self.app.session.lock_controller(serial, self.devices)
        self.scan()


class LanguagePage(Page):
    def __init__(self, app):
        super().__init__(app)
        card = W.Card(t("Available languages"))
        self.list = QListWidget()
        self.list.setMinimumHeight(320)
        card.box.addWidget(self.list)
        self.note = W.label("", "warn", wrap=True)
        card.box.addWidget(self.note)
        self.column.addWidget(card)
        self.column.addStretch()
        self.refresh()
        self.list.itemClicked.connect(self.pick)

    def refresh(self):
        self.list.clear()
        for code, name in available():
            active = code == self.settings.language
            item = QListWidgetItem(f"{name}   ({t('active')})" if active else name)
            item.setData(Qt.UserRole, code)
            self.list.addItem(item)
            if active:
                self.list.setCurrentItem(item)

    def pick(self, item):
        code = item.data(Qt.UserRole)
        if code == self.settings.language:
            return
        self.app.set("language", code)
        self.refresh()
        self.note.setText(t("Restart the app to apply the new language."))


LEVEL_COLORS = {"DEBUG": W.FAINT, "INFO": "#d4d4d8", "WARNING": W.YELLOW, "ERROR": W.RED, "CRITICAL": W.RED}


class LogsPage(QWidget):
    def __init__(self, app):
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 4, 28, 28)
        col.setSpacing(12)
        bar = QHBoxLayout()
        bar.addWidget(W.label(t("Level"), "hint"))
        self.levels = QButtonGroup(self)  # exclusive: one level checked
        for name in ("WARNING", "INFO", "DEBUG"):
            btn = W.button(name.lower(), lambda _=False, n=name: self.set_level(n))
            btn.setCheckable(True)
            btn.setChecked(name == "INFO")
            self.levels.addButton(btn)
            bar.addWidget(btn)
        bar.addSpacing(12)
        self.pause_btn = W.button(t("pause"), self.toggle_pause)
        self.pause_btn.setCheckable(True)
        bar.addWidget(self.pause_btn)
        bar.addWidget(W.button(t("clear"), lambda: self.view.clear()))
        bar.addStretch()
        col.addLayout(bar)
        self.view = QPlainTextEdit(readOnly=True)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.view.setMaximumBlockCount(2000)  # Qt drops the oldest lines
        col.addWidget(self.view, 1)

    @staticmethod
    def set_level(name):
        logging.getLogger().setLevel(name)
        log.info("Log level: %s", name)

    def toggle_pause(self):
        self.pause_btn.setText(t("resume") if self.pause_btn.isChecked() else t("pause"))

    def write(self, level, msg):
        bar = self.view.verticalScrollBar()
        keep = bar.value()
        text = html.escape(msg).replace("\n", "<br>")  # tracebacks keep their lines and indents (white-space:pre)
        self.view.appendHtml(f'<span style="white-space:pre; color:{LEVEL_COLORS.get(level, W.TEXT)}">{text}</span>')
        bar.setValue(keep if self.pause_btn.isChecked() else bar.maximum())


# sidebar entry, subtitle, page
NAV = [
    ("Controls", "Toggle individual trigger effects. Changes save instantly.", ControlsPage),
    ("Profiles", "Save and switch named snapshots of your settings.", ProfilesPage),
    ("Settings", "All changes save instantly.", SettingsPage),
    ("System", "Controller, updates, and app-level options.", SystemPage),
    ("Language", "Restart the app to apply your choice.", LanguagePage),
    ("Logs", "Live application output. Increase verbosity for debugging.", LogsPage),
]
