"""Linux: the pointer over the film.

X11 gives a movement or a click to one of the two that wait for it on the same
window, and that is Qt. So Goldwing hears them all, and libvlc none. A double
click fills the screen, as it should. But a Blu-ray's menu would never light the
button under the pointer, and a click there would do nothing.

So what Qt hears over the film is sent on to libvlc, as the same event once
more. X11 marks what one program sends to another. Qt sees those too, and here
they are taken away from it again, or every click would be two.
"""

from __future__ import annotations

import ctypes
import struct
from typing import Any

from PyQt6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QEvent, QObject, QPointF, Qt
from PyQt6.QtGui import QGuiApplication

#: The three kinds of X11 event, and the mark on one that a program sent.
PRESSED, RELEASED, MOVED = 4, 5, 6
_SENT = 0x80

#: Whoever listens for this on a window gets it. libvlc does, for every film.
_LISTENS_FOR_MOVEMENT = 0x40

_KINDS = {
    QEvent.Type.MouseMove: MOVED,
    QEvent.Type.MouseButtonPress: PRESSED,
    QEvent.Type.MouseButtonRelease: RELEASED,
}


def event(kind: int, window: int, x: int, y: int) -> bytes:
    """One X11 event, as the 32 bytes that travel. The left button, or none."""
    button = 0 if kind == MOVED else 1
    return struct.pack("<BBHIIIIhhhhHBx", kind, button, 0, 0, 0, window, 0, x, y, x, y, 0, 1)


class _Sender:
    """A line to the X11 server. Qt's own is not to be touched from outside."""

    def __init__(self) -> None:
        xcb = self._xcb = ctypes.CDLL("libxcb.so.1")
        pointer, number = ctypes.c_void_p, ctypes.c_uint32
        xcb.xcb_connect.restype = pointer
        xcb.xcb_connect.argtypes = [ctypes.c_char_p, pointer]
        xcb.xcb_send_event.argtypes = [pointer, ctypes.c_uint8, number, number, ctypes.c_char_p]
        xcb.xcb_flush.argtypes = [pointer]
        xcb.xcb_disconnect.argtypes = [pointer]
        self._connection = xcb.xcb_connect(None, None)

    def send(self, window: int, packed: bytes) -> None:
        self._xcb.xcb_send_event(self._connection, 0, window, _LISTENS_FOR_MOVEMENT, packed)
        self._xcb.xcb_flush(self._connection)

    def close(self) -> None:
        self._xcb.xcb_disconnect(self._connection)


class _NotTwice(QAbstractNativeEventFilter):
    """Takes what another program sent, or this one, away from Qt."""

    def nativeEventFilter(self, _kind: Any, message: Any) -> tuple[bool, int]:
        first = ctypes.c_uint8.from_address(int(message)).value
        return first in (PRESSED | _SENT, RELEASED | _SENT, MOVED | _SENT), 0


class FilmPointer(QObject):
    """One of these to a window."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._video = window.video
        self._sender: _Sender | None = None
        self._not_twice: _NotTwice | None = None
        # Without this Qt says nothing about a pointer that has no button down.
        self._video.setMouseTracking(True)
        self._video.installEventFilter(self)
        # The platform the tests run on has no X11 to send anything through.
        if QGuiApplication.platformName() == "xcb":
            self._sender = _Sender()
            self._not_twice = _NotTwice()
            QCoreApplication.instance().installNativeEventFilter(self._not_twice)

    def eventFilter(self, _watched: QObject | None, heard: QEvent | None) -> bool:
        kind = None if heard is None else _KINDS.get(heard.type())
        if kind is None:
            return False
        if kind != MOVED and heard.button() != Qt.MouseButton.LeftButton:  # type: ignore[union-attr]
            return False  # A menu knows one button only, and so does libvlc.
        self._tell_libvlc(kind, heard.position())  # type: ignore[union-attr]
        return False

    def _tell_libvlc(self, kind: int, place: QPointF) -> None:
        if self._sender is None:
            return
        scale = self._video.devicePixelRatioF()
        x, y = round(place.x() * scale), round(place.y() * scale)
        self._sender.send(self._video.native_handle(), event(kind, self._video.native_handle(), x, y))

    def close(self) -> None:
        self._video.removeEventFilter(self)
        if self._not_twice is not None:
            QCoreApplication.instance().removeNativeEventFilter(self._not_twice)
            self._not_twice = None
        if self._sender is not None:
            self._sender.close()
            self._sender = None


__all__ = ["FilmPointer"]
