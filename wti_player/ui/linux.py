"""What Linux needs from the window that Windows and a Mac do not.

Keeping the screen awake and pointing at a file are asked for over D-Bus, of
whichever desktop is there. And nobody tells the window that the pointer moved
over a film, so the window looks for itself.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject
from PyQt6.QtGui import QCursor

from ..outside import address_of
from ..version import APP_NAME
from . import awake

log = logging.getLogger(__name__)

#: Asked for by name and not imported, or PyInstaller would see it and pack
#: this part of Qt for Windows as well. On Linux it packs it without being told.
QT_DBUS = "PyQt6.QtDBus"


# -- the desktop's own services ---------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One question for a program on the session bus."""

    service: str
    path: str
    interface: str
    method: str
    arguments: tuple[Any, ...] = ()


class Number(int):
    """A number D-Bus wants without a sign."""


Heard = Callable[["list[Any] | None"], None]


class Bus:
    """The session bus. Answers come later, on the window's thread; ``None`` is no."""

    def __init__(self) -> None:
        self._kit: Any = None
        self._bus: Any = None
        self._out: set[Any] = set()
        try:
            self._kit = importlib.import_module(QT_DBUS)
        except ImportError:
            return
        self._bus = self._kit.QDBusConnection.sessionBus()

    def ask(self, call: Call, heard: Heard) -> None:
        if self._bus is None or not self._bus.isConnected():
            heard(None)
            return
        kit = self._kit
        message = kit.QDBusMessage.createMethodCall(call.service, call.path, call.interface, call.method)
        message.setArguments([self._ready(value) for value in call.arguments])
        waiting = kit.QDBusPendingCallWatcher(self._bus.asyncCall(message))
        self._out.add(waiting)

        def answered(done: Any) -> None:
            self._out.discard(waiting)
            reply = kit.QDBusPendingReply(done).reply()
            said_no = reply.type() == kit.QDBusMessage.MessageType.ErrorMessage
            if said_no:
                log.info("%s %s: %s", call.service, call.method, reply.errorMessage())
            heard(None if said_no else reply.arguments())
            waiting.deleteLater()

        waiting.finished.connect(answered)

    def _ready(self, value: Any) -> Any:
        if not isinstance(value, Number):
            return value
        from PyQt6.QtCore import QMetaType

        argument = self._kit.QDBusArgument()
        argument.add(int(value), QMetaType.Type.UInt.value)
        return argument


def show_in_files(path: Path, bus: Any, otherwise: Callable[[], None]) -> None:
    """The file manager, open at ``path`` with ``path`` chosen."""
    files = "org.freedesktop.FileManager1"
    bus.ask(
        Call(files, "/org/freedesktop/FileManager1", files, "ShowItems", ([address_of(path)], "")),
        lambda answer: otherwise() if answer is None else None,
    )


# -- staying awake ----------------------------------------------------------------

_SAVER = "org.freedesktop.ScreenSaver"
_SESSION = "org.gnome.SessionManager"
_POWER = "org.freedesktop.PowerManagement"
_PORTAL = "org.freedesktop.portal"
#: GNOME's numbers, and the portal's.
_NO_SUSPEND, _NO_IDLE = 4, 8


@dataclass(frozen=True)
class Way:
    """One way to hold something, and how to let go of it with the answer that came."""

    ask: Call
    let_go: Callable[[Any], Call]


def _by_number(service: str, path: str, interface: str) -> Way:
    return Way(
        Call(service, path, interface, "Inhibit", (APP_NAME, "Playing")),
        lambda answer: Call(service, path, interface, "UnInhibit", (Number(answer),)),
    )


def _by_session(what: int) -> Way:
    path = "/org/gnome/SessionManager"
    return Way(
        Call(_SESSION, path, _SESSION, "Inhibit", (APP_NAME, Number(0), "Playing", Number(what))),
        lambda answer: Call(_SESSION, path, _SESSION, "Uninhibit", (Number(answer),)),
    )


def _by_portal(what: int) -> Way:
    desktop = f"{_PORTAL}.Desktop"
    return Way(
        Call(
            desktop, "/org/freedesktop/portal/desktop", f"{_PORTAL}.Inhibit", "Inhibit",
            ("", Number(what), {"reason": "Playing"}),
        ),
        # What came back is where the request lives: an object path, or its text.
        lambda answer: Call(
            desktop, answer if isinstance(answer, str) else answer.path(), f"{_PORTAL}.Request", "Close"
        ),
    )


#: In this order. The first that says yes is the one. The portal is last
#: because it always says yes: on GNOME it was heard saying so to a program
#: that GNOME then turned away.
WAYS: dict[str, tuple[Way, ...]] = {
    awake.SCREEN: (
        _by_number(_SAVER, "/org/freedesktop/ScreenSaver", _SAVER),
        _by_session(_NO_IDLE | _NO_SUSPEND),
        _by_portal(_NO_IDLE | _NO_SUSPEND),
    ),
    awake.MACHINE: (
        _by_session(_NO_SUSPEND),
        _by_number(_POWER, "/org/freedesktop/PowerManagement/Inhibit", f"{_POWER}.Inhibit"),
        _by_portal(_NO_SUSPEND),
    ),
}


class Awake:
    """Keeps the computer from sleeping while something is playing.

    A desktop drops what a program held when the program goes, so a crash
    never leaves a screen that will not sleep. Where nobody can be asked,
    nothing is held and nothing is said.
    """

    def __init__(self, bus: Any = None) -> None:
        #: What is wanted. The desktop may still be answering.
        self.holding = ""
        #: What the desktop has said yes to.
        self.held = ""
        self._bus = bus if bus is not None else Bus()
        self._turn = 0
        self._let_go: Call | None = None

    def hold(self, what: str) -> None:
        if what == self.holding:
            return
        self.holding, self.held = what, ""
        self._turn += 1
        let_go, self._let_go = self._let_go, None
        self._ask(self._turn, what, WAYS.get(what, ()))
        if let_go is not None:
            # After the asking, so there is no moment with nothing held.
            self._bus.ask(let_go, _nothing)

    def _ask(self, turn: int, what: str, ways: tuple[Way, ...]) -> None:
        if not ways:
            return
        way = ways[0]

        def heard(answer: list[Any] | None) -> None:
            if not answer:
                if turn == self._turn:
                    self._ask(turn, what, ways[1:])
                return
            let_go = way.let_go(answer[0])
            if turn != self._turn:
                # The film stopped before the desktop had answered.
                self._bus.ask(let_go, _nothing)
                return
            self.held, self._let_go = what, let_go

        self._bus.ask(way.ask, heard)


def _nothing(_answer: object) -> None:
    pass


# -- the window's own half --------------------------------------------------------


class LinuxTouches(QObject):
    """One of these to a window."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self.bus = Bus()
        self._pointer = QCursor.pos()

    def tick(self) -> None:
        """Four times a second: has the pointer moved over a film that fills the screen?"""
        now = QCursor.pos()
        if now != self._pointer:
            self._pointer = now
            if self._window.isFullScreen() and self._window.frameGeometry().contains(now):
                self._window.pointer_moved()


__all__ = ["Awake", "Bus", "Call", "LinuxTouches", "Number", "show_in_files"]
