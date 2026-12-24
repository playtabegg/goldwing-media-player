"""When the screen may go to sleep.

A film keeps the screen on, an album keeps only the computer on, and nothing is
held once playback stops. A DVD's menu goes round for as long as nobody touches
it, and that is what a screen goes to sleep for.

Left alone, libvlc keeps a Windows screen on for anything with a picture, a
menu too, and one on Linux as well. So the engine is told to leave the screen
to this.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any

from ..engine.base import PlaybackState

SCREEN = "screen"
MACHINE = "machine"

#: ``SetThreadExecutionState``: until it is said again, the machine, the screen.
_UNTIL_SAID_AGAIN = 0x80000000
_THE_MACHINE = 0x00000001
_THE_SCREEN = 0x00000002


def what_to_hold(window: Any, state: PlaybackState) -> str:
    """``SCREEN``, ``MACHINE``, or ``""`` for nothing."""
    if state is not PlaybackState.PLAYING or window._dvd_menu is not None:
        return ""
    return SCREEN if window._has_picture() else MACHINE


class WindowsAwake:
    """Keeps a Windows computer from sleeping while something is playing.

    Windows ties what is held to the thread that asked. So this belongs to the
    window's thread, and all of it goes when the program does.
    """

    def __init__(self) -> None:
        self.holding = ""
        self._kernel: Any = ctypes.WinDLL("kernel32") if sys.platform == "win32" else None
        if self._kernel is not None:
            self._kernel.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
            self._kernel.SetThreadExecutionState.restype = ctypes.c_uint32

    def hold(self, what: str) -> None:
        if what == self.holding or self._kernel is None:
            return
        flags = _UNTIL_SAID_AGAIN
        if what:
            flags |= _THE_MACHINE
        if what == SCREEN:
            flags |= _THE_SCREEN
        # What was held before comes back. Nought is no.
        if self._kernel.SetThreadExecutionState(flags):
            self.holding = what


def for_this_system() -> Any:
    """Who holds it here. ``None`` on a Mac, whose window has a half of its own for this."""
    if sys.platform == "win32":
        return WindowsAwake()
    if sys.platform == "linux":
        from .linux import Awake

        return Awake()
    return None


__all__ = ["MACHINE", "SCREEN", "WindowsAwake", "for_this_system", "what_to_hold"]
