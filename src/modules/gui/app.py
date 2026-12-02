"""Qt window: sidebar + pages. The backend is a Session; worker threads reach widgets only through `call`."""
import html
import logging
import logging.handlers
import queue
import signal
import sys

from PySide6.QtCore import QEvent, QLocale, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QBoxLayout, QButtonGroup, QDoubleSpinBox, QHBoxLayout,
                               QLineEdit, QMainWindow, QMenu, QSizePolicy, QSlider, QSpinBox, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from lang import set_language, t
from modules.config import paths, preferences, profiles
from modules.config.schema import TYPED_ONLY
from modules.session import CHANGELOG_URL, SPONSOR_URL, Session

from . import pages as P
from . import widgets as W

log = logging.getLogger("fhds")
STATUS_COLORS = {"blue": W.BLUE, "green": W.GREEN, "red": W.RED}


class _NoStrayWheel(QObject):
    """Scrolling a page must not change the slider or box that happens to be under the mouse."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and isinstance(obj, (QSlider, QAbstractSpinBox)) and not obj.hasFocus():
            event.ignore()
            return True
        return False


class TriggerGUI(QMainWindow):
    call = Signal(object)  # emit(fn) from any thread: fn runs on the GUI thread
    changed = Signal(str)  # a setting changed (attr name; "" = all of them, after a profile load or reset)

    def __init__(self, settings):
        self.qt = QApplication.instance() or QApplication(sys.argv)
        QLocale.setDefault(QLocale.c())  # 0.5, not 0,5 (like the logs and the file); before any widget exists
        super().__init__()
        self.settings = settings
        set_language(settings.language)
        self.session = Session(settings, on_exit=lambda: self.call.emit(self.close))
        self._loading = False  # reload_widgets is moving widgets: don't save or buzz
        self._loaders = []
        self._logs = queue.SimpleQueue()
        self.call.connect(lambda fn: fn())

        self.qt.setStyle("Fusion")
        self.qt.styleHints().setColorScheme(Qt.ColorScheme.Dark)  # dark title bar on Windows 11
        self.qt.setStyleSheet(W.STYLE)
        self._wheel_filter = _NoStrayWheel()
        self.qt.installEventFilter(self._wheel_filter)
        icon = QIcon(str(paths.ICON_ICO if sys.platform == "win32" and paths.ICON_ICO.exists() else paths.ICON_PNG))
        self.qt.setWindowIcon(icon)
        self.setWindowTitle("FH DualSense")
        # 1040x700, or the screen's free space minus the frame on small or scaled screens (1366x768, 150%+)
        self.resize(QSize(1040, 700).boundedTo(self.screen().availableGeometry().size() - QSize(16, 48)))
        self.setMinimumSize(760, 480)
        self._build()
        self._tray = self._make_tray(icon)
        handler = logging.handlers.QueueHandler(self._logs)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
        logging.getLogger().handlers[:] = [handler]
        logging.getLogger().setLevel(logging.INFO)

    # MARK: layout

    def _build(self):
        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_sidebar())

        content = QWidget()
        content.setObjectName("content")
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(28, 24, 28, 16)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = W.label("", "title")
        self.subtitle = W.label("", "subtitle", wrap=True)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        header.addLayout(titles, 1)
        self.profile_pill = W.label("", "pill")
        self.status_pill = W.label("", "pill")
        self.status_pill.setMaximumWidth(480)
        self.status_pill.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)  # never cut off; the title gives way
        self.pills = QBoxLayout(QBoxLayout.LeftToRight)  # side by side; stacked when the window is narrow
        self.pills.setSpacing(8)
        self.pills.addWidget(self.profile_pill, 0, Qt.AlignRight | Qt.AlignTop)
        self.pills.addWidget(self.status_pill, 0, Qt.AlignRight | Qt.AlignTop)
        self.pills.addStretch()  # keeps the pills at the top of the header
        header.addLayout(self.pills)
        col.addLayout(header)
        self.stack = QStackedWidget()
        col.addWidget(self.stack, 1)
        row.addWidget(content, 1)
        self.setCentralWidget(root)

        # Pages are built when first opened: 8 MB less RAM if only Controls is used (measured: 60 vs 68 MB).
        # Logs is built now, so records have somewhere to go.
        self.pages = {"Logs": P.LogsPage(self)}
        self.stack.addWidget(self.pages["Logs"])
        self._nav.button(0).click()
        self.refresh_status()
        self.refresh_profile()

    def _build_sidebar(self):
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(210)
        col = QVBoxLayout(side)
        col.setContentsMargins(12, 20, 12, 16)
        col.setSpacing(4)
        brand = QHBoxLayout()
        brand.setContentsMargins(12, 0, 0, 16)
        brand.setSpacing(10)
        logo = W.label("")
        reader = QImageReader(str(paths.ICON_PNG))
        reader.setScaledSize(QSize(56, 56))  # decode small: the PNG is 1024 px (4 MB decoded)
        pixmap = QPixmap.fromImage(reader.read())
        pixmap.setDevicePixelRatio(2)  # 28 px on screen, sharp up to 200 % scaling
        logo.setPixmap(pixmap)
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(W.label("FH DualSense", "brand"))
        names.addWidget(W.label(f"v{preferences.version() or '?'}", "faint"))
        brand.addLayout(names, 1)
        col.addLayout(brand)
        self._nav = QButtonGroup(self)
        for i, (key, sub, _cls) in enumerate(P.NAV):
            btn = W.button(t(key), lambda _=False, k=key, s=sub: self.show_page(k, s))
            btn.setObjectName("nav")
            btn.setCheckable(True)
            self._nav.addButton(btn, i)
            col.addWidget(btn)
        col.addStretch()
        col.addWidget(W.button(f"♥  {t('Sponsor')}", lambda: self.open_url(SPONSOR_URL), "sponsor"))
        col.addWidget(W.button(t("Changelog"), lambda: self.open_url(CHANGELOG_URL), "link"))
        return side

    def show_page(self, key, subtitle):
        index, cls = next((i, cls) for i, (k, _s, cls) in enumerate(P.NAV) if k == key)
        if key not in self.pages:
            self.pages[key] = cls(self)
            self.stack.addWidget(self.pages[key])
        self._nav.button(index).setChecked(True)
        self.stack.setCurrentWidget(self.pages[key])
        self.title.setText(t(key))
        self.subtitle.setText(t(subtitle))

    # MARK: setting widgets - pages build their controls here, so saving and reloading live in one place

    def set(self, attr, value, haptic=False):
        if self._loading:
            return
        if self.session.set(attr, value):
            self.changed.emit(attr)
        if haptic:
            self.session.haptic(value)

    def toggle(self, attr, haptic=False):
        w = W.Toggle(bool(getattr(self.settings, attr)))
        w.toggled.connect(lambda v: self.set(attr, v, haptic))
        self._loaders.append(lambda: w.setChecked(bool(getattr(self.settings, attr))))
        return w

    def text_box(self, attr):
        w = QLineEdit(str(getattr(self.settings, attr)))
        w.setFixedWidth(W.FIELD_W)
        w.editingFinished.connect(lambda: self.set(attr, w.text().strip()))
        self._loaders.append(lambda: w.setText(str(getattr(self.settings, attr))))
        return w

    def number(self, attr, lo, hi):
        """Slider + typed box, kept in sync. The box clamps to [lo, hi] and commits on Enter/focus-out."""
        is_int = isinstance(getattr(self.settings, attr), int)
        scale = 1 if is_int else 100
        spin = QSpinBox() if is_int else QDoubleSpinBox()
        if not is_int:
            spin.setDecimals(2 if hi <= 100 else 1)  # 0.1 s intervals and 0.93 ratios, but no 1500.00 ms
        spin.setRange(lo, hi)
        spin.setKeyboardTracking(False)
        spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        if attr in TYPED_ONLY:  # sits in the text-box column: same width and alignment
            spin.setFixedWidth(W.FIELD_W)
        else:
            spin.setAlignment(Qt.AlignRight)
            spin.setFixedWidth(76)
        slider = QSlider(Qt.Horizontal)
        slider.setRange(round(lo * scale), round(hi * scale))
        slider.setMinimumWidth(80)

        def from_spin(v):
            slider.blockSignals(True)
            slider.setValue(round(v * scale))
            slider.blockSignals(False)
            self.set(attr, v)

        def load():
            spin.setValue(getattr(self.settings, attr))

        slider.valueChanged.connect(lambda v: spin.setValue(v if is_int else v / scale))
        spin.valueChanged.connect(from_spin)
        self._loading = True
        load()
        self._loading = False
        self._loaders.append(load)
        return slider, spin

    def reload_widgets(self):
        """After a profile load or reset: show the new values without saving them again."""
        self._loading = True
        try:
            for load in self._loaders:
                load()
        finally:
            self._loading = False
        self.changed.emit("")

    # MARK: status / profile pills

    def refresh_status(self):
        color, text = self.session.status()
        self.status_pill.setWordWrap(bool(self.session.error))  # only a long error wraps; "waiting" stays one line
        self.status_pill.setText(f'<span style="color:{STATUS_COLORS[color]}">●</span>&nbsp; DualSense &nbsp;'
                                 f'<span style="color:{W.MUTED}">{html.escape(text)}</span>')

    def refresh_profile(self):
        active = profiles.load_profiles().get("active") or t("(none)")
        self.profile_pill.setText(f'<span style="color:{W.MUTED}">{t("Profile")}</span>&nbsp; {html.escape(active)}')

    def toast(self, text, ms=2500):
        lbl = W.label(text, "toast")
        lbl.setParent(self.centralWidget())
        lbl.adjustSize()
        lbl.move((self.centralWidget().width() - lbl.width()) // 2, 20)
        lbl.show()
        QTimer.singleShot(ms, lbl.deleteLater)

    @staticmethod
    def open_url(url):
        QDesktopServices.openUrl(QUrl(url))

    # MARK: tray: minimizing hides the window to the tray

    def _make_tray(self, icon):
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("FH DualSense")
        self._tray_menu = QMenu()  # kept on self: a menu without an owner gets garbage-collected
        self._fill_tray_menu()
        tray.setContextMenu(self._tray_menu)
        tray.activated.connect(lambda reason: reason == QSystemTrayIcon.Trigger and self.show_window())
        return tray

    def _fill_tray_menu(self):
        self._tray_menu.clear()
        self._tray_menu.addAction(t("Show"), self.show_window)
        self._tray_menu.addAction(t("Quit"), self.close)

    def relabel(self):
        """After a language change: rebuild the window in the new language, back on the same page."""
        page = self._nav.checkedId()
        self._nav.deleteLater()  # parented to the window, so _build's new group doesn't replace it
        self._loaders.clear()  # their widgets go with the old pages
        self._build()
        self._nav.button(page).click()
        self._fill_tray_menu()

    def resizeEvent(self, event):
        self.pills.setDirection(QBoxLayout.LeftToRight if event.size().width() >= 860 else QBoxLayout.TopToBottom)
        super().resizeEvent(event)

    def changeEvent(self, event):
        if (event.type() == QEvent.WindowStateChange and self.isMinimized()
                and QSystemTrayIcon.isSystemTrayAvailable()):
            self._tray.show()
            QTimer.singleShot(0, self.hide)
        super().changeEvent(event)

    def show_window(self):
        self._tray.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # MARK: lifecycle

    def run(self):
        # Ctrl+C in the terminal: close like the window's X. Python runs the handler at its next bytecode (the 100 ms
        # log timer guarantees one); the default handler would raise inside a Qt callback, where Qt swallows it.
        signal.signal(signal.SIGINT, lambda *_: self.close())
        self.show()
        QTimer.singleShot(0, self.session.start)
        self._timers = [QTimer(self, interval=ms, timeout=fn) for ms, fn in
                        ((1000, self.refresh_status), (100, self._drain_logs))]
        for timer in self._timers:
            timer.start()
        try:
            self.qt.exec()
        finally:
            self.session.stop()

    def closeEvent(self, event):
        self._tray.hide()
        logging.getLogger().handlers.clear()
        self.session.stop()
        super().closeEvent(event)
        self.qt.quit()  # also when closed from the tray while hidden

    def _drain_logs(self):
        logs = self.pages["Logs"]
        for _ in range(200):
            try:
                record = self._logs.get_nowait()
            except queue.Empty:
                return
            logs.write(record.levelname, record.getMessage())
