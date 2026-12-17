"""Marshal standard-library Future completions onto the Qt UI thread."""

from concurrent.futures import Future
from functools import partial
from threading import Lock
from typing import Callable

from PyQt6.QtCore import QObject, pyqtSignal


CompletionHandler = Callable[[object | None, Exception | None], None]


class FutureBridge(QObject):
    completed = pyqtSignal(object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._closed = False
        self._lock = Lock()

    def watch(self, future: Future, handler: CompletionHandler) -> None:
        future.add_done_callback(partial(self._emit_completion, handler))

    def _emit_completion(self, handler: CompletionHandler, future: Future) -> None:
        with self._lock:
            if not self._closed:
                self.completed.emit(handler, future)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
