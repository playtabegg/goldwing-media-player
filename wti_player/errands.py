"""Slow work for the window, that never speaks to a window that has gone.

Asking a drive what is in it, opening its tray and copying a file off a disc
all take as long as the drive takes, and a person may quit in the middle. A
worker that then hands its answer to the window hands it to memory that has
been freed, and the program goes down on its way out.

So the worker speaks to this. Once the window has closed nothing more is said,
and a drive that never answers cannot keep the program running either: Qt's
own pool is waited for when a program ends, and these threads are not.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, Qt, pyqtSignal

log = logging.getLogger(__name__)

#: Every one ever made, which is one to a window. The last hold on a Qt object
#: must not be a worker's, or the object is taken apart on the wrong thread.
_kept: list[Errands] = []


class Errands(QObject):
    """Runs work on a thread of its own and hands the answer back on this one."""

    _back = pyqtSignal(int, object)

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        #: Set once the window has closed. Work that can stop early asks this.
        self.over = False
        #: Who is waiting for which answer. Kept here and never on the worker's
        #: thread, which could otherwise be the last to let go of the window.
        self._waiting: dict[int, Callable[[Any], None]] = {}
        self._number = 0
        self._worth_a_wait: list[threading.Thread] = []
        self._back.connect(self._hand_over, Qt.ConnectionType.QueuedConnection)
        _kept.append(self)

    def run(
        self, work: Callable[[], Any], done: Callable[[Any], None], *, worth_a_wait: bool = False
    ) -> None:
        """``done`` gets what ``work`` returned, or ``None`` when ``work`` raised.

        ``work`` must not hold the window. ``worth_a_wait`` is for work somebody
        asked for, which :meth:`wait` gives a moment to finish.
        """
        self._number += 1
        number = self._number
        self._waiting[number] = done

        def go() -> None:
            try:
                answer = work()
            except OSError:
                answer = None
            except Exception:
                log.exception("something the window asked for failed")
                answer = None
            with self._lock:
                if not self.over:
                    self._back.emit(number, answer)

        thread = threading.Thread(target=go, name="goldwing-errand", daemon=True)
        if worth_a_wait:
            self._worth_a_wait = [one for one in self._worth_a_wait if one.is_alive()]
            self._worth_a_wait.append(thread)
        thread.start()

    def _hand_over(self, number: int, answer: Any) -> None:
        done = self._waiting.pop(number, None)
        if done is not None:
            done(answer)

    def stop_listening(self) -> None:
        """Nothing is handed over from here on, whatever is still out."""
        with self._lock:
            self.over = True
        self._waiting.clear()

    def wait(self, seconds: float) -> None:
        """Up to this long, for what was worth waiting for."""
        deadline = time.monotonic() + seconds
        for thread in self._worth_a_wait:
            thread.join(max(0.0, deadline - time.monotonic()))


__all__ = ["Errands"]
