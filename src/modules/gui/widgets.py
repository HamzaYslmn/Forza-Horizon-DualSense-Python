"""The look (one style sheet) and the few building blocks every page uses."""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout

ACCENT = "#6d5efc"
GREEN, YELLOW, RED, BLUE, PINK = "#3ccf7a", "#f5b83d", "#f2545b", "#3b9cff", "#ff4f9a"
TEXT, MUTED, FAINT = "#ececf1", "#9a9ba3", "#6b6c74"
FIELD_W = 170  # every text box / typed number on the right of a row: one width, so the column lines up

STYLE = f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter", "Cantarell", sans-serif;
     font-size: 10pt; color: {TEXT}; }}
#content, QScrollArea, #scrollBody {{ background: #16171a; border: none; }}
#sidebar {{ background: #0f1012; border-right: 1px solid #24252a; }}
#brand {{ font-size: 12pt; font-weight: 700; }}
#nav {{ text-align: left; padding: 9px 14px 9px 11px; border: none; border-left: 3px solid transparent;
        border-radius: 8px; color: {MUTED};
        background: transparent; font-weight: 500; }}
#nav:hover {{ background: #1c1d21; color: {TEXT}; }}
#nav:checked {{ background: rgba(109, 94, 252, 0.16); border-left-color: {ACCENT}; color: {TEXT}; }}
#title {{ font-size: 18pt; font-weight: 700; }}
#subtitle, #hint {{ color: {MUTED}; }}
#hint {{ font-size: 9pt; }}
#warn {{ color: {YELLOW}; font-size: 9pt; }}
#faint {{ color: {FAINT}; font-size: 9pt; }}
#card {{ background: #1d1e22; border: 1px solid #2a2b31; border-radius: 12px; }}
#h2 {{ font-size: 11pt; font-weight: 600; }}
#divider {{ background: #26272c; max-height: 1px; min-height: 1px; border: none; }}
#pill {{ background: #1f2024; border: 1px solid #2a2b31; border-radius: 13px; padding: 4px 12px;
         font-size: 9pt; font-weight: 600; }}
#toast {{ background: {ACCENT}; color: white; border-radius: 10px; padding: 10px 18px; font-weight: 600; }}
QPushButton {{ background: #26272c; border: 1px solid #2f3036; border-radius: 8px; padding: 7px 16px; }}
QPushButton:hover {{ background: #2e2f35; }}
QPushButton:pressed {{ background: #34353c; }}
QPushButton:checked {{ background: rgba(109, 94, 252, 0.22); border-color: {ACCENT}; }}
QPushButton[kind="primary"] {{ background: {ACCENT}; border: none; color: white; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: #5b4de0; }}
QPushButton[kind="danger"] {{ background: transparent; border: 1px solid {RED}; color: {RED}; }}
QPushButton[kind="danger"]:hover {{ background: rgba(242, 84, 91, 0.12); }}
QPushButton[kind="sponsor"] {{ background: {PINK}; border: none; color: white; font-weight: 600; }}
QPushButton[kind="link"] {{ background: transparent; border: none; color: {FAINT}; padding: 4px; }}
QPushButton[kind="link"]:hover {{ color: {TEXT}; }}
QLineEdit, QAbstractSpinBox, QListWidget, QPlainTextEdit {{
    background: #121316; border: 1px solid #2a2b31; border-radius: 8px; padding: 6px 8px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QAbstractSpinBox:focus {{ border-color: {ACCENT}; }}
QListWidget {{ padding: 4px; outline: none; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 6px; }}
QListWidget::item:hover {{ background: #1f2024; }}
QListWidget::item:selected {{ background: {ACCENT}; color: white; }}
QPlainTextEdit {{ font-family: "Cascadia Mono", "Consolas", "Menlo", monospace; font-size: 9pt; }}
QSlider {{ min-height: 22px; }}
QSlider::groove:horizontal {{ height: 4px; background: #34353c; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
QRadioButton {{ padding: 4px; spacing: 8px; }}
QRadioButton::indicator {{ width: 10px; height: 10px; border-radius: 8px; border: 3px solid #4a4b52; }}
QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {ACCENT}; background: white; }}
QRadioButton:disabled {{ color: {FAINT}; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: #34353c; border-radius: 3px; min-height: 30px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: #44454d; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar::handle:horizontal {{ background: #34353c; border-radius: 3px; min-width: 30px; margin: 2px; }}
"""


class Toggle(QCheckBox):
    """iOS-style switch, painted directly (no images, no animation)."""

    def __init__(self, checked=False):
        super().__init__()
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return QSize(38, 22)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        track = QRectF(0, (self.height() - 20) / 2, 36, 20)
        p.setBrush(QColor(ACCENT if self.isChecked() else "#3a3b42"))
        p.drawRoundedRect(track, 10, 10)
        knob_x = track.right() - 18 if self.isChecked() else track.left() + 2
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(knob_x, track.top() + 2, 16, 16))


def label(text, name=None, wrap=False):
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    return lbl


def button(text, slot, kind=None):
    btn = QPushButton(text.replace("&", "&&"))  # a single & would mark a shortcut key
    btn.setCursor(Qt.PointingHandCursor)
    if kind:
        btn.setProperty("kind", kind)
    btn.clicked.connect(slot)
    return btn


class Card(QFrame):
    """Rounded panel with an optional title. `grid` holds rows: label | slider | value, or label | control."""

    def __init__(self, title="", label_width=200):
        super().__init__()
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(18, 16, 18, 16)
        self.box.setSpacing(10)
        if title:
            self.box.addWidget(label(title, "h2"))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(10)
        self.grid.setColumnStretch(1, 1)
        self.grid.setColumnMinimumWidth(0, label_width)  # same label column in every card: controls line up
        self.box.addLayout(self.grid)

    def row(self, text, control, value=None, hint=""):
        """Add a setting row; a hint goes under the label in smaller, muted text."""
        r = self.grid.rowCount()
        if r > 1 or self.grid.itemAtPosition(0, 0):  # a hairline between rows
            line = QFrame()
            line.setObjectName("divider")
            self.grid.addWidget(line, r, 0, 1, 3)
            r += 1
        cell = QVBoxLayout()
        cell.setSpacing(2)
        cell.addWidget(label(text, wrap=True))
        if hint:
            cell.addWidget(label(hint, "hint", wrap=True))
        if value is None:  # label + hint get the slider column too; the control sits on the right
            self.grid.addLayout(cell, r, 0, 1, 2)
            self.grid.addWidget(control, r, 2, Qt.AlignRight)
        else:
            self.grid.addLayout(cell, r, 0)
            self.grid.addWidget(control, r, 1)
            self.grid.addWidget(value, r, 2)
