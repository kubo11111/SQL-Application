from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QFont, QGuiApplication, QPalette

from ..db import PREVIEW_CHARS, Page, Table
from ..values import BlobSize, format_value


def _tooltip(text: str) -> str:
    # Escaped because Qt would otherwise render HTML stored in the database.
    return f'<div style="white-space: pre-wrap">{html.escape(text)}</div>'


class TableModel(QAbstractTableModel):
    """Read-only view of one page of rows."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.table: Table | None = None
        self.page = Page((), 0, False)

    def show_page(self, table: Table | None, page: Page) -> None:
        self.beginResetModel()
        self.table = table
        self.page = page
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.page.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() or self.table is None else len(self.table.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Vertical:
            if role == Qt.ItemDataRole.DisplayRole:
                return f"{self.page.offset + section + 1:,}"
            return None
        if self.table is None or section >= len(self.table.columns):
            return None
        column = self.table.columns[section]
        if role == Qt.ItemDataRole.DisplayRole:
            return column.name
        if role == Qt.ItemDataRole.ToolTipRole:
            key = " · key" if column.name in self.table.key else ""
            return _tooltip(f"{column.name}: {column.column_type}{key}")
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or self.table is None:
            return None
        value = self.page.rows[index.row()][index.column()]
        muted = value is None or isinstance(value, BlobSize)
        if role == Qt.ItemDataRole.DisplayRole:
            if value is None:
                return "NULL"
            text = format_value(value)
            column = self.table.columns[index.column()]
            cut = column.is_long_text and len(text) == PREVIEW_CHARS
            return " ".join(text[:PREVIEW_CHARS].splitlines()) + ("…" if cut else "")
        if role == Qt.ItemDataRole.ToolTipRole:
            text = "" if muted else format_value(value)
            return _tooltip(text) if len(text) >= 30 else None
        if role == Qt.ItemDataRole.FontRole and muted:
            font = QFont()
            font.setItalic(True)
            return font
        if role == Qt.ItemDataRole.ForegroundRole and muted:
            return QGuiApplication.palette().color(QPalette.ColorRole.PlaceholderText)
        if role == Qt.ItemDataRole.TextAlignmentRole and self.table.columns[
            index.column()
        ].is_numeric:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None
