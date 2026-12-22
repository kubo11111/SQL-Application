from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

_LIGHT = {"error": "#b3261e", "error_bg": "#fdecea", "note_bg": "#fff4d6", "note": "#5c4400"}
_DARK = {"error": "#ffb4ab", "error_bg": "#4a1c18", "note_bg": "#453a16", "note": "#ffe08a"}

_SHEET = """
QLabel#title {{ font-size: 18px; font-weight: 600; }}
QLabel#hint {{ color: palette(placeholder-text); }}
QLabel#error {{ color: {error}; }}
QLabel#errorBox {{ color: {error}; background: {error_bg}; border-radius: 4px; padding: 8px; }}
QLabel#note {{ color: {note}; background: {note_bg}; border-radius: 4px; padding: 8px; }}
QPushButton {{ padding: 5px 14px; }}
QPushButton#primary:enabled {{
    background: #1f5fbf; color: white; border: 1px solid #1a4f9f; border-radius: 3px; }}
QPushButton#primary:enabled:hover {{ background: #2a6fd6; }}
QPushButton#primary:enabled:pressed {{ background: #1a4f9f; }}
QPushButton#primary:focus {{ border: 2px solid palette(text); padding: 4px 13px; }}
QLineEdit, QComboBox, QSpinBox {{ padding: 3px 4px; }}
QToolButton::menu-indicator {{ image: none; }}
QListWidget::item {{ padding: 4px; }}
"""


def apply_style(app: QApplication) -> None:
    app.setStyle("Fusion")  # the same look on every Windows version

    def update(*_args) -> None:
        dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        app.setStyleSheet(_SHEET.format(**(_DARK if dark else _LIGHT)))

    app.styleHints().colorSchemeChanged.connect(update)
    update()
