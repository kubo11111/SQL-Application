from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCalendarWidget, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QToolButton,
    QVBoxLayout, QWidget, QWidgetAction,
)

from ..db import Database, DatabaseError, Table
from ..values import Column, format_value, parse_value
from ..worker import Worker

NULL, DEFAULT, VALUE = "null", "default", "value"


class _ComboBox(QComboBox):
    """Ignores the mouse wheel, so scrolling the form can't change a value."""

    def wheelEvent(self, event) -> None:
        event.ignore()


class FieldEditor:
    """The widgets for one column. Its state is NULL, DEFAULT, or a VALUE with text."""

    def __init__(self, column: Column, value: Any = None, inserting: bool = False):
        self.column = column
        self._text = format_value(value)
        self._stash = ""
        self._loading = False
        self.widget = self._make_widget()

        self.null_box = QCheckBox("NULL") if column.nullable else None
        offers_default = inserting and (
            column.auto_increment or (column.has_default and
                                      not (column.nullable and column.default is None))
        )
        self.default_box = QCheckBox("Automatic") if offers_default else None
        if self.default_box:
            self.default_box.setToolTip("Let the database fill this in")

        self.error = QLabel(wordWrap=True, visible=False)
        self.error.setObjectName("error")
        self.error.setTextFormat(Qt.TextFormat.PlainText)

        if inserting:
            state = DEFAULT if self.default_box else NULL if self.null_box else VALUE
        else:
            state = NULL if value is None else VALUE
        self._set_text(self._text)
        self._apply(state)
        self._initial = self.state()
        for box, target in ((self.null_box, NULL), (self.default_box, DEFAULT)):
            if box:
                box.clicked.connect(
                    lambda checked, target=target: self._apply(target if checked else VALUE)
                )

    # -- widgets ----------------------------------------------------------

    def _make_widget(self) -> QWidget:
        column = self.column
        if column.kind == "enum":
            combo = _ComboBox()
            combo.addItems(column.options)
            combo.setCurrentIndex(-1)
            combo.currentIndexChanged.connect(self._edited)
            self.input = combo
            return combo
        multiline = column.is_long_text or "\n" in self._text or "\r" in self._text
        if multiline:
            box = QPlainTextEdit(tabChangesFocus=True)
            box.setMinimumHeight(90)
            box.setMaximumHeight(160)
            box.textChanged.connect(self._edited)
            self.input = box
            return box
        line = QLineEdit()
        line.setMaxLength(1_000_000)
        line.textChanged.connect(self._edited)
        self.input = line
        if column.kind not in ("date", "datetime"):
            return line
        button = QToolButton(
            arrowType=Qt.ArrowType.DownArrow,
            popupMode=QToolButton.ToolButtonPopupMode.InstantPopup,
        )
        button.setToolTip("Pick a date")
        button.setAccessibleName(f"Pick a date for {column.name}")
        menu = QMenu(button)
        calendar = QCalendarWidget()
        action = QWidgetAction(menu)
        action.setDefaultWidget(calendar)
        menu.addAction(action)
        menu.aboutToShow.connect(lambda: self._show_date(calendar))
        calendar.clicked.connect(lambda day: (self._pick_date(day), menu.close()))
        button.setMenu(menu)
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(line, 1)
        layout.addWidget(button)
        holder.setFocusProxy(line)
        return holder

    def _show_date(self, calendar: QCalendarWidget) -> None:
        day = QDate.fromString(self.input.text()[:10], Qt.DateFormat.ISODate)
        calendar.setSelectedDate(day if day.isValid() else QDate.currentDate())

    def _pick_date(self, day: QDate) -> None:
        text = day.toString(Qt.DateFormat.ISODate)
        if self.column.kind == "datetime":
            # Keep the time of day already in the field.
            text += self.input.text()[10:] or " 00:00:00"
        self.input.setText(text)

    def _placeholder(self, state: str) -> str:
        if state == NULL:
            return "NULL"
        if state == DEFAULT:
            if self.column.auto_increment:
                return "Next number"
            return f"Default: {self.column.default}" if self.column.default else "Default value"
        return {
            "date": "YYYY-MM-DD", "datetime": "YYYY-MM-DD HH:MM:SS", "time": "HH:MM:SS",
            "binary": "0x…", "set": ", ".join(self.column.options),
        }.get(self.column.kind, "")

    # -- state ------------------------------------------------------------

    def _get_text(self) -> str:
        if isinstance(self.input, QComboBox):
            return self.input.currentText() if self.input.currentIndex() >= 0 else ""
        if isinstance(self.input, QPlainTextEdit):
            return self.input.toPlainText()
        return self.input.text()

    def _set_text(self, text: str) -> None:
        self._loading = True
        if isinstance(self.input, QComboBox):
            self.input.setCurrentIndex(self.input.findText(text, Qt.MatchFlag.MatchExactly |
                                                           Qt.MatchFlag.MatchCaseSensitive))
        elif isinstance(self.input, QPlainTextEdit):
            self.input.setPlainText(text)
        else:
            self.input.setText(text)
        self._loading = False

    def _apply(self, state: str) -> None:
        """Switch state, emptying the input for NULL and DEFAULT and restoring it for VALUE."""
        text = self._get_text()
        if state == VALUE:
            if not text:
                self._set_text(self._stash)
        elif text:
            self._stash = text
            self._set_text("")
        self._sync(state)

    def _sync(self, state: str) -> None:
        if self.null_box:
            self.null_box.setChecked(state == NULL)
        if self.default_box:
            self.default_box.setChecked(state == DEFAULT)
        self.input.setPlaceholderText(self._placeholder(state))
        self.show_error("")

    def _edited(self) -> None:
        if not self._loading:  # typing always means "use this value"
            self._sync(VALUE)

    def state(self) -> tuple[str, str]:
        if self.null_box and self.null_box.isChecked():
            return NULL, ""
        if self.default_box and self.default_box.isChecked():
            return DEFAULT, ""
        return VALUE, self._get_text()

    @property
    def changed(self) -> bool:
        return self.state() != self._initial

    @property
    def is_blank_required_text(self) -> bool:
        return (
            self.column.required and self.column.kind == "text" and self.state() == (VALUE, "")
        )

    def value(self) -> Any:
        """The Python value to save. Raises ValueError if the text isn't valid."""
        state, text = self.state()
        if state == NULL:
            return None
        if self.column.kind == "enum" and self.input.currentIndex() < 0:
            raise ValueError("Choose a value.")
        return parse_value(text, self.column)

    def show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(bool(message))


