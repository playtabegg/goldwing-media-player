"""What makes the window a Mac's window.

Everything here is something Windows does for a program, or does in another
way: keeping the screen awake through a film, the play key on the keyboard,
what Control Center says is playing, the pointer in full screen, and a disc
image double-clicked in Finder. :mod:`.main_window` makes one of these on a
Mac and nothing else in the Player knows this file is here.

The media key half needs Apple's MediaPlayer framework by way of pyobjc. A
checkout without it plays discs all the same.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal
from PyQt6.QtGui import QCursor, QGuiApplication

from ..engine.base import PlaybackState
from ..version import APP_NAME
from . import awake

log = logging.getLogger(__name__)


# -- staying awake ---------------------------------------------------------------


class Awake:
    """Keeps the Mac from sleeping while something is playing.

    A film keeps the screen on, an album keeps only the machine on, and
    nothing is held once playback stops. The system drops what is held when
    the program goes, so a crash never leaves a Mac that will not sleep.
    """

    SCREEN = "PreventUserIdleDisplaySleep"
    MACHINE = "PreventUserIdleSystemSleep"

    def __init__(self) -> None:
        self.holding = ""
        self._number = ctypes.c_uint32(0)
        self._kit: Any = None
        if sys.platform == "darwin":
            self._kit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
            self._core = ctypes.CDLL(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
            )
            self._core.CFStringCreateWithCString.restype = ctypes.c_void_p
            self._core.CFStringCreateWithCString.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32,
            ]
            self._core.CFRelease.argtypes = [ctypes.c_void_p]
            self._kit.IOPMAssertionCreateWithName.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
            ]
            self._kit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]

    def hold(self, what: str) -> None:
        """``SCREEN``, ``MACHINE``, or ``""`` for nothing."""
        if what == self.holding or self._kit is None:
            return
        if self.holding:
            self._kit.IOPMAssertionRelease(self._number.value)
            self.holding = ""
        if not what:
            return
        kind = self._core.CFStringCreateWithCString(None, what.encode(), 0x08000100)
        why = self._core.CFStringCreateWithCString(None, f"{APP_NAME} is playing".encode(), 0x08000100)
        # 255 is "on". Zero back is success.
        if self._kit.IOPMAssertionCreateWithName(kind, 255, why, ctypes.byref(self._number)) == 0:
            self.holding = what
        self._core.CFRelease(kind)
        self._core.CFRelease(why)


# -- the look of what macOS draws -------------------------------------------------


def be_dark() -> None:
    """The window is dark whatever the Mac is set to, so its title bar, menus and file panels are as well.

    Asked of the Mac and not of Qt, which can only do it from 6.8. The Intel
    app has an older one.
    """
    try:
        import AppKit
    except ImportError:
        return  # a checkout without the Mac extras follows the Mac's setting
    dark = AppKit.NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua")
    AppKit.NSApplication.sharedApplication().setAppearance_(dark)


# -- the media keys and Control Center -------------------------------------------


class MediaKeys(QObject):
    """The play, next and previous keys, and what Control Center shows.

    The Mac sends those keys to whichever program last said it was playing, so
    this says so while a disc plays and takes it back when it stops, and the
    keys go back to whoever had them.
    """

    pressed = pyqtSignal(str)
    sought = pyqtSignal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._framework: Any = None
        self._tried = False
        self._targets: list[tuple[Any, Any]] = []
        self._shown: dict[str, object] = {}

    def _ready(self) -> bool:
        """Loaded the first time something plays, so opening the window waits for nothing."""
        if self._tried:
            return self._framework is not None
        self._tried = True
        try:
            import MediaPlayer
        except ImportError:
            return False
        self._framework = MediaPlayer
        centre = MediaPlayer.MPRemoteCommandCenter.sharedCommandCenter()
        for command, name in (
            (centre.togglePlayPauseCommand(), "toggle"),
            (centre.playCommand(), "play"),
            (centre.pauseCommand(), "pause"),
            (centre.stopCommand(), "stop"),
            (centre.nextTrackCommand(), "next"),
            (centre.previousTrackCommand(), "previous"),
        ):
            self._targets.append((command, command.addTargetWithHandler_(self._handler(name))))
        moved = centre.changePlaybackPositionCommand()
        self._targets.append((moved, moved.addTargetWithHandler_(self._on_moved)))
        return True

    def _handler(self, name: str) -> Callable[[Any], int]:
        def pressed(_event: Any) -> int:
            self.pressed.emit(name)
            return 0  # MPRemoteCommandHandlerStatusSuccess

        return pressed

    def _on_moved(self, event: Any) -> int:
        self.sought.emit(int(event.positionTime() * 1000))
        return 0

    def show(self, *, title: str, artist: str, length_ms: int, at_ms: int, playing: bool) -> None:
        if not self._ready():
            return
        kit = self._framework
        info = {
            kit.MPMediaItemPropertyTitle: title,
            kit.MPNowPlayingInfoPropertyElapsedPlaybackTime: at_ms / 1000,
            kit.MPNowPlayingInfoPropertyPlaybackRate: 1.0 if playing else 0.0,
        }
        if artist:
            info[kit.MPMediaItemPropertyArtist] = artist
        if length_ms:
            info[kit.MPMediaItemPropertyPlaybackDuration] = length_ms / 1000
        centre = kit.MPNowPlayingInfoCenter.defaultCenter()
        centre.setNowPlayingInfo_(info)
        centre.setPlaybackState_(1 if playing else 2)

    def clear(self) -> None:
        if self._framework is None:
            return
        centre = self._framework.MPNowPlayingInfoCenter.defaultCenter()
        centre.setNowPlayingInfo_(None)
        centre.setPlaybackState_(3)

    def close(self) -> None:
        self.clear()
        for command, target in self._targets:
            command.removeTarget_(target)
        self._targets.clear()


# -- the mouse over the film -------------------------------------------------------


class FilmClicks(QObject):
    """The mouse over the picture, where libvlc's view and Qt's each miss half.

    On a Mac libvlc puts a view of its own over the one it was given. Qt never
    hears of a click that lands there, so a double-click would not fill the
    screen. And a Mac window tells nobody but Qt that the pointer moved, so a
    Blu-ray menu would never light the button under it, and a click on a button
    that is not lit does nothing.

    The Mac lets a program look at each event on its way in. This passes the
    movement on to the film's view, and takes the second click of a pair for
    itself. Everything anywhere else in the window goes on as it was.
    """

    double_clicked = pyqtSignal()

    def __init__(self, video: Any, wanted: Callable[[], bool], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._video, self._wanted = video, wanted
        self._monitor: Any = None
        try:
            import AppKit
            import objc
        except ImportError:
            return
        self._kit, self._objc = AppKit, objc
        self._monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            AppKit.NSEventMaskLeftMouseDown | AppKit.NSEventMaskMouseMoved, self._see
        )

    def _see(self, event: Any) -> Any:
        film = self._film_under(event)
        if film is None:
            return event
        pressed = event.type() == self._kit.NSEventTypeLeftMouseDown
        if pressed and event.clickCount() == 2 and self._wanted():
            self.double_clicked.emit()
            return None
        # Before a click as well: the first one after the window comes to the
        # front may land without the pointer having moved at all.
        film.mouseMoved_(event)
        return event

    def _film_under(self, event: Any) -> Any:
        """libvlc's view, when the event is on it. On ours itself, Qt says so in its own way."""
        window = event.window()
        if window is None:
            return None
        ours = self._objc.objc_object(c_void_p=int(self._video.winId()))
        if window != ours.window():
            return None
        frame = window.contentView().superview()
        hit = frame.hitTest_(event.locationInWindow()) if frame is not None else None
        if hit is None or hit == ours or not hit.isDescendantOf_(ours):
            return None
        return hit

    def close(self) -> None:
        if self._monitor is not None:
            self._kit.NSEvent.removeMonitor_(self._monitor)
            self._monitor = None


