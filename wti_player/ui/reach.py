"""Controls that are drawn by hand, found by VoiceOver and by the keyboard.

A row on the shelf, the timeline and the volume bar are painted rather than
assembled, and Qt tells a Mac nothing at all about a bare widget: VoiceOver
passed over them, and Tab did too. So here they stand on Qt's own button and
its own slider, which bring a role, a name, a value and the keyboard with
them, and go on painting themselves exactly as before.

Which one they stand on is settled when the program starts, by
:mod:`wti_player.repairs`. Without the repairs they are the bare widgets they
have always been.
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QAbstractButton, QAbstractSlider, QApplication, QComboBox, QWidget

from .. import repairs
from . import theme

_KEYS_OF_ITS_OWN = (
    Qt.KeyboardModifier.ControlModifier
    | Qt.KeyboardModifier.MetaModifier
    | Qt.KeyboardModifier.AltModifier
    | Qt.KeyboardModifier.ShiftModifier
)


class SpokenBar(QAbstractSlider):
    """A bar with a place in it, counted in hundredths so that a number read
    aloud means something: "40", and not a count of milliseconds.

    :meth:`say` is the Player telling the bar where things are. ``moved`` is a
    person moving the bar without the pointer, and never an echo of ``say``.
    """

    moved = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOrientation(Qt.Orientation.Horizontal)
        self.setRange(0, 100)
        # Tab reaches the bar and a click does not, as with a Mac's buttons:
        # the keys a film is played with stay where they were.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._being_told = False
        self.valueChanged.connect(self._on_value)

    def say(self, percent: int, words: str = "") -> None:
        self._being_told = True
        self.setValue(percent)
        self._being_told = False
        if words and words != self.accessibleDescription():
            self.setAccessibleDescription(words)

    def _on_value(self, percent: int) -> None:
        if not self._being_told:
            self.moved.emit(percent)

    # A slider keeps the arrow keys and the wheel for itself. The arrows skip
    # and set the volume wherever the keyboard is, and the wheel does nothing
    # over a bar, so both go on to the window.

    def keyPressEvent(self, event) -> None:
        event.ignore()

    def wheelEvent(self, event) -> None:
        event.ignore()


#: What the timeline and the volume bar are, and what a row on Home is.
BarBase = SpokenBar if repairs.ON else QWidget
RowBase = QAbstractButton if repairs.ON else QWidget


def make_pressable(row: QWidget, words: str, press: Callable[[], None]) -> None:
    """Give a row its name and its press, when a row is a button."""
    if not isinstance(row, QAbstractButton):
        return
    row.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    name_plainly(row, words)
    row.clicked.connect(lambda: press())


def name_plainly(widget: QWidget, words: str, more: str = "") -> None:
    """What VoiceOver calls a control.

    The description is what it reads first, and Qt fills an empty one in with
    the tooltip: a row was its folder's whole path, and a button a paragraph.
    ``more`` is read afterwards, to somebody who waits for it.
    """
    widget.setAccessibleName(words)
    widget.setAccessibleDescription(words)
    if more:
        widget.setWhatsThis(more)


def paint_focus(painter: QPainter, area: QRectF) -> None:
    """The mark that says the keyboard is here, in the colour every button uses."""
    painter.setPen(QPen(QColor(theme.BRASS), 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)


class KeysPress(QObject):
    """Space and Return press the button the keyboard is on.

    Space is also the Play menu's own key, and a menu gets its keys before a
    button does. Qt asks the focused widget first whether it wants the key,
    and a button never says so. This answers for it. Everywhere else Space
    goes on to the menu, and plays and pauses.

    It listens to one widget at a time, the one with the focus, so nothing is
    added to the thousands of events a film brings with it.
    """

    _SPACE = Qt.Key.Key_Space
    _RETURN = (Qt.Key.Key_Return, Qt.Key.Key_Enter)

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self._on: QWidget | None = None
        self._clicked: QWidget | None = None
        application = QApplication.instance()
        if isinstance(application, QApplication):
            application.focusChanged.connect(self._focus_moved)

    def _focus_moved(self, old: QWidget | None, new: QWidget | None) -> None:
        if self._on is not None and not sip.isdeleted(self._on):
            self._on.removeEventFilter(self)
        self._on = None
        if new is None:
            return  # Another program is in front. The focus comes back to where it was.
        # A press of the mouse can bring the focus with it, on systems where
        # it does that. Whoever clicked Mute still means the film by Space,
        # and still does after a look at another program.
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._clicked = new
        elif not (old is None and new is self._clicked):
            self._clicked = None
        if not repairs.ON or not isinstance(new, (QAbstractButton, QComboBox)):
            return
        if new is not self._clicked and self._window.isAncestorOf(new) and new.window() is self._window:
            self._on = new
            new.installEventFilter(self)

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if event is None or event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False
        key = event.key()  # type: ignore[attr-defined]
        if key != self._SPACE and key not in self._RETURN:
            return False
        if event.modifiers() & _KEYS_OF_ITS_OWN:  # type: ignore[attr-defined]
            return False
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if key == self._SPACE:
            return False  # The button's own key, once it is let through.
        if not event.isAutoRepeat():  # type: ignore[attr-defined]
            if isinstance(watched, QAbstractButton):
                watched.click()
            elif isinstance(watched, QComboBox):
                watched.showPopup()
        return True


__all__ = [
    "BarBase",
    "KeysPress",
    "RowBase",
    "SpokenBar",
    "make_pressable",
    "name_plainly",
    "paint_focus",
]
