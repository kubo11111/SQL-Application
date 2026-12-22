"""Start the application: python -m sqlapp"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from sqlapp.ui.connect_dialog import ConnectDialog
from sqlapp.ui.main_window import MainWindow
from sqlapp.ui.style import apply_style
from sqlapp.worker import Worker


def _report_crash(kind, value, trace) -> None:
    """Without a console window an unexpected error would otherwise go unseen."""
    details = "".join(traceback.format_exception(kind, value, trace))
    if sys.stderr:
        sys.stderr.write(details)
    box = QMessageBox(QMessageBox.Icon.Critical, "SQL Application",
                      "Something went wrong inside the application.")
    box.setDetailedText(details)
    box.exec()


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName("SQL Application")
    app.setApplicationName("SQL Application")
    apply_style(app)
    sys.excepthook = _report_crash

    worker = Worker()
    dialog = ConnectDialog(worker)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        worker.stop()
        return 0
    window = MainWindow(worker, dialog.database)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