# -- the window's own half -------------------------------------------------------


class MacTouches(QObject):
    """One of these to a window. The window tells it what is happening."""

    #: How far the clock may be from where Control Center thinks it is.
    DRIFT_MS = 1500

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self.awake = Awake()
        self.keys = MediaKeys(self)
        self.keys.pressed.connect(self._on_key)
        self.keys.sought.connect(window.engine.seek)
        # Qt's screenless platform, which the tests run on, has no views to look at.
        self.clicks: FilmClicks | None = None
        if QGuiApplication.platformName() == "cocoa":
            self.clicks = FilmClicks(window.video, lambda: not window.in_menu, self)
            # Queued: the window changes size after the click is dealt with, not during.
            self.clicks.double_clicked.connect(
                window.toggle_fullscreen, Qt.ConnectionType.QueuedConnection
            )
        self._pointer = QCursor.pos()
        #: What Control Center was last told: the state, the title, and where
        #: the film was at which tick.
        self._told: tuple[object, ...] = ()
        self._told_at = (0, 0)

    def _on_key(self, name: str) -> None:
        from ..inputs.actions import PlayerAction

        window = self._window
        playing = window.engine.state is PlaybackState.PLAYING
        if name == "toggle" or (name == "play" and not playing) or (name == "pause" and playing):
            window.do(PlayerAction.PLAY_PAUSE)
        elif name == "stop":
            window.do(PlayerAction.STOP)
        elif name in ("next", "previous"):
            window.do(
                PlayerAction.NEXT_CHAPTER if name == "next" else PlayerAction.PREVIOUS_CHAPTER
            )

    def tick(self, elapsed_ms: int) -> None:
        """Four times a second, whatever is going on."""
        window = self._window
        state = window.engine.state
        self._stay_awake(state)
        self._say_what_is_playing(state, elapsed_ms)
        self._watch_the_pointer()

    def _stay_awake(self, state: PlaybackState) -> None:
        what = awake.what_to_hold(self._window, state)
        self.awake.hold({awake.SCREEN: Awake.SCREEN, awake.MACHINE: Awake.MACHINE}.get(what, ""))

    def _say_what_is_playing(self, state: PlaybackState, elapsed_ms: int) -> None:
        if state not in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            if self._told:
                self._told = ()
                self.keys.clear()
            return
        engine = self._window.engine
        title, artist = self._window.now_playing()
        playing = state is PlaybackState.PLAYING
        now = (title, artist, engine.duration_ms, playing)
        position = engine.position_ms
        told_position, told_tick = self._told_at
        expected = told_position + (elapsed_ms - told_tick if playing else 0)
        if now == self._told and abs(position - expected) < self.DRIFT_MS:
            return
        self._told, self._told_at = now, (position, elapsed_ms)
        self.keys.show(
            title=title, artist=artist, length_ms=engine.duration_ms, at_ms=position, playing=playing
        )

    def _watch_the_pointer(self) -> None:
        """Movement over the film, which the film's own view keeps to itself.

        Over the film and nowhere else: somebody working on a second screen is
        not asking for the controls on the first.
        """
        now = QCursor.pos()
        if now != self._pointer:
            self._pointer = now
            if self._window.isFullScreen() and self._window.frameGeometry().contains(now):
                self._window.pointer_moved()

    def hide_pointer(self) -> None:
        """Until it next moves, which is the Mac's own way of saying this."""
        try:
            import AppKit
        except ImportError:
            return
        AppKit.NSCursor.setHiddenUntilMouseMoves_(True)

    def close(self) -> None:
        self.awake.hold("")
        self.keys.close()
        if self.clicks is not None:
            self.clicks.close()


# -- opened from Finder ----------------------------------------------------------


class OpenedFiles(QObject):
    """A folder or an image handed over by Finder or dropped on the Dock.

    A Mac does not put it on the command line. It sends a message, which may
    arrive before there is a window to show anything in.
    """

    def __init__(self, application: QObject) -> None:
        super().__init__(application)
        self._waiting: list[Path] = []
        self._open: Callable[[Path], None] | None = None
        application.installEventFilter(self)

    def eventFilter(self, _watched: QObject | None, event: QEvent | None) -> bool:
        if event is None or event.type() != QEvent.Type.FileOpen:
            return False
        name = event.file()  # type: ignore[attr-defined]
        if name:
            path = Path(name)
            if self._open is None:
                self._waiting.append(path)
            else:
                self._open(path)
        return True

    def give_to(self, open_path: Callable[[Path], None]) -> None:
        self._open = open_path
        if self._waiting:
            # One window, one disc: the last one asked for.
            path = self._waiting[-1]
            self._waiting.clear()
            open_path(path)


__all__ = ["Awake", "FilmClicks", "MacTouches", "MediaKeys", "OpenedFiles"]
