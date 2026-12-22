"""Runs database calls one at a time on a background thread."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from .db import DatabaseError


class Worker(QObject):
    busy_changed = Signal(bool)
    _finished = Signal(int, object, object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._callbacks: dict[int, tuple[Callable, Callable]] = {}
        self._next_id = 0
        self._stopped = False
        self._finished.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._thread = threading.Thread(target=self._loop, name="database", daemon=True)
        self._thread.start()

    def run(
        self,
        job: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[DatabaseError], None],
    ) -> None:
        """Queue `job`. One of the callbacks then runs on the UI thread."""
        self._next_id += 1
        self._callbacks[self._next_id] = (on_success, on_error)
        if len(self._callbacks) == 1:
            self.busy_changed.emit(True)
        self._jobs.put((self._next_id, job))

    def stop(self, last_job: Callable[[], Any] | None = None) -> None:
        """Finish up, waiting briefly. A query that is still running is abandoned."""
        self._stopped = True
        self._callbacks.clear()
        if last_job is not None:
            self._jobs.put((0, last_job))
        self._jobs.put(None)
        self._thread.join(timeout=2)

    def _loop(self) -> None:
        while (item := self._jobs.get()) is not None:
            job_id, job = item
            if self._stopped and job_id:
                continue
            result, error = None, None
            try:
                result = job()
            except DatabaseError as exc:
                error = exc
            except Exception as exc:  # a bug, but the user must still hear about it
                error = DatabaseError(f"Unexpected error: {type(exc).__name__}: {exc}")
            if not self._stopped:
                self._finished.emit(job_id, result, error)

    @Slot(int, object, object)
    def _deliver(self, job_id: int, result: Any, error: DatabaseError | None) -> None:
        callbacks = self._callbacks.pop(job_id, None)
        if callbacks is None:
            return
        if not self._callbacks:
            self.busy_changed.emit(False)
        on_success, on_error = callbacks
        if error is None:
            on_success(result)
        else:
            on_error(error)