class RowDialog(QDialog):
    """Adds a row, or edits one when `key` and `original` are given."""

    def __init__(
        self,
        worker: Worker,
        database: Database,
        table: Table,
        key: Sequence[Any] | None = None,
        original: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._worker = worker
        self._database = database
        self._table = table
        self._key = key
        self._original = original
        self._busy = False
        self.inserting = original is None
        self.setWindowTitle(f"{'Add row to' if self.inserting else 'Edit row in'} {table.name}")
        self.resize(620, 560)

        self.editors: dict[str, FieldEditor] = {}
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        line = 0
        for column in table.columns:
            grid.addWidget(self._label(column), line, 0, Qt.AlignmentFlag.AlignTop)
            if column.editable:
                value = None if original is None else original[column.name]
                editor = FieldEditor(column, value, self.inserting)
                self.editors[column.name] = editor
                editor.input.setAccessibleName(column.name)
                grid.addWidget(editor.widget, line, 1)
                boxes = QHBoxLayout()
                for box in (editor.default_box, editor.null_box):
                    if box:
                        boxes.addWidget(box)
                boxes.addStretch()
                grid.addLayout(boxes, line, 2, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(editor.error, line + 1, 1, 1, 2)
            else:
                grid.addWidget(self._read_only(column), line, 1, 1, 2)
            grid.setRowMinimumHeight(line + 1, 6)
            line += 2
        grid.setRowStretch(line, 1)

        content = QWidget()
        content.setLayout(grid)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        self._scroll = scroll

        self.error = QLabel(wordWrap=True, visible=False)
        self.error.setObjectName("errorBox")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.cancel_button = QPushButton("Cancel", autoDefault=False)
        self.save_button = QPushButton("Add row" if self.inserting else "Save changes")
        self.save_button.setObjectName("primary")
        self.save_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.clicked.connect(self.save)
        required = QLabel("* required")
        required.setObjectName("hint")
        required.setVisible(any(c.required for c in table.columns))
        buttons = QHBoxLayout()
        buttons.addWidget(required)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)

        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        layout.addWidget(self.error)
        layout.addLayout(buttons)

        # Start on the first ordinary field. When editing, that skips the key, which
        # would otherwise be selected and easy to overwrite by accident.
        editors = [*self.editors.values()]
        ordinary = [
            e for e in editors
            if not e.default_box and (self.inserting or e.column.name not in table.key)
        ]
        if editors:
            (ordinary or editors)[0].input.setFocus()

    @staticmethod
    def _label(column: Column) -> QLabel:
        label = QLabel(column.name + (" *" if column.required else ""))
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setToolTip(column.column_type)
        label.setMargin(4)
        label.setMaximumWidth(220)
        return label

    def _read_only(self, column: Column) -> QLabel:
        if self._original is not None:
            value = self._original[column.name]
            text = "NULL" if value is None else format_value(value)
        else:
            text = "Calculated by the database" if column.generated else "Can't be set here"
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setObjectName("hint")
        label.setMargin(4)
        return label

    # -- saving -----------------------------------------------------------

    def _collect(self) -> dict[str, Any] | None:
        """Values to send, or None if a field needs attention."""
        values: dict[str, Any] = {}
        first_bad: FieldEditor | None = None
        for name, editor in self.editors.items():
            editor.show_error("")
            if self.inserting:
                if editor.state()[0] == DEFAULT:
                    continue
            elif not editor.changed:
                continue
            try:
                values[name] = editor.value()
            except ValueError as exc:
                editor.show_error(str(exc))
                first_bad = first_bad or editor
        if first_bad:
            first_bad.input.setFocus()
            self._scroll.ensureWidgetVisible(first_bad.widget)
            return None
        return values

    def save(self) -> None:
        self._show_error("")
        values = self._collect()
        if values is None:
            return
        if self.inserting:
            blank = [n for n, e in self.editors.items() if e.is_blank_required_text]
            if blank and not self._confirm(
                "Empty required fields",
                f"These required fields are empty: {', '.join(blank)}.\n\nSave them as empty text?",
                "Save anyway",
            ):
                self.editors[blank[0]].input.setFocus()
                return
        elif not values:
            self.accept()
            return
        self._set_busy(True)
        database, table, key, original = self._database, self._table, self._key, self._original
        if self.inserting:
            job = lambda: database.insert_row(table, values)  # noqa: E731
        else:
            job = lambda: database.update_row(table, key, original, values)  # noqa: E731
        self._worker.run(job, self._saved, self._failed)

    def _saved(self, _result: Any) -> None:
        self._set_busy(False)
        self.accept()

    def _failed(self, error: DatabaseError) -> None:
        self._set_busy(False)
        self._show_error(str(error))

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(bool(message))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._scroll.setEnabled(not busy)
        self.save_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)

    def _confirm(self, title: str, text: str, action: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        go = box.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton("Keep editing", QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return box.clickedButton() is go

    def reject(self) -> None:
        if self._busy:
            return
        if any(e.changed for e in self.editors.values()) and not self._confirm(
            "Discard changes?", "You have changes that haven't been saved.", "Discard"
        ):
            return
        super().reject()
