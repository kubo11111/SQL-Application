"""Drives the real windows against a real server and checks results with separate SQL."""

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from sqlapp import settings as store
from sqlapp.db import Database
from sqlapp.ui.connect_dialog import ConnectDialog
from sqlapp.ui.main_window import MainWindow
from sqlapp.ui.row_dialog import DEFAULT, NULL, VALUE, RowDialog
from sqlapp.worker import Worker


@pytest.fixture(autouse=True)
def private_settings(tmp_path, monkeypatch):
    """Keep tests away from the user's saved connections and keychain."""
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    QApplication.setOrganizationName("sqlapp-test")
    QApplication.setApplicationName("sqlapp-test")
    vault = {}
    monkeypatch.setattr(store.keyring, "get_password", lambda s, u: vault.get((s, u)))
    monkeypatch.setattr(
        store.keyring, "set_password", lambda s, u, p: vault.__setitem__((s, u), p)
    )
    monkeypatch.setattr(store.keyring, "delete_password", lambda s, u: vault.pop((s, u), None))
    return tmp_path


@pytest.fixture
def worker(qtbot):
    w = Worker()
    yield w
    w.stop()


@pytest.fixture
def window(qtbot, worker, demo):
    database = Database(demo.settings)
    database.connect()
    w = MainWindow(worker, database)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.tables.count() == 5)
    return w


def idle(qtbot, window):
    qtbot.waitUntil(lambda: not window._worker._callbacks)


def open_table(qtbot, window, name):
    item = next(
        window.tables.item(i) for i in range(window.tables.count())
        if window.tables.item(i).data(Qt.ItemDataRole.UserRole) == name
    )
    window.tables.setCurrentItem(item)
    idle(qtbot, window)
    assert window._table.name == name


def with_dialog(qtbot, kind, action):
    """Run `action(dialog)` once a modal dialog of type `kind` is open."""
    failures = []

    def attempt(tries=200):
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, kind):
            if tries:
                QTimer.singleShot(10, lambda: attempt(tries - 1))
            else:
                failures.append(f"no {kind.__name__} appeared")
            return
        try:
            action(dialog)
        except BaseException as exc:
            failures.append(exc)
            dialog._busy = False
            dialog.done(0)

    QTimer.singleShot(0, attempt)
    return failures


def press(box, text):
    next(b for b in box.buttons() if b.text().replace("&", "") == text).click()


def column(window, name):
    i = [c.name for c in window._table.columns].index(name)
    return [window.model.index(r, i).data() for r in range(window.model.rowCount())]


