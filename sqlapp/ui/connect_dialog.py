from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from .. import settings as store
from ..db import ConnectionSettings, Database, DatabaseError
from ..worker import Worker

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConnectDialog(QDialog):
    """Asks for connection details. After it is accepted, `database` is connected."""

    def __init__(self, worker: Worker, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Connect to a database")
        self.setMinimumWidth(460)
        self.database: Database | None = None
        self._worker = worker
        self._busy = False

        self.saved = QComboBox()
        self.forget = QPushButton("Forget")
        self.forget.setToolTip("Remove this saved connection and its password")
        self.host = QLineEdit("127.0.0.1")
        self.port = QSpinBox(minimum=1, maximum=65535, value=3306)
        self.port.setGroupSeparatorShown(False)
        self.user = QLineEdit()
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.database_name = QLineEdit()
        self.remember = QCheckBox("Remember password on this computer")
        self.tls = QCheckBox("Require an encrypted connection (TLS)")
        self.ca_file = QLineEdit(placeholderText="Optional: certificate file (.pem)")
        self.browse = QPushButton("Browse…")
        self.notice = QLabel(wordWrap=True)
        self.notice.setObjectName("hint")
        self.status = QLabel(wordWrap=True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.status.setTextFormat(Qt.TextFormat.PlainText)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._saved_row = _row(self.saved, self.forget)
        form.addRow("Saved", self._saved_row)
        form.addRow("Host", self.host)
        form.addRow("Port", self.port)
        form.addRow("User", self.user)
        form.addRow("Password", self.password)
        form.addRow("", self.remember)
        form.addRow("Database", self.database_name)
        form.addRow("", self.tls)
        self._ca_row = _row(self.ca_file, self.browse)
        form.addRow("", self._ca_row)
        self._form = form

        self.test_button = QPushButton("Test connection")
        self.cancel_button = QPushButton("Cancel")
        self.connect_button = QPushButton("Connect", default=True)
        self.connect_button.setObjectName("primary")
        self.test_button.setAutoDefault(False)
        self.cancel_button.setAutoDefault(False)
        self.forget.setAutoDefault(False)
        self.browse.setAutoDefault(False)
        buttons = QHBoxLayout()
        buttons.addWidget(self.test_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.connect_button)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.notice)
        layout.addWidget(self.status)
        layout.addStretch()
        layout.addLayout(buttons)

        self.saved.activated.connect(self._fill_from_saved)
        self.forget.clicked.connect(self._forget)
        self.browse.clicked.connect(self._browse)
        self.tls.toggled.connect(self._update_notice)
        self.host.textChanged.connect(self._update_notice)
        for field in (self.host, self.user, self.password, self.database_name, self.ca_file):
            field.textChanged.connect(self.status.clear)  # the last result no longer applies
        self.port.valueChanged.connect(self.status.clear)
        self.tls.toggled.connect(self.status.clear)
        self.test_button.clicked.connect(lambda: self._start(test_only=True))
        self.connect_button.clicked.connect(lambda: self._start(test_only=False))
        self.cancel_button.clicked.connect(self.reject)

        self._load_saved()
        self._update_notice()

    def settings(self) -> ConnectionSettings:
        return ConnectionSettings(
            host=self.host.text().strip(),
            port=self.port.value(),
            user=self.user.text().strip(),
            password=self.password.text(),
            database=self.database_name.text().strip(),
            use_tls=self.tls.isChecked(),
            ca_file=self.ca_file.text().strip() if self.tls.isChecked() else "",
        )

    def _load_saved(self) -> None:
        self.saved.clear()
        for connection in store.load_connections():
            self.saved.addItem(connection.label, connection)
        self._form.setRowVisible(self._saved_row, self.saved.count() > 0)
        if self.saved.count():
            self._fill_from_saved()

    def _fill_from_saved(self) -> None:
        connection: ConnectionSettings = self.saved.currentData()
        self.host.setText(connection.host)
        self.port.setValue(connection.port)
        self.user.setText(connection.user)
        self.database_name.setText(connection.database)
        self.tls.setChecked(connection.use_tls)
        self.ca_file.setText(connection.ca_file)
        password = store.load_password(connection)
        self.password.setText(password or "")
        self.remember.setChecked(password is not None)
        (self.connect_button if password is not None else self.password).setFocus()

    def _forget(self) -> None:
        store.forget_connection(self.saved.currentData())
        self.password.clear()
        self.remember.setChecked(False)
        self._load_saved()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Certificate file", "", "Certificates (*.pem *.crt *.cer);;All files (*)"
        )
        if path:
            self.ca_file.setText(path)

    def _update_notice(self) -> None:
        self._form.setRowVisible(self._ca_row, self.tls.isChecked())
        remote = self.host.text().strip().lower() not in _LOCAL_HOSTS
        self.notice.setText(
            "This server is on another computer. Without TLS, the connection may not be "
            "encrypted and the server's identity isn't checked."
        )
        self.notice.setVisible(remote and not self.tls.isChecked())

    def _start(self, test_only: bool) -> None:
        settings = self.settings()
        missing = [
            name
            for name, value in (
                ("host", settings.host), ("user", settings.user), ("database", settings.database)
            )
            if not value
        ]
        if missing:
            self._show(f"Fill in: {', '.join(missing)}.", error=True)
            return
        database = Database(settings)
        self._set_busy(True)
        self._show("Connecting…")

        def connect() -> str:
            version = database.connect()
            if test_only:
                database.close()
            return version

        def connected(version: str) -> None:
            self._set_busy(False)
            if test_only:
                self._show(f"Connection works. Server version: {version}")
                return
            self._remember(settings)
            self.database = database
            self.accept()

        def failed(error: DatabaseError) -> None:
            self._set_busy(False)
            self._show(str(error), error=True)

        self._worker.run(connect, connected, failed)

    def _remember(self, settings: ConnectionSettings) -> None:
        store.save_connection(settings)
        if not self.remember.isChecked():
            store.delete_password(settings)
        elif not store.save_password(settings):
            QMessageBox.warning(
                self, "Password not saved",
                "This computer has no available password store, so you'll need to type the "
                "password again next time.",
            )

    def _show(self, text: str, error: bool = False) -> None:
        self.status.setObjectName("error" if error else "hint")
        self.status.style().polish(self.status)
        self.status.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (self.test_button, self.connect_button, self.cancel_button):
            widget.setEnabled(not busy)

    def reject(self) -> None:
        if not self._busy:  # attempts end within the 10 second connect timeout
            super().reject()


def _row(*widgets: QWidget) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    for index, widget in enumerate(widgets):
        layout.addWidget(widget, 1 if index == 0 else 0)
    return holder
