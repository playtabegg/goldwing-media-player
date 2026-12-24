"""The desktop under a test: what would have opened a file, a folder or an address.

On Windows and a Mac the window asks Qt and has its answer at once. On Linux
another thread asks the desktop, so a test waits for the answer.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any


def opens_with(monkeypatch, opener: Callable[[Any], bool]) -> Callable[[Any], None]:
    """``opener`` gets every ``QUrl`` the window hands over. Call what comes back, with the window."""
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWidgets import QApplication

    from wti_player import outside
    from wti_player.ui import main_window

    if sys.platform != "linux":
        monkeypatch.setattr(main_window.QDesktopServices, "openUrl", opener)
        return lambda _window: None
    monkeypatch.setattr(outside, "open_outside", lambda address: opener(QUrl(address)))

    def answered(window: Any) -> None:
        deadline = time.monotonic() + 10
        while window._errands._waiting:
            assert time.monotonic() < deadline, "the desktop never answered"
            QApplication.processEvents()
            time.sleep(0.01)

    return answered
