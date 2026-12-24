"""Linux: what Qt hears over the film, sent on to libvlc once and no more."""

from __future__ import annotations

import ctypes
import struct
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QWidget

from wti_player.ui import film_pointer, linux
from wti_player.ui.film_pointer import MOVED, PRESSED, RELEASED, FilmPointer


class _Window(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.video = QWidget(self)
        self.video.native_handle = lambda: 0x20001E
        self.video.devicePixelRatioF = lambda: 1.5
        self.full, self.moves = False, 0

    def isFullScreen(self) -> bool:
        return self.full

    def pointer_moved(self) -> None:
        self.moves += 1


@pytest.fixture
def window(qapp):
    made = _Window()
    made.pointer = FilmPointer(made)
    made.sent = []
    made.pointer._sender = SimpleNamespace(
        send=lambda window, packed: made.sent.append((window, packed)), close=lambda: None
    )
    yield made
    made.pointer.close()


def touch(
    widget: QWidget, kind: QEvent.Type, x: float = 40, y: float = 20, *, button=Qt.MouseButton.LeftButton
) -> None:
    if kind == QEvent.Type.MouseMove:
        button = Qt.MouseButton.NoButton
    place = QPointF(x, y)
    QApplication.sendEvent(
        widget, QMouseEvent(kind, place, place, button, button, Qt.KeyboardModifier.NoModifier)
    )


def test_movement_and_clicks_are_sent_on_in_the_screens_own_pixels(window) -> None:
    for kind in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        touch(window.video, kind)
    assert window.sent == [
        (0x20001E, film_pointer.event(kind, 0x20001E, 60, 30)) for kind in (MOVED, PRESSED, RELEASED)
    ]


def test_an_event_is_the_thirty_two_bytes_x11_knows() -> None:
    packed = film_pointer.event(PRESSED, 7, 60, -1)
    assert len(packed) == 32
    assert packed[:2] == bytes((PRESSED, 1)), "the left button"
    assert struct.unpack_from("<I", packed, 12) == (7,)
    assert struct.unpack_from("<hh", packed, 24) == (60, -1)
    assert film_pointer.event(MOVED, 7, 0, 0)[1] == 0


def test_a_double_click_is_the_windows_alone(window) -> None:
    # libvlc has a full screen of its own, and it would answer too.
    touch(window.video, QEvent.Type.MouseButtonDblClick)
    assert window.sent == []


@pytest.mark.parametrize("button", ["RightButton", "MiddleButton", "BackButton", "ForwardButton"])
def test_no_other_button_is_taken_for_the_left_one(window, button) -> None:
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        touch(window.video, kind, button=getattr(Qt.MouseButton, button))
    assert window.sent == []


def test_the_film_hears_a_pointer_with_no_button_down(window) -> None:
    assert window.video.hasMouseTracking()


def test_the_bar_comes_back_in_full_screen_only(window, monkeypatch) -> None:
    # One listener does this, for the film and the bar and the panel alike.
    place = [QPoint(10, 10)]
    monkeypatch.setattr(linux, "QCursor", SimpleNamespace(pos=lambda: place[0]))
    window.setGeometry(0, 0, 200, 100)
    touches = linux.LinuxTouches(window)

    def moved_to(x: int) -> int:
        window.moves, place[0] = 0, QPoint(x, 10)
        touch(window.video, QEvent.Type.MouseMove)
        touches.tick()
        return window.moves

    assert moved_to(20) == 0
    window.full = True
    assert moved_to(30) == 1
    assert moved_to(30) == 0, "at rest"
    assert moved_to(5000) == 0, "on another screen"


@pytest.mark.parametrize("kind", [PRESSED, RELEASED, MOVED])
def test_what_was_sent_does_not_come_round_again(qapp, kind) -> None:
    def taken_away(first: int) -> bool:
        message = ctypes.create_string_buffer(bytes((first,)) + bytes(31))
        return film_pointer._NotTwice().nativeEventFilter(b"xcb_generic_event_t", ctypes.addressof(message))[0]

    assert taken_away(kind | 0x80)
    assert not taken_away(kind), "a hand on the mouse"
    assert not taken_away(12 | 0x80), "anything else"


def test_nothing_is_sent_once_the_window_is_closing(window) -> None:
    window.pointer.close()
    touch(window.video, QEvent.Type.MouseMove)
    assert window.sent == []