def test_connect_dialog(qtbot, worker, demo, private_settings):
    s = demo.settings
    dialog = ConnectDialog(worker)
    qtbot.addWidget(dialog)
    dialog.connect_button.click()
    assert "Fill in" in dialog.status.text()
    dialog.host.setText(s.host)
    dialog.port.setValue(s.port)
    dialog.user.setText(s.user)
    dialog.database_name.setText(s.database)
    dialog.password.setText("wrong")
    dialog.connect_button.click()
    qtbot.waitUntil(lambda: "rejected" in dialog.status.text())
    assert dialog.database is None and store.load_connections() == []
    dialog.password.setText(s.password)
    dialog.test_button.click()
    qtbot.waitUntil(lambda: "works" in dialog.status.text())
    dialog.remember.setChecked(True)
    dialog.connect_button.click()
    qtbot.waitUntil(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    worker.run(dialog.database.close, lambda _: None, lambda _: None)

    # The password is in the keychain and nowhere in the settings files.
    QSettings().sync()
    files = [p.read_text() for p in private_settings.rglob("*") if p.is_file()]
    assert files and not any(s.password in text for text in files)
    again = ConnectDialog(worker)
    qtbot.addWidget(again)
    assert again.settings() == s
    again.forget.click()
    assert store.load_connections() == [] and store.load_password(s) is None


def test_add_edit_delete(qtbot, window, demo):
    open_table(qtbot, window, "customers")
    assert window.range.text() == "Rows 1–6 of 6"

    def fill(dialog):
        dialog.editors["name"].input.setText("Grace")
        dialog.editors["birth_date"].input.setText("1990-02-30")
        dialog.save_button.click()
        assert "real date" in dialog.editors["birth_date"].error.text()
        dialog.editors["birth_date"].input.setText("1990-02-28")
        dialog.editors["email"].input.setText("anna@example.com")
        dialog.save_button.click()
        qtbot.waitUntil(lambda: dialog.error.isVisible())
        assert "must be unique" in dialog.error.text()
        assert dialog.editors["name"].input.text() == "Grace"  # nothing typed is lost
        dialog.editors["email"].input.setText("grace@example.com")
        dialog.save_button.click()

    failures = with_dialog(qtbot, RowDialog, fill)
    window.add_button.click()
    assert not failures
    idle(qtbot, window)
    found = demo.sql(
        "SELECT city, status, birth_date FROM customers WHERE email = 'grace@example.com'"
    )
    assert found == ((None, "active", date(1990, 2, 28)),)
    assert column(window, "name")[-1] == "Grace"

    def edit(dialog):
        assert dialog.editors["city"].state() == (NULL, "")
        dialog.editors["city"].input.setText("Wien")
        dialog.editors["status"].input.setCurrentText("paused")
        dialog.editors["email"].null_box.click()
        dialog.save_button.click()

    window.grid.selectRow(6)
    failures = with_dialog(qtbot, RowDialog, edit)
    window.edit_button.click()
    idle(qtbot, window)
    qtbot.waitUntil(lambda: not failures and column(window, "city")[-1] == "Wien")
    assert demo.sql("SELECT email, city, status FROM customers WHERE name = 'Grace'") == (
        (None, "Wien", "paused"),
    )

    window.grid.selectRow(6)
    failures = with_dialog(qtbot, QMessageBox, lambda box: press(box, "Cancel"))
    window.delete_button.click()
    assert not failures and demo.sql("SELECT COUNT(*) FROM customers") == ((7,),)
    failures = with_dialog(qtbot, QMessageBox, lambda box: press(box, "Delete"))
    window.delete_button.click()
    idle(qtbot, window)
    assert not failures and demo.sql("SELECT COUNT(*) FROM customers") == ((6,),)


def test_blocked_delete_is_reported_and_changes_nothing(qtbot, window, demo):
    open_table(qtbot, window, "customers")
    window.grid.selectAll()
    assert window.delete_button.text() == "Delete 6 rows"
    failures = with_dialog(qtbot, QMessageBox, lambda box: press(box, "Delete"))
    window.delete_button.click()
    idle(qtbot, window)
    assert not failures and "still refer" in window.error.text() and window.error.isVisible()
    assert demo.sql("SELECT COUNT(*) FROM customers") == ((6,),)


def test_cascade_is_announced(qtbot, window, demo):
    open_table(qtbot, window, "orders")
    window.grid.selectRow(0)
    seen = []
    failures = with_dialog(
        qtbot, QMessageBox, lambda box: (seen.append(box.text()), press(box, "Cancel"))
    )
    window.delete_button.click()
    assert not failures and "order_items are deleted too" in seen[0] and "id = 1" in seen[0]


def test_view_is_read_only(qtbot, window):
    open_table(qtbot, window, "order_totals")
    assert window.model.rowCount() == 4 and "view" in window.note.text()
    window.grid.selectRow(0)
    for button in (window.add_button, window.edit_button, window.delete_button):
        assert not button.isEnabled()


def test_sort_filter_and_page(qtbot, window, demo):
    demo.sql("INSERT INTO products (sku, name, price) VALUES "
             + ",".join(f"('P{i:03}', 'Bulk {i}', {i})" for i in range(1, 151)))
    open_table(qtbot, window, "products")
    assert window.range.text() == "Rows 1–100 of 154"
    window.next_button.click()
    idle(qtbot, window)
    assert window.range.text() == "Rows 101–154 of 154" and not window.next_button.isEnabled()
    for _ in range(2):  # ascending, then descending
        window.grid.horizontalHeader().sectionClicked.emit(2)
        idle(qtbot, window)
    assert column(window, "price")[0] == "150.00" and window._offset == 0
    window.filter_column.setCurrentText("name")
    window.filter_text.setText("lamp")
    window.filter_apply.click()
    idle(qtbot, window)
    assert column(window, "sku") == ["LAMP-07"]
    window.filter_column.setCurrentText("price")
    window.filter_operator.setCurrentIndex(window.filter_operator.findData("gt"))
    window.filter_text.setText("cheap")
    window.filter_apply.click()
    idle(qtbot, window)
    assert "Can't filter" in window.error.text()
    window.filter_clear.click()
    idle(qtbot, window)
    assert not window.error.isVisible() and window.model.rowCount() == 100


def test_deleting_the_whole_last_page_steps_back(qtbot, window, demo):
    demo.sql("INSERT INTO products (sku, name, price) VALUES "
             + ",".join(f"('P{i:03}', 'Bulk', 1)" for i in range(97)))
    open_table(qtbot, window, "products")
    window.next_button.click()
    idle(qtbot, window)
    assert window.model.rowCount() == 1
    window.grid.selectAll()
    failures = with_dialog(qtbot, QMessageBox, lambda box: press(box, "Delete"))
    window.delete_button.click()
    idle(qtbot, window)
    assert not failures and window.range.text() == "Rows 1–100 of 100"


def test_switching_tables_quickly_shows_the_last_one(qtbot, window):
    for row in (0, 1, 2, 3, 4, 0, 3):
        window.tables.setCurrentRow(row)
    idle(qtbot, window)
    name = window.tables.currentItem().data(Qt.ItemDataRole.UserRole)
    assert window._table.name == window.title.text() == name
    assert window.model.table.name == name and window.model.rowCount() > 0


def test_lost_connection_offers_reconnect(qtbot, window, demo):
    open_table(qtbot, window, "products")
    demo.sql(f"KILL {window._database._conn.thread_id()}")
    failures = with_dialog(qtbot, QMessageBox, lambda box: press(box, "Reconnect"))
    window.refresh()
    qtbot.waitUntil(lambda: QApplication.activeModalWidget() is None)
    idle(qtbot, window)
    qtbot.waitUntil(lambda: window.range.text() == "Rows 1–4 of 4")
    assert not failures and not window.error.isVisible()


def test_dropped_sort_column_does_not_block_refresh(qtbot, window, demo):
    open_table(qtbot, window, "products")
    window.grid.horizontalHeader().sectionClicked.emit(4)
    idle(qtbot, window)
    demo.sql("ALTER TABLE products DROP COLUMN tags")
    window.refresh()
    idle(qtbot, window)
    assert window.range.text() == "Rows 1–4 of 4" and window.model.columnCount() == 4
    assert not window.error.isVisible()


def test_edit_form_does_not_start_on_the_key(qtbot, worker, demo):
    database = Database(demo.settings)
    database.connect()
    table = database.describe("customers")
    dialog = RowDialog(worker, database, table, (1,), database.fetch_row(table, (1,)))
    qtbot.addWidget(dialog)
    assert dialog.focusWidget() is dialog.editors["name"].input
    database.close()


def test_unchanged_fields_are_not_sent(qtbot, worker, demo):
    demo.sql("UPDATE customers SET notes = 'one\r\ntwo' WHERE id = 1")
    database = Database(demo.settings)
    database.connect()
    table = database.describe("customers")
    dialog = RowDialog(worker, database, table, (1,), database.fetch_row(table, (1,)))
    qtbot.addWidget(dialog)
    assert not any(e.changed for e in dialog.editors.values())
    dialog.editors["city"].input.setText("Brno")
    assert dialog._collect() == {"city": "Brno"}
    database.close()


def test_field_states(qtbot, worker, demo):
    database = Database(demo.settings)
    database.connect()
    dialog = RowDialog(worker, database, database.describe("customers"))
    qtbot.addWidget(dialog)
    e = dialog.editors
    assert e["id"].state()[0] == DEFAULT and e["status"].state()[0] == DEFAULT
    assert e["city"].state()[0] == NULL and e["name"].state() == (VALUE, "")
    qtbot.keyClicks(e["city"].input, "Oslo")
    assert e["city"].state() == (VALUE, "Oslo")
    e["city"].null_box.click()
    assert e["city"].state() == (NULL, "")
    e["city"].null_box.click()
    assert e["city"].state() == (VALUE, "Oslo")  # unticking brings the text back
    e["created_at"].input.setText("2024-01-01 08:30:00")
    e["created_at"]._pick_date(QDate(2025, 12, 24))
    assert e["created_at"].state() == (VALUE, "2025-12-24 08:30:00")
    database.close()


def test_decimal_column_round_trip(qtbot, window, demo):
    open_table(qtbot, window, "products")
    window.grid.selectRow(column(window, "sku").index("MUG-01"))

    def edit(dialog):
        dialog.editors["price"].input.setText("15.255")
        dialog.save_button.click()
        assert "2 decimal places" in dialog.editors["price"].error.text()
        dialog.editors["price"].input.setText("15.25")
        dialog.save_button.click()

    failures = with_dialog(qtbot, RowDialog, edit)
    window.edit_button.click()
    qtbot.waitUntil(
        lambda: demo.sql("SELECT price FROM products WHERE sku='MUG-01'") == ((Decimal("15.25"),),)
    )
    idle(qtbot, window)
    assert not failures
