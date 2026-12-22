from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QSplitter, QTableView,
    QVBoxLayout, QWidget,
)

from ..db import (
    COUNT_LIMIT, FILTER_OPERATORS, PAGE_SIZE, ConnectionLost, Database, DatabaseError, Filter,
    Page, Table, TableSummary,
)
from ..values import format_value
from ..worker import Worker
from .connect_dialog import ConnectDialog
from .row_dialog import RowDialog
from .table_model import TableModel

_MAX_COLUMN_WIDTH = 320


class MainWindow(QMainWindow):
    def __init__(self, worker: Worker, database: Database):
        super().__init__()
        self._worker = worker
        self._database = database
        self._table: Table | None = None
        self._offset = 0
        self._sort: str | None = None
        self._descending = False
        self._filter: Filter | None = None
        self._ticket = 0  # results from an older ticket are out of date and ignored
        self._modifying = False

        self.model = TableModel(self)
        self._build()
        self._set_table(None)
        self.resize(1120, 700)
        self._start_connection(database)

    # -- layout -----------------------------------------------------------

    def _build(self) -> None:
        self.search = QLineEdit(placeholderText="Find a table", clearButtonEnabled=True)
        self.tables = QListWidget()
        self.tables.setAccessibleName("Tables")
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 4, 10)
        left_layout.addWidget(self.search)
        left_layout.addWidget(self.tables)

        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.note = QLabel(wordWrap=True)
        self.note.setObjectName("note")
        self.error = QLabel(wordWrap=True)
        self.error.setObjectName("errorBox")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.filter_column = QComboBox()
        self.filter_column.setAccessibleName("Filter column")
        self.filter_operator = QComboBox()
        self.filter_operator.setAccessibleName("Filter condition")
        for key, label in FILTER_OPERATORS.items():
            self.filter_operator.addItem(label, key)
        self.filter_text = QLineEdit(placeholderText="Value")
        self.filter_apply = QPushButton("Filter")
        self.filter_clear = QPushButton("Clear")
        self.filter_bar = QWidget()
        bar = QHBoxLayout(self.filter_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(QLabel("Show rows where"))
        bar.addWidget(self.filter_column)
        bar.addWidget(self.filter_operator)
        bar.addWidget(self.filter_text, 1)
        bar.addWidget(self.filter_apply)
        bar.addWidget(self.filter_clear)

        self.grid = QTableView()
        self.grid.setModel(self.model)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setAlternatingRowColors(True)
        self.grid.setWordWrap(False)
        self.grid.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.setTabKeyNavigation(False)
        header = self.grid.horizontalHeader()
        header.setSectionsClickable(True)
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.grid.verticalHeader().setDefaultSectionSize(28)

        self.add_button = QPushButton("Add row")
        self.add_button.setObjectName("primary")
        self.edit_button = QPushButton("Edit")
        self.delete_button = QPushButton("Delete")
        self.range = QLabel()
        self.previous_button = QPushButton("Previous")
        self.next_button = QPushButton("Next")
        self.actions_bar = QWidget()
        actions = QHBoxLayout(self.actions_bar)
        actions.setContentsMargins(0, 0, 0, 0)
        for button in (self.add_button, self.edit_button, self.delete_button):
            actions.addWidget(button)
        actions.addStretch()
        actions.addWidget(self.range)
        actions.addWidget(self.previous_button)
        actions.addWidget(self.next_button)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 10, 10, 10)
        for widget in (self.title, self.note, self.error, self.filter_bar):
            right_layout.addWidget(widget)
        right_layout.addWidget(self.grid, 1)
        right_layout.addWidget(self.actions_bar)

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([230, 890])
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        self.setCentralWidget(splitter)

        menu = self.menuBar().addMenu("&Database")
        self._add_action(menu, "&Refresh", QKeySequence(Qt.Key.Key_F5), self.refresh)
        self._add_action(menu, "&Change connection…", None, self.change_connection)
        menu.addSeparator()
        self._add_action(menu, "E&xit", None, self.close)
        rows = self.menuBar().addMenu("&Row")
        self.add_action = self._add_action(rows, "&Add…", QKeySequence.StandardKey.New,
                                           self.add_row)
        self.edit_action = self._add_action(rows, "&Edit…", QKeySequence("Ctrl+E"), self.edit_row)
        self.delete_action = self._add_action(rows, "&Delete…", None, self.delete_rows)
        for key, handler in ((Qt.Key.Key_Delete, self.delete_rows),
                             (Qt.Key.Key_Return, self.edit_row),
                             (Qt.Key.Key_Enter, self.edit_row)):
            # Only while the grid has focus, so typing elsewhere is unaffected.
            QShortcut(QKeySequence(key), self.grid, handler,
                      context=Qt.ShortcutContext.WidgetShortcut)

        self.busy = QLabel("Working…")
        self.busy.hide()
        self.server = QLabel()
        self.server.setTextFormat(Qt.TextFormat.PlainText)
        self.statusBar().addPermanentWidget(self.busy)
        self.statusBar().addPermanentWidget(self.server)

        self._worker.busy_changed.connect(self.busy.setVisible)
        self.search.textChanged.connect(self._filter_table_list)
        self.tables.currentItemChanged.connect(self._table_chosen)
        self.filter_operator.currentIndexChanged.connect(self._update_filter_input)
        self.filter_text.returnPressed.connect(self.apply_filter)
        self.filter_apply.clicked.connect(self.apply_filter)
        self.filter_clear.clicked.connect(self.clear_filter)
        header.sectionClicked.connect(self._sort_by)
        self.grid.doubleClicked.connect(self.edit_row)
        self.grid.selectionModel().selectionChanged.connect(self._update_actions)
        self.model.modelReset.connect(self._update_actions)
        self.add_button.clicked.connect(self.add_row)
        self.edit_button.clicked.connect(self.edit_row)
        self.delete_button.clicked.connect(self.delete_rows)
        self.previous_button.clicked.connect(lambda: self._go_to(self._offset - PAGE_SIZE))
        self.next_button.clicked.connect(lambda: self._go_to(self._offset + PAGE_SIZE))

    def _add_action(self, menu, text: str, shortcut, handler: Callable) -> QAction:
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(lambda: handler())
        menu.addAction(action)
        return action

    # -- connection and table list ----------------------------------------

    def _start_connection(self, database: Database) -> None:
        self._database = database
        self._set_table(None)
        self.setWindowTitle(f"{database.settings.database} · SQL Application")
        self.server.setText(database.settings.label)
        self._load_tables()

    def change_connection(self) -> None:
        dialog = ConnectDialog(self._worker, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._worker.run(self._database.close, lambda _: None, lambda _: None)
            self.tables.clear()
            self._start_connection(dialog.database)

    def _load_tables(self) -> None:
        self._ticket += 1
        self._run(self._database.list_tables, self._show_tables)

    def _show_tables(self, tables: list[TableSummary]) -> None:
        current = self._table.name if self._table else None
        self.tables.blockSignals(True)
        self.tables.clear()
        selected = None
        for table in tables:
            item = QListWidgetItem(table.name + ("  (view)" if table.is_view else ""))
            item.setData(Qt.ItemDataRole.UserRole, table.name)
            self.tables.addItem(item)
            if table.name == current:
                selected = item
        self._filter_table_list()
        if selected:
            self.tables.setCurrentItem(selected)
        else:
            self.tables.setCurrentRow(-1)
        self.tables.blockSignals(False)
        if selected:
            self._load(describe=True)
        else:
            self._set_table(None)
            if not tables:
                self.title.setText("This database has no tables")

    def _filter_table_list(self) -> None:
        wanted = self.search.text().strip().lower()
        for row in range(self.tables.count()):
            item = self.tables.item(row)
            item.setHidden(wanted not in item.data(Qt.ItemDataRole.UserRole).lower())

    def _table_chosen(self, item: QListWidgetItem | None, _previous=None) -> None:
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        self._set_table(None)
        self.title.setText(name)
        self._load(describe=True, name=name)

    def refresh(self) -> None:
        self._load_tables()

    # -- loading rows -----------------------------------------------------

    def _set_table(self, table: Table | None) -> None:
        """Show `table` from its first page with no sort or filter."""
        self._table = table
        self._offset = 0
        self._sort, self._descending, self._filter = None, False, None
        self.model.show_page(table, Page((), 0, False))
        self.grid.horizontalHeader().setSortIndicatorShown(False)
        self.filter_text.clear()
        self.filter_operator.setCurrentIndex(0)
        self.title.setText(table.name if table else "Choose a table")
        self.range.clear()
        self._show_error("")
        self._show_structure(table)

    def _show_structure(self, table: Table | None) -> None:
        chosen = self.filter_column.currentText()
        self.filter_column.clear()
        if table:
            self.filter_column.addItems([c.name for c in table.columns])
            self.filter_column.setCurrentIndex(max(0, self.filter_column.findText(chosen)))
        self.note.setText(table.restriction if table else "")
        self.note.setVisible(bool(self.note.text()))
        for widget in (self.filter_bar, self.grid, self.actions_bar):
            widget.setEnabled(table is not None)
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self._update_actions()

    def _load(self, describe: bool = False, name: str | None = None) -> None:
        """Fetch the current page. `describe` re-reads the table's structure first."""
        self._ticket += 1
        ticket = self._ticket
        database, table = self._database, self._table
        name = name or (table.name if table else None)
        if name is None:
            return
        is_new = table is None
        offset, sort, descending, where = self._offset, self._sort, self._descending, self._filter

        def job() -> tuple[Table, Page | None]:
            info = database.describe(name) if describe else table
            names = {c.name for c in info.columns}
            if (sort and sort not in names) or (where and where.column not in names):
                return info, None
            return info, database.fetch_page(info, offset, PAGE_SIZE, sort, descending, where)

        def loaded(result: tuple[Table, Page | None]) -> None:
            if ticket != self._ticket:
                return
            info, page = result
            if page is None:  # the sorted or filtered column was dropped, so start afresh
                self._set_table(info)
                self._load(describe=True)
                return
            if not page.rows and offset > 0:  # the last page was emptied by a delete
                self._go_to(offset - PAGE_SIZE)
                return
            if is_new:
                self._set_table(info)
            elif describe:
                self._table = info
                self._show_structure(info)
            self._show_page(info, page, fit_columns=describe)
            self._run(
                lambda: database.count_rows(info, where),
                lambda total: ticket == self._ticket and self._show_range(page, total),
            )

        self._run(job, loaded, ticket=ticket)

    def _show_page(self, table: Table, page: Page, fit_columns: bool) -> None:
        self._show_error("")
        self.model.show_page(table, page)
        if fit_columns:
            self.grid.resizeColumnsToContents()
            for i in range(len(table.columns)):
                width = min(self.grid.columnWidth(i) + 16, _MAX_COLUMN_WIDTH)
                self.grid.setColumnWidth(i, width)
        self.previous_button.setEnabled(page.offset > 0)
        self.next_button.setEnabled(page.has_next)
        self._show_range(page, None)

    def _show_range(self, page: Page, total: int | None) -> None:
        if not page.rows:
            self.range.setText("No matching rows" if self._filter else "No rows")
            return
        text = f"Rows {page.offset + 1:,}–{page.offset + len(page.rows):,}"
        if total is not None:
            text += f" of {COUNT_LIMIT:,}+" if total > COUNT_LIMIT else f" of {total:,}"
        self.range.setText(text)

    def _go_to(self, offset: int) -> None:
        self._offset = max(0, offset)
        self._load()

    def _sort_by(self, section: int) -> None:
        if self._table is None:
            return
        name = self._table.columns[section].name
        self._descending = self._sort == name and not self._descending
        self._sort = name
        header = self.grid.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            section,
            Qt.SortOrder.DescendingOrder if self._descending else Qt.SortOrder.AscendingOrder,
        )
        self._go_to(0)

    def _update_filter_input(self) -> None:
        self.filter_text.setEnabled(self.filter_operator.currentData() not in ("null", "notnull"))

    def apply_filter(self) -> None:
        if self._table is None:
            return
        operator, text = self.filter_operator.currentData(), self.filter_text.text()
        if operator == "contains" and not text:
            self.clear_filter()
            return
        self._filter = Filter(self.filter_column.currentText(), operator, text)
        self._go_to(0)

    def clear_filter(self) -> None:
        self.filter_text.clear()
        self.filter_operator.setCurrentIndex(0)
        self._filter = None
        self._go_to(0)

    # -- changing rows ----------------------------------------------------

    def _selected_rows(self) -> list[int]:
        return sorted(index.row() for index in self.grid.selectionModel().selectedRows())

    def _update_actions(self, *_args) -> None:
        count = len(self._selected_rows())
        table = self._table
        free = table is not None and not self._modifying
        can_add = free and table.can_insert
        can_modify = free and table.can_modify
        self.add_button.setEnabled(can_add)
        self.add_action.setEnabled(can_add)
        self.edit_button.setEnabled(can_modify and count == 1)
        self.edit_action.setEnabled(can_modify and count == 1)
        self.delete_button.setEnabled(can_modify and count > 0)
        self.delete_action.setEnabled(can_modify and count > 0)
        self.delete_button.setText(f"Delete {count} rows" if count > 1 else "Delete")

    def _set_modifying(self, modifying: bool) -> None:
        self._modifying = modifying
        self._update_actions()

    def add_row(self) -> None:
        if not self.add_button.isEnabled():
            return
        dialog = RowDialog(self._worker, self._database, self._table, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("Row added.", 5000)
            self._load()

    def edit_row(self, *_args) -> None:
        if not self.edit_button.isEnabled():
            return
        table, database = self._table, self._database
        row = self._selected_rows()[0]
        key = Database.key_of(table, self.model.page.rows[row])
        self._set_modifying(True)

        def fetched(original: dict[str, Any]) -> None:
            self._set_modifying(False)
            if self._table is not table:
                return  # another table was opened in the meantime
            dialog = RowDialog(self._worker, database, table, key, original, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.statusBar().showMessage("Changes saved.", 5000)
                self._load()

        self._run(lambda: database.fetch_row(table, key), fetched,
                  always=lambda: self._set_modifying(False))

    def delete_rows(self) -> None:
        if not self.delete_button.isEnabled():
            return
        table, database = self._table, self._database
        keys = [Database.key_of(table, self.model.page.rows[r]) for r in self._selected_rows()]
        if not self._confirm_delete(table, keys):
            return
        self._set_modifying(True)

        def deleted(count: int) -> None:
            self._set_modifying(False)
            self.statusBar().showMessage(
                "Row deleted." if count == 1 else f"{count} rows deleted.", 5000
            )
            if self._table is table:
                self._load()

        self._run(lambda: database.delete_rows(table, keys), deleted,
                  always=lambda: self._set_modifying(False))

    def _confirm_delete(self, table: Table, keys: list[tuple]) -> bool:
        what = "this row" if len(keys) == 1 else f"these {len(keys)} rows"
        lines = [f"Delete {what} from “{table.name}”? This can't be undone.", ""]
        for key in keys[:8]:
            lines.append("  " + ", ".join(
                f"{n} = {format_value(v)[:60]}" for n, v in zip(table.key, key)))
        if len(keys) > 8:
            lines.append(f"  … and {len(keys) - 8} more")
        removed = [name for name, rule in table.delete_effects if rule == "CASCADE"]
        cleared = [name for name, rule in table.delete_effects if rule == "SET NULL"]
        if removed:
            lines += ["", f"Rows that belong to them in {', '.join(removed)} are deleted too."]
        if cleared:
            lines += ["", f"References to them in {', '.join(cleared)} are set to NULL."]
        if len(keys) > 1 and not table.transactional:
            lines += ["", "This table can't undo a partial delete: if one row fails, the rows "
                          "before it stay deleted."]
        box = QMessageBox(QMessageBox.Icon.Warning, "Delete rows", "\n".join(lines), parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return box.clickedButton() is delete

    # -- errors -----------------------------------------------------------

    def _run(
        self,
        job: Callable[[], Any],
        on_success: Callable[[Any], None],
        always: Callable[[], None] | None = None,
        ticket: int | None = None,
    ) -> None:
        """Run a database call. `always` runs if it fails, to undo any busy state."""

        def failed(error: DatabaseError) -> None:
            if always:
                always()
            if ticket is not None and ticket != self._ticket:
                return
            if isinstance(error, ConnectionLost):
                self._offer_reconnect(error)
            else:
                self._show_error(str(error))

        self._worker.run(job, on_success, failed)

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(bool(message))

    def _offer_reconnect(self, error: DatabaseError) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, "Connection lost", str(error), parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        again = box.addButton("Reconnect", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is again:
            self._run(self._database.connect, lambda _: self.refresh())
        else:
            self._show_error("Not connected. Press F5 to reconnect and refresh.")

    def closeEvent(self, event) -> None:
        self._worker.stop(self._database.close)
        super().closeEvent(event)
