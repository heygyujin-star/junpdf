"""Look of the program."""

from pathlib import Path

from .common import ACCENT, ACCENT_DARK, ACCENT_SOFT, GOLD, GOLD_PALE

ASSETS = Path(__file__).with_name("assets").as_posix()
COLORS = {"@accent": ACCENT, "@dark": ACCENT_DARK, "@soft": ACCENT_SOFT, "@gold": GOLD, "@pale": GOLD_PALE}

STYLE = """
* { font-family: "Malgun Gothic"; }
QMainWindow, QWidget#body { background: #ffffff; }
QWidget#tabsRow { background: #f3ecdc; border-bottom: 1px solid #e0d8c5; }
QWidget#mainRow { background: #fbf7ec; border-bottom: 1px solid #e0d8c5; }
QWidget#left, QWidget#side { background: #fbf7ec; }
QWidget#left { border-right: 1px solid #e0d8c5; }
QWidget#side { border-left: 1px solid #e0d8c5; }
QWidget#rail { background: #fbf7ec; border-left: 1px solid #e0d8c5; }
QScrollArea#viewer, QWidget#pages { background: #e8e1d0; border: none; }
QScrollArea#plain, QWidget#plainIn { background: transparent; border: none; }
QWidget#home, QWidget#homeIn { background: #ebe4d4; }

QToolButton { border: none; border-radius: 6px; padding: 5px; color: #25302c; background: transparent; }
QToolButton:hover { background: #edf3f1; }
QToolButton:pressed { background: #dfe9e5; }
QToolButton:checked { background: @soft; color: @dark; }
QToolButton:disabled { color: #aca492; }
QToolButton::menu-indicator { image: none; }
QToolButton#entry { text-align: left; padding: 7px 10px; }

QFrame#quick { background: #ffffff; border: 1px solid #ddd3bd; border-radius: 10px; }
QFrame#textBar { background: #ffffff; border: 1px solid #ddd3bd; border-radius: 10px; }
QFrame#textBar QPushButton { padding: 5px 11px; border-radius: 6px; }
QFrame#line { background: #e5ddca; border: none; }
QFrame#updateBar { background: #fffdf6; border: none; border-bottom: 1px solid #e3cf9f; }
QLabel#title { font-size: 12pt; font-weight: 700; color: #1b1f1d; }
QLabel#big { font-size: 18pt; font-weight: 700; color: #1b1f1d; }
QLabel#group { color: #6b6353; font-size: 9pt; font-weight: 600; padding: 8px 10px 2px 10px; }
QLabel#hint { color: #6b6353; }

QTabBar { background: transparent; border: none; qproperty-drawBase: 0; }
QTabBar::tab { background: transparent; color: #514b3f; padding: 8px 10px 8px 14px; margin: 4px 1px 0 1px;
               border-top-left-radius: 8px; border-top-right-radius: 8px; min-width: 110px; max-width: 230px; }
QTabBar::tab:first { min-width: 44px; }
QTabBar::tab:hover { background: #e9e1cd; }
QTabBar::tab:selected { background: #ffffff; color: #1b1f1d; font-weight: 600; }

QListWidget, QTreeWidget { background: transparent; border: none; outline: 0; }
QListWidget#recent { border: 1px solid #e0d8c5; border-radius: 10px; padding: 4px; }
QListWidget#recent::item { padding: 9px 8px; border-radius: 6px; color: #25302c; }
QListWidget#recent::item:hover, QTreeWidget::item:hover { background: #edf3f1; }
QListWidget#recent::item:selected { background: @soft; color: #1b1f1d; }
QTreeWidget::item { padding: 5px 2px; color: #25302c; }
QTreeWidget::item:selected { background: @soft; color: #1b1f1d; }
QListWidget#grid { background: #e8e1d0; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {
    padding: 4px 7px; border: 1px solid #cfc6b2; border-radius: 6px; background: #ffffff; color: #1b1f1d;
    selection-background-color: @accent; selection-color: #ffffff; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: @accent; }
QLineEdit#search { border-radius: 14px; padding: 5px 12px; background: #ffffff; }
QLineEdit#pageNo { padding: 3px 1px; }
QPushButton { padding: 6px 16px; border: 1px solid #cfc6b2; border-radius: 14px; background: #ffffff; color: #25302c; }
QPushButton:hover { background: #f0f5f3; }
QPushButton:default, QPushButton#primary { background: @accent; border-color: @accent; color: #ffffff; font-weight: 600; }
QPushButton:default:hover, QPushButton#primary:hover { background: @dark; }
QPushButton:disabled { background: #eee8d9; border-color: #e0d8c5; color: #a39b89; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-position: top right; width: 20px; border: none; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-position: bottom right; width: 20px; border: none; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("ASSETS/up.svg"); width: 11px; height: 11px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("ASSETS/down.svg"); width: 11px; height: 11px; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("ASSETS/down.svg"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: #ffffff; color: #1b1f1d; selection-background-color: @soft;
    selection-color: #1b1f1d; border: 1px solid #cfc6b2; outline: 0; }
QWidget#spine { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0a4038, stop:0.12 @dark, stop:0.9 @dark, stop:1 #0a4038); }
QLabel#spineName { color: @pale; font-weight: 700; }
QToolButton#leaf { text-align: left; padding: 6px 5px; background: #ffffff; border: 1px solid #e0d8c5; border-radius: 6px; }
QToolButton#leaf:hover { border-color: @accent; }
QToolButton#leaf:checked { background: @soft; border-color: @accent; font-weight: 600; }
QToolButton#leaf:disabled { background: #f7f2e6; }
QToolButton#chip { background: #ffffff; border: 1px solid #cfc6b2; padding: 4px 6px; }
QToolButton#chip:checked { background: @accent; border-color: @accent; color: #ffffff; }
QToolButton#saveBtn { background: @accent; color: #ffffff; padding: 5px 11px; font-weight: 600; }
QToolButton#saveBtn:hover { background: @dark; }
QToolButton#printBtn { background: #ffffff; color: @dark; border: 1px solid #cfc6b2; padding: 4px 11px; font-weight: 600; }
QToolButton#printBtn:hover { border-color: @accent; }
QFrame#lookCard { background: #fffdf6; border: 1px solid #e3cf9f; border-radius: 8px; }
QFrame#lookCard QPushButton { padding: 5px 8px; border-radius: 6px; }
QLabel#cardTitle { color: @dark; font-weight: 700; }
QLabel#badge { background: @pale; color: #5b4410; border-radius: 4px; padding: 1px 6px; font-size: 9pt; font-weight: 600; }
QLabel#small { color: #6b6353; font-size: 9pt; }
QFrame#leafCard { background: #fbf7ec; border: 1px solid #e0d8c5; border-radius: 8px; }
QPushButton#card { background: #ffffff; border: 1px solid #e0d8c5; border-radius: 8px; padding: 0; }
QPushButton#card:hover, QPushButton#card:focus { border-color: @accent; }
QLabel#cardIcon { background: @soft; border-radius: 6px; }
QLabel#cardName { color: #1b1f1d; font-weight: 700; }
QLabel#aiUser { background: @soft; color: #1b1f1d; border-radius: 10px; padding: 8px 10px; }
QLabel#aiText { color: #1b1f1d; }
QLabel#aiError { color: #a8321f; }
QLabel#aiOld { background: #fbe9e5; color: #7c2d1f; border-radius: 5px; padding: 5px 7px; }
QLabel#aiNew { background: #e3f1ea; color: #0e4f44; border-radius: 5px; padding: 5px 7px; }
QPlainTextEdit#aiInput { border-radius: 8px; }
QDialog, QMessageBox { background: #ffffff; }
QMenu { background: #ffffff; border: 1px solid #ddd3bd; padding: 5px; }
QMenu::item { padding: 6px 26px 6px 10px; border-radius: 5px; color: #25302c; }
QMenu::item:selected { background: @soft; }
QMenu::item:disabled { color: #aca492; }
QMenu::separator { height: 1px; background: #e5ddca; margin: 5px 8px; }
QToolTip { background: #25302c; color: #ffffff; border: none; padding: 5px 7px; }
QStatusBar { background: #fbf7ec; color: #5d5647; border-top: 1px solid #e0d8c5; }
QScrollBar:vertical { width: 12px; background: transparent; }
QScrollBar::handle:vertical { background: #c6bca5; border-radius: 4px; min-height: 36px; margin: 2px; }
QScrollBar:horizontal { height: 12px; background: transparent; }
QScrollBar::handle:horizontal { background: #c6bca5; border-radius: 4px; min-width: 36px; margin: 2px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def apply(app) -> None:
    from PySide6.QtCore import Qt
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)  # the style above is for light only
    f = app.font()
    f.setFamily("Malgun Gothic")
    f.setPointSize(10)
    app.setFont(f)
    style = STYLE.replace("ASSETS", ASSETS)
    for name, color in COLORS.items():
        style = style.replace(name, color)
    app.setStyleSheet(style)
