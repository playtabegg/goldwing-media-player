"""The libvlc-backed engine.

This is the only file in the Player that knows libvlc exists. Everything the
spike learned lives here as behaviour rather than as a comment somewhere:

* discs are opened with menus on, always — with them off, an image reports no
  titles at all and "Play main feature" has nothing to work with;
* diagnostics go through VLC's own file logging, never a Python log callback,
  because the ``va_list`` it hands the callback cannot be read through
  ``ctypes`` on Windows and trying takes the process down;
* hardware decoding is on by default and can be turned off, because a menu
  overlay cannot always be blended onto a hardware surface;
* a Blu-ray with no menu of its own runs out without telling anyone, so its
  end is looked for: :mod:`.ending` says how;
* what reads a file is named, never guessed, because one of the guesses is a
  playlist that sends the engine to an address
  (:attr:`~wti_player.engine.base.MediaTarget.reader_options`);
* on a Mac, nothing that can wait for the video output is ever called from the
  main thread. :mod:`.lane` says why, and holds the thread that does it.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

from .. import repairs, strings
from .base import (
    AudioCdInfo,
    CdTrack,
    EngineEvent,
    EngineListener,
    EngineTitle,
    MediaKind,
    MediaTarget,
    NavAction,
    PlaybackState,
    Track,
)
from .clock import CarriedClock
from .ending import EndWatch
from .lane import Lane, turn_main_loop
from .libvlc_loader import RuntimeRefused, has_plugin, load_vlc, refuse_strangers
from .pieces import Pieces, media_of

#: How many sets of memory-output callbacks to hold on to. The one in
#: use, and the one a vout may still be finishing with. Any more is a
#: leak: each set owns a full frame buffer, 1.4 MB at menu size.
KEPT_FRAME_CALLBACKS = 2
#: And of the callbacks it reads a menu's page through.
KEPT_READ_CALLBACKS = 4

#: How far libvlc's length of a DVD's title may be from the disc's own, and one
#: second in two thousand on top of it. In milliseconds.
CLOCKS_AGREE_MS = 500

#: What libvlc takes off its place in a DVD's film: it reads this far ahead of
#: what plays. It is what a source without a wish of its own is given.
READ_AHEAD_MS = 300

#: So many jumps can be under way at once, from a key that is held down.
MANY = 50

#: How far a film may play on before libvlc turns to a jump. It says the time
#: four times a second, from the same thread.
STILL_BEFORE_MS = 500

#: The longest that a jump may take, in seconds of play. libvlc's time can stand
#: still where a second video begins, and then nothing says that it is there.
LONGEST_JUMP_S = 5.0

#: libvlc's time may be this far outside of what the tables say about the same
#: place. More, and the title has a second video whose clock starts again. Next
#: chapter looks a second ahead, and has to find the next one then too.
CLOCK_IS_WRONG_MS = 900

#: How long closing the Player waits for a Mac's video output to come down.
#: It takes a tenth of a second; a disc that has stopped answering can take
#: for ever, and the Player still has to be able to close.
RELEASE_WAIT = 5.0

#: Bits ``libvlc_title_description_t.flags`` uses.
_TITLE_MENU = 0x01
_TITLE_INTERACTIVE = 0x02


class EngineError(RuntimeError):
    """The engine could not start. The message is fit to show a person."""


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


_NAVIGATE = {
    NavAction.UP: "up",
    NavAction.DOWN: "down",
    NavAction.LEFT: "left",
    NavAction.RIGHT: "right",
    NavAction.ACTIVATE: "activate",
    NavAction.POPUP_MENU: "popup",
}


class _Jump(NamedTuple):
    """A jump in a DVD's film, and what libvlc says before it knows the time there.

    First that is the time from before, which may be where the jump before this
    one went. Then it is the share of the film times its length, which is
    minutes off in a film that is not the same throughout. Under a pause it
    stays that until Play.
    """

    place: int
    befores: tuple[int, ...]
    shares: tuple[float, ...]

    def is_under_way(self, now: int, length: int) -> bool:
        return any(
            -READ_AHEAD_MS <= now - before <= STILL_BEFORE_MS for before in self.befores
        ) or any(abs(now - share * length) <= 5 for share in self.shares)


class VlcEngine:
    """Implements :class:`~wti_player.engine.base.PlaybackEngine`."""

    #: A Mac's command thread. ``None`` everywhere else, where every call goes
    #: straight to libvlc.
    _lane: Lane | None = None
    #: Which disc was asked for last, and which one the lane has reached. An
    #: event that arrives while these differ is about a film already left.
    _asked = 0
    _reached = 0
    #: The last answers libvlc gave, for a question asked while it is busy.
    _last_position = 0
    _last_duration = 0
    _last_title = -1
    #: Looks out for the end of the Blu-ray that is open. ``None`` for
    #: everything else, which says so itself.
    _end: EndWatch | None = None
    #: How far a Blu-ray had got when it ran out. It is stopped at once, and
    #: libvlc has forgotten by the time that anybody asks.
    _ended_at: int | None = None
    #: Linux: stops what turned out to play with a library that is not ours.
    _stopping: threading.Thread | None = None
    #: Was the last word that nothing plays? Until something starts again.
    _refused = False
    #: Counts the time until libvlc has found it. Only a Blu-ray needs that.
    _clock: CarriedClock | None = None
    #: Where a DVD's film was sent, until libvlc has the time from there.
    _jump: _Jump | None = None
    #: When that was, or when the film was last seen paused since then.
    _jumped_at = 0.0
    #: Has this DVD's title been found to be of several videos, by its time?
    _clock_starts_again = False

    def __init__(
        self,
        *,
        hardware_decoding: bool = True,
        log_file: Path | None = None,
        extra_args: list[str] | None = None,
    ) -> None:
        if sys.platform.startswith("linux") and log_file is None:
            # When a Blu-ray runs out, libbluray says so thousands of times a
            # second. A desktop writes down what a program says and has it wait
            # meanwhile, so the loop would look like a thread at rest, and the
            # end would never be noticed. See .ending.
            os.environ.setdefault("BD_DEBUG_MASK", "0")
        self._vlc: ModuleType = load_vlc()
        self._hardware_decoding = hardware_decoding
        #: How the instance itself was started. The View menu's switch (1.0.3) changes the choice per disc opened;
        #: an instance started in software needs to be told "any" to decode in hardware again.
        self._instance_hardware = hardware_decoding
        self._listeners: list[EngineListener] = []
        self._state = PlaybackState.IDLE
        self._target: MediaTarget | None = None
        #: True once a title has run out. libvlc releases the media when
        #: that happens, so Play has to open it again rather than resume.
        self._finished = False
        self._titles_cache: list[EngineTitle] | None = None
        self._chapters_cache: dict[int, list[int]] = {}
        # Held by libvlc's lock/unlock pair around the memory-output buffer,
        # and by anything reading that buffer from another thread.
        self._frame_lock = threading.Lock()
        # Every set of trampolines ever handed to libvlc. Kept, not replaced:
        # a vout can still be holding an older set when a new one is made.
        self._frame_callbacks: list[tuple] = []
        #: The same, for what libvlc reads of a DVD through us.
        self._read_callbacks: list[tuple] = []
        #: And what it is reading now, when it does.
        self._pieces: Pieces | None = None
        #: Has a picture of what was opened last come into the memory output?
        self.picture_is_new = False

        args = [
            "--intf", "dummy",
            "--no-video-title-show",
            "--no-osd",
            "--no-snapshot-preview",
            "--no-stats",
            # libvlc's CD reader can ask the internet what an album is called.
            # That is off unless somebody turns it on, and here nobody can.
            "--no-metadata-network-access",
            # libvlc's own check for a new VLC is asked for by VLC's window,
            # and that is not shipped. The Player's own check runs only from
            # the Help menu, by hand (wti_player/update), never from here and
            # never on its own.
        ]
        if sys.platform == "darwin":
            # libvlc hides the pointer a second after it stops over a film,
            # and on a Mac hiding it is for the whole screen: it would vanish
            # on the way to a button. The window hides it, in full screen only.
            args.append("--mouse-hide-timeout=86400000")
        if sys.platform.startswith("linux"):
            # Here it would hide the pointer over the film and, hearing nothing
            # of it, never show it again.
            args.append("--mouse-hide-timeout=86400000")
        if (repairs.ON and sys.platform == "win32") or sys.platform.startswith("linux"):
            # It would keep the screen on under a DVD's menu too. The window
            # does it, for films only: see wti_player/ui/awake.py.
            args.append("--no-disable-screensaver")
        if not hardware_decoding:
            args.append("--avcodec-hw=none")
        if log_file is not None:
            # Verbosity here; the destination is set after the instance
            # exists, by _log_to_file below. libvlc 3.x cannot be told to
            # write to a file from its arguments at all: --file-logging is
            # the VLC 2.x spelling and 3.x rejects it outright, which made
            # Instance() return None — so --log, the one way to get a
            # diagnostic out of a customer, was the single switch that
            # guaranteed the Player would not start.
            args.append("--verbose=2")
        else:
            args.append("--quiet")
        args += extra_args or []

        instance = self._vlc.Instance(args)
        if instance is None:
            # libvlc says nothing about why. The one thing worth naming is
            # the switch a person is most likely to have just added.
            hint = (
                " Try again without --log."
                if log_file is not None
                else f" {strings.fresh_copy()}"
            )
            raise EngineError("Goldwing's video engine would not start." + hint)
        refuse_strangers()
        self._instance = instance
        if sys.platform.startswith("linux"):
            # The desktop's sound settings list every program that plays. Without
            # this they say "VLC media player", with VLC's icon.
            from ..ui.x11 import DESKTOP_FILE
            from ..version import APP_NAME, VERSION

            self._vlc.libvlc_set_user_agent(instance, APP_NAME.encode(), APP_NAME.encode())
            self._vlc.libvlc_set_app_id(instance, DESKTOP_FILE.encode(), VERSION.encode(), DESKTOP_FILE.encode())
        self._log_handle: int | None = None
        if log_file is not None:
            self._log_to_file(log_file)
        self._player = instance.media_player_new()
        if sys.platform.startswith("linux"):
            # The pointer and the keys are the window's, and X11 gives a click to
            # one of two that ask. The window tells libvlc: ui/film_pointer.py.
            self._player.video_set_mouse_input(False)
            self._player.video_set_key_input(False)
        self._attach_events()
        if sys.platform == "darwin":
            self._lane = Lane()

    def _log_to_file(self, path: Path) -> None:
        """Point libvlc's own diagnostics at ``path``.

        ``libvlc_log_set_file`` takes a C ``FILE*``, and which C runtime it
        came from matters: VideoLAN builds libvlc with mingw against
        ``msvcrt.dll``, while this Python uses the universal CRT. A UCRT
        ``FILE*`` handed across that boundary is a different struct being
        read as if it were the same one. So the handle is opened from
        msvcrt, which is the runtime that will be reading it.

        The other route, ``libvlc_log_set`` with a callback, is not an
        option: the ``va_list`` it hands the callback cannot be read through
        ctypes on Windows and trying takes the process down. That was the
        day-one spike's finding and it has not changed.

        Failing to open a log is never worth failing to start over.
        """
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # A Mac and Linux have one C runtime, which libvlc and this Python share.
            shared = sys.platform != "win32"
            crt = ctypes.CDLL(None) if shared else ctypes.CDLL("msvcrt")
            crt.fopen.restype = ctypes.c_void_p
            crt.fopen.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
            name = str(path).encode("utf-8" if shared else "mbcs", "replace")
            handle = crt.fopen(name, b"a")
            if not handle:
                return

            set_file = self._vlc.dll.libvlc_log_set_file
            set_file.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            set_file.restype = None
            set_file(self._instance_pointer(), ctypes.c_void_p(handle))
            self._log_handle = handle
        except Exception:
            # A diagnostic switch is not worth a failed launch.
            self._log_handle = None

    def _instance_pointer(self) -> ctypes.c_void_p:
        raw = getattr(self._instance, "_as_parameter_", self._instance)
        return ctypes.c_void_p(int(getattr(raw, "value", raw)))

    def _close_log(self) -> None:
        if self._log_handle is None:
            return
        try:
            crt = ctypes.CDLL(None) if sys.platform != "win32" else ctypes.CDLL("msvcrt")
            crt.fclose.argtypes = [ctypes.c_void_p]
            crt.fclose(ctypes.c_void_p(self._log_handle))
        except Exception:
            pass
        self._log_handle = None

    # -- a Mac's command thread -------------------------------------------

    def _do(self, command: Callable[[], object]) -> None:
        """Run what somebody asked for: now, or on a Mac in its turn on the lane."""
        if self._end is not None:
            self._end.start_over()
        self._in_turn(command)

    def _in_turn(self, command: Callable[[], object]) -> None:
        if self._lane is None or self._lane.here:
            command()
        else:
            self._lane.put(command)  # type: ignore[arg-type]

    def _may_ask(self) -> bool:
        """May libvlc be asked a question right now without waiting on it?"""
        return self._lane is None or self._lane.here or self._lane.ready()

    # -- lifecycle ---------------------------------------------------------

    def _attach_events(self) -> None:
        vlc = self._vlc
        manager = self._player.event_manager()
        mapping = {
            vlc.EventType.MediaPlayerOpening: PlaybackState.OPENING,
            vlc.EventType.MediaPlayerPlaying: PlaybackState.PLAYING,
            vlc.EventType.MediaPlayerPaused: PlaybackState.PAUSED,
            vlc.EventType.MediaPlayerStopped: PlaybackState.STOPPED,
            vlc.EventType.MediaPlayerEndReached: PlaybackState.ENDED,
        }
        for event_type, state in mapping.items():
            manager.event_attach(event_type, self._on_state, state)
        manager.event_attach(vlc.EventType.MediaPlayerEncounteredError, self._on_error)
        if repairs.ON:
            manager.event_attach(vlc.EventType.MediaPlayerTimeChanged, self._on_time)
            manager.event_attach(vlc.EventType.MediaPlayerBuffering, self._on_buffering)

    def _on_time(self, event: object) -> None:
        end, clock = self._end, self._clock
        if end is not None:
            end.heard(int(event.u.new_time))  # type: ignore[attr-defined]
        if clock is not None:
            clock.heard(int(event.u.new_time))  # type: ignore[attr-defined]

    def _on_buffering(self, event: object) -> None:
        end, clock = self._end, self._clock
        if end is not None:
            end.heard()
        if clock is not None:
            clock.filled(float(event.u.new_cache))  # type: ignore[attr-defined]

    def _on_state(self, _event: object, state: PlaybackState) -> None:
        if self._reached != self._asked:
            return
        if state is PlaybackState.OPENING:
            self._refused = False
        elif state is PlaybackState.ENDED and self._refused:
            return  # A DVD that is stopped has run out too. Nobody saw it end.
        if state not in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            self._jump = None
        if state is PlaybackState.PLAYING and (why := self._why_not()):
            self._refuse(why)
            # By now libvlc has loaded all it needs for this disc. It cannot be
            # stopped from inside one of its own calls.
            self._stopping = threading.Thread(target=self._stop_player, daemon=True)
            self._stopping.start()
            return
        if state is PlaybackState.PLAYING and self._end is not None:
            self._end.started()
        if self._clock is not None:
            if state is PlaybackState.OPENING:
                self._clock.start_over(0)  # Play after Stop does not come by open().
            self._clock.runs(state is PlaybackState.PLAYING)
        if state is PlaybackState.PLAYING and self._state is not PlaybackState.PLAYING:
            # A disc has no titles to report until it is actually playing.
            self._titles_cache = None
            self._chapters_cache.clear()
            self._finished = False
            self._ended_at = None
        elif state is PlaybackState.ENDED:
            # Remembered past the STOPPED that follows it, because that is
            # the state anyone asking later will see, and it is not the same
            # thing as a stop somebody asked for.
            self._finished = True
        self._state = state
        self._emit(EngineEvent(state=state))

    def _why_not(self) -> str:
        """Linux: has a library come in that is not ours? Then nothing plays."""
        try:
            refuse_strangers()
        except RuntimeRefused as refused:
            return str(refused)
        return ""

    def _refuse(self, why: str) -> None:
        self._refused = True
        self._state = PlaybackState.ERROR
        self._emit(EngineEvent(state=PlaybackState.ERROR, message=why, refused=True))

    def _watch_no_more(self) -> None:
        self._ended_at = None
        if self._end is not None:
            self._end.close()
            self._end = None

    def _watch_for_the_end(self, target: MediaTarget) -> None:
        """A Blu-ray may run out and not say so. See :mod:`.ending`."""
        self._watch_no_more()
        if not repairs.ON or target.kind is not MediaKind.BLU_RAY:
            return
        self._end = EndWatch(
            self._player,
            put=self._in_turn,
            playing=lambda: self._state is PlaybackState.PLAYING
            and self._reached == self._asked,
            over=self._ran_out,
        )
        self._end.start()

    def _ran_out(self) -> None:
        """Say that the film is over, then stop it, which is what ends the loop."""
        self._finished = True
        self._ended_at = self._time_now()
        self._state = PlaybackState.ENDED
        self._emit(EngineEvent(state=PlaybackState.ENDED))
        self._stop_player()

    def _on_error(self, _event: object) -> None:
        if self._reached != self._asked:
            return
        self._state = PlaybackState.ERROR
        self._emit(
            EngineEvent(
                state=PlaybackState.ERROR,
                message=self._explain_failure(),
            )
        )

    def _explain_failure(self) -> str:
        """What went wrong, said the way a person would say it.

        The Blu-ray sentence is only for a Blu-ray we actually tried to
        open. Saying it about a game ISO or a DVD was the 30 Aug 2026 bug:
        every image was handed to libbluray, then this line ran.
        """
        from .. import strings

        target = self._target
        if target is None:
            return "Goldwing could not open that."
        source = target.source
        if source is not None and not source.exists():
            return "That disc or file is no longer there."
        if target.kind is MediaKind.BLU_RAY:
            return strings.CANNOT_READ_BLU_RAY
        return strings.CANNOT_READ_DISC

    def _emit(self, event: EngineEvent) -> None:
        for listener in list(self._listeners):
            listener(event)

    def add_listener(self, listener: EngineListener) -> None:
        self._listeners.append(listener)

    def _release_from_lane(self) -> bool:
        """Take the player down on a Mac. False when it would not come down.

        The main thread cannot go back to its event loop, because this is the
        program closing, so it turns the loop by hand until the video output
        has been let go of.
        """
        lane = self._lane
        if lane is None:
            return True
        player, instance = self._player, self._instance

        def take_down() -> None:
            self._stop_player()
            player.release()
            instance.release()

        # Nothing that arrives from here on is about anything on the screen.
        self._listeners.clear()
        self._asked += 1
        lane.put(take_down)
        lane.close()
        deadline = time.monotonic() + RELEASE_WAIT
        while not lane.idle:
            if time.monotonic() > deadline:
                return False
            turn_main_loop(0.01)
        return True

    def release(self) -> None:
        if self._end is not None:
            # On a Mac it works on the lane, and the lane sees to the order.
            self._end.close(wait=0.0 if self._lane is not None else RELEASE_WAIT)
            self._end = None
        if self._lane is not None:
            if self._release_from_lane():
                self._close_log()
                self._frame_callbacks.clear()
                self._read_callbacks.clear()
            # Otherwise the thread is still inside libvlc, with the log and
            # the frame buffers in its hands. They go when the process does.
            self._state = PlaybackState.IDLE
            return
        if self._stopping is not None:
            self._stopping.join(RELEASE_WAIT)
        try:
            self._stop_player()
            self._player.release()
            self._instance.release()
        except Exception:  # a teardown must not be the thing that fails
            pass
        # After the instance, never before: libvlc writes to this handle
        # until it is torn down.
        self._close_log()
        # And after the player is gone, nothing can call these, so the
        # buffers they hold can go too. release() used to leave every frame
        # buffer the process had ever made still resident.
        self._frame_callbacks.clear()
        self._read_callbacks.clear()
        self._state = PlaybackState.IDLE

    # -- playback ----------------------------------------------------------

    @property
    def software_decoding(self) -> bool:
        return not self._hardware_decoding

    def set_software_decoding(self, on: bool) -> None:
        """Decode in software from the next disc opened (View > Software decoding, 1.0.3).

        Slower, and the fallback when a graphics card shows video wrong: green frames, blocks, a black picture
        with sound. What is playing now keeps the decoder it started with.
        """
        self._hardware_decoding = not on

    def open(self, target: MediaTarget) -> None:
        self._target = target
        if why := self._why_not():
            # What is on now goes too, and before it is said: that a film has
            # stopped is not the last word here.
            self._refused = True
            self._watch_no_more()
            self._stop_player()
            self._refuse(why)
            return
        self._finished = False
        self._titles_cache = None
        self._chapters_cache.clear()
        media, kept = self._media_for(target)
        # Menus on, always. See the module docstring.
        media.add_option(":bluray-menu")
        media.add_option(":dvdnav-menu")
        if not self._hardware_decoding:
            media.add_option(":avcodec-hw=none")
        elif not self._instance_hardware:
            media.add_option(":avcodec-hw=any")
        for option in () if target.files else target.options:
            media.add_option(option)
        if repairs.ON:
            for option in target.reader_options:
                media.add_option(option)
        self._watch_for_the_end(target)
        carried = repairs.ON and target.kind is MediaKind.BLU_RAY
        self._clock = CarriedClock() if carried else None
        if self._lane is not None:
            self._open_on_lane(media, kept)
            return
        self._hand_over(media, kept)
        self._state = PlaybackState.OPENING
        self._emit(EngineEvent(state=PlaybackState.OPENING))
        if self._player.play() == -1:
            self._state = PlaybackState.ERROR
            self._emit(EngineEvent(state=PlaybackState.ERROR, message=self._explain_failure()))

    def _media_for(self, target: MediaTarget) -> tuple[object, tuple]:
        """The target as libvlc takes it, and what it is read through, if by us."""
        self._pieces = self._jump = None
        self._clock_starts_again = False
        if not target.files:
            return self._instance.media_new(target.mrl), ()
        self._pieces = Pieces(target.files, target.sectors, target.streams, target.places)
        return media_of(self._vlc, self._instance, self._pieces)

    def _hand_over(self, media: object, kept: tuple) -> None:
        """Give libvlc the next thing to play. It waits here for the one before to stop.

        As with the frame callbacks: libvlc reads the one before until then,
        and calls into nothing if what it reads it through is gone. So only
        what it was really given counts, and what was opened and overtaken on
        the way here does not push out the one that is playing.
        """
        self._read_no_more()
        if kept:
            self._read_callbacks.append(kept)
        self._player.set_media(media)
        self.picture_is_new = False
        del self._read_callbacks[:-KEPT_READ_CALLBACKS]

    def _read_no_more(self) -> None:
        """What is on is about to be stopped, and libvlc waits for its last read.

        With a scratched disc that takes many seconds, and a second try after
        it as many again. On Windows the whole window waits.
        """
        if self._read_callbacks:
            pieces = self._read_callbacks[-1][-1]
            pieces.unwanted = True

    def _stop_player(self) -> None:
        self._read_no_more()
        self._player.stop()

    def _open_on_lane(self, media: object, kept: tuple) -> None:
        """The second half of :meth:`open`, on a Mac.

        ``set_media`` waits for the film before it to be let go of, picture
        and all, so it is the lane's to call.
        """
        self._asked += 1
        # Until it is there, what comes is still of the one before.
        self.picture_is_new = False
        number = self._asked
        self._last_position = self._last_duration = 0
        self._last_title = -1
        self._state = PlaybackState.OPENING
        self._emit(EngineEvent(state=PlaybackState.OPENING))

        def start() -> None:
            if number != self._asked:
                return  # something else was opened while this waited
            self._hand_over(media, kept)
            # A jump in the film before may have been under way in here while
            # this one was opened out there.
            self._jump = None
            self._reached = number
            if self._player.play() == -1:
                self._state = PlaybackState.ERROR
                self._emit(
                    EngineEvent(state=PlaybackState.ERROR, message=self._explain_failure())
                )

        self._do(start)

    def play(self) -> None:
        if (self._finished or self._refused) and self._target is not None:
            self.open(self._target)
            return
        self._do(self._player.play)

    def pause(self) -> None:
        self._do(self._pause_if_playing)

    def _pause_if_playing(self) -> None:
        if self._player.is_playing():
            self._player.pause()

    def toggle_pause(self) -> None:
        """Pause, resume, or start again — whichever the button means now.

        ``libvlc_media_player_pause`` does nothing whatsoever to a player
        that is not playing, so a Play button wired straight to it is dead
        from the moment somebody presses Stop. And once a title has run out,
        libvlc has let go of the media: nothing short of opening it again
        starts anything, whatever state it reports afterwards.
        """
        if self._state in (
            PlaybackState.OPENING,
            PlaybackState.PLAYING,
            PlaybackState.PAUSED,
        ):
            self._do(self._player.pause)
            return
        self.play()

    def stop(self) -> None:
        self._ended_at = None
        if self._lane is not None:
            # The stop itself is on its way, not done. Whoever asks in the
            # meantime is told what a stop means, as they are on Windows,
            # where this call does not return until it has happened.
            self._last_position = 0
            if self._state.is_active:
                self._state = PlaybackState.STOPPED
        self._do(self._stop_player)

    @property
    def state(self) -> PlaybackState:
        return self._state

    @property
    def position_ms(self) -> int:
        if self._ended_at is not None:
            return self._ended_at
        if self._may_ask():
            self._last_position = self._time_now()
        return self._last_position

    def _time_now(self) -> int:
        if own := self._own_length():
            return self._time_by_the_disc(own)
        given = max(0, self._player.get_time())
        length = self._player.get_length() if self._clock is not None else 0
        if self._clock is None or length <= 0:
            return given  # no Blu-ray, or a menu, which has no length and no time to show
        # Past the length it gave, only libvlc itself can say where the film is.
        return min(self._clock.read(given), max(length, given))

    @property
    def duration_ms(self) -> int:
        if self._may_ask():
            self._last_duration = self._own_length() or max(0, self._player.get_length())
        return self._last_duration

    def _own_length(self) -> int:
        """How long the disc's tables say this DVD title is, once libvlc has it open."""
        if self._pieces is None or self._player.get_length() <= 0:
            return 0
        return self._pieces.length_ms

    def _time_by_the_disc(self, own: int) -> int:
        """The time in a DVD's title, counted the way the disc's tables count it.

        Chapters and jumps go by those, so the time shown does too: or ten
        seconds on could lead back.
        """
        length = int(self._player.get_length())
        now = max(0, self._player.get_time())
        jump = self._jump
        if jump is not None:
            if self._state is PlaybackState.PAUSED:
                self._jumped_at = time.monotonic()
                return jump.place
            if (
                jump.is_under_way(now, length)
                and time.monotonic() - self._jumped_at < LONGEST_JUMP_S
            ):
                return jump.place
            if self._jump is jump:
                self._jump = None
        place = self._player.get_position()
        ahead = READ_AHEAD_MS / length
        # A disc counts thirty pictures to the second, and may show a few less.
        apart = min(abs(length - own), abs(length - own * 1001 // 1000))
        if apart <= CLOCKS_AGREE_MS + own // 2000 and not self._clock_starts_again:
            shown = min(own, now * own // length)
            if place <= 0:
                return shown  # Nothing is left of its place for the first moments.
            begin, _ = self._pieces.times_around(place + ahead)
            # In a quiet stretch what libvlc takes off is many seconds of film.
            # Something short that comes first only ever makes its time too early.
            _, end = self._pieces.times_around(place + 1000 / length)
            if begin - READ_AHEAD_MS - CLOCK_IS_WRONG_MS <= shown <= end + CLOCK_IS_WRONG_MS:
                return shown
            # A few seconds of something else come first, too short to be
            # missed in the length.
            if not self._pieces.is_close_meshed:
                return min(max(shown, begin), end)
            self._clock_starts_again = True
        # Made of several videos, and each starts its clock again. libvlc's
        # time falls back there or stands still, but the tables know how much
        # of the title comes before any time.
        shown = max(0, self._pieces.time_at(place + ahead) - READ_AHEAD_MS)
        return shown if place > 0 else min(shown, now)

    def seek(self, position_ms: int) -> None:
        pieces, clock = self._pieces, self._clock

        def move() -> None:
            if self._pieces is not pieces or self._clock is not clock:
                return  # Something else was opened while this waited in the lane.
            if self._player.is_seekable():
                # A disc refuses a place past the end, and the film plays on.
                # A menu has no length, and no place to jump to.
                if clock is not None and position_ms <= self._player.get_length():
                    clock.start_over(max(0, position_ms))
                share = self._share_before(position_ms)
                if share is None:
                    self._player.set_time(max(0, position_ms))
                elif share < 1:
                    self._jumped_at = time.monotonic()
                    before, last = self._player.get_time(), self._jump
                    befores, shares = (), ()
                    if last is not None:
                        befores, shares = (*last.befores, last.place), last.shares
                    self._jump = _Jump(
                        max(0, position_ms), (*befores, before)[-MANY:], (*shares, share)[-MANY:]
                    )
                    self._player.set_position(share)

        self._do(move)

    def _share_before(self, position_ms: int) -> float | None:
        """Where a time is in a DVD's film that we read. 1 when it is past the end."""
        if self._pieces is None:
            return None
        length = self._pieces.length_ms or int(self._player.get_length())
        if length > 0 and position_ms > length:
            return 1.0
        return self._pieces.share_before(position_ms, length)

    def set_volume(self, percent: int) -> None:
        self._do(lambda: self._player.audio_set_volume(max(0, min(100, percent))))

    def use_memory_output(
        self, width: int, height: int, on_frame: Callable[[], None]
    ) -> memoryview:
        """Render into a buffer we own, instead of into a window.

        This is how a DVD menu gets drawn: the subpicture and the highlight
        have to be composited over the picture, and nothing can be composited
        over video the graphics card is painting straight to a window.

        It costs a copy per frame, so it is not how ordinary playback runs —
        a Blu-ray keeps its native window. Returns the buffer the caller
        should paint from; ``on_frame`` is called from libvlc's own thread
        each time a new one lands, so it must do nothing but wake the
        interface up.
        """
        size = width * height * 4
        buffer = (ctypes.c_ubyte * size)()
        guard = self._frame_lock

        @ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        def lock(_opaque, planes):
            # libvlc's lock/unlock pair exists so that the decoder and
            # whoever is reading the buffer are never in it at once. Without
            # taking anything here, a widget painting from the buffer sees a
            # frame half-overwritten by the next one.
            guard.acquire()
            planes[0] = ctypes.cast(buffer, ctypes.c_void_p)
            return None

        @ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )
        def unlock(_opaque, _picture, _planes):
            guard.release()
            return None

        @ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        def display(_opaque, _picture):
            if self._reached == self._asked:
                self.picture_is_new = True
            try:
                on_frame()
            except Exception:
                pass  # a frame callback must never take playback down
            return None

        def hand_over() -> None:
            if repairs.ON:
                # libvlc keeps the output of the film before, window and all,
                # for whatever comes next if the picture has the same shape. A
                # menu then went on into the film's window, and this buffer
                # stayed black. Only a stop makes it give the output up.
                self._stop_player()
            self._vlc.libvlc_video_set_callbacks(self._player, lock, unlock, display, None)
            self._vlc.libvlc_video_set_format(self._player, b"RV32", width, height, width * 4)

        self._do(hand_over)
        # ctypes trampolines are collected the moment nothing holds them, and
        # libvlc would then call into freed memory. They are APPENDED rather
        # than replaced: a second menu can be started before the vout from
        # the first has finished with the callbacks it was given, and
        # dropping the old tuple then frees executable memory libvlc is
        # about to call.
        #
        # Appended and never retired was the other half of the bug: every menu
        # opened kept its 1.4 MB buffer for the life of the process, and two
        # hundred menus held 276 MB that release() did not free either. Two
        # sets are kept — the one in use and the one a vout may still be
        # letting go of — and older ones are dropped.
        #
        # On a Mac the handing over waits its turn, and so does this: the set
        # still in use must not be dropped before the new one has been taken.
        def keep() -> None:
            self._frame_callbacks.append((lock, unlock, display, buffer))
            del self._frame_callbacks[:-KEPT_FRAME_CALLBACKS]

        self._do(keep)
        return memoryview(buffer)

    def frame_lock(self):
        """Hold this while reading the memory-output buffer.

        The decoder writes under it. Anything painting from the buffer takes
        it too, or it is reading a frame that is halfway to being the next
        one.
        """
        return self._frame_lock

    def set_video_window(self, handle: int) -> None:
        if sys.platform == "win32":
            self._player.set_hwnd(handle)
        elif sys.platform == "darwin":
            self._do(lambda: self._player.set_nsobject(handle))
        else:
            self._player.set_xwindow(handle)

    # -- structure ---------------------------------------------------------

    def titles(self) -> list[EngineTitle]:
        """The disc's titles, read once per disc and kept.

        Two reasons this is not a straight call through to libvlc. It is asked
        on every key press — deciding whether the arrow keys move a highlight
        or seek — and libvlc allocates a fresh array each time, which
        ``python-vlc``'s own helper never frees. So the array is released here
        by hand, and the answer is cached until the disc or the state changes.
        """
        if self._titles_cache is not None:
            return list(self._titles_cache)
        if not self._may_ask():
            return []

        vlc = self._vlc
        pointer = ctypes.POINTER(vlc.TitleDescription)()
        count = vlc.libvlc_media_player_get_full_title_descriptions(
            self._player, ctypes.byref(pointer)
        )
        if count <= 0:
            return []
        try:
            array = ctypes.cast(
                pointer, ctypes.POINTER(ctypes.POINTER(vlc.TitleDescription) * count)
            ).contents
            out: list[EngineTitle] = []
            for number in range(count):
                entry = array[number].contents
                flags = int(entry.flags)
                out.append(
                    EngineTitle(
                        number=number,
                        name=_text(entry.name) or f"Title {number + 1}",
                        duration_ms=int(entry.duration),
                        is_menu=bool(flags & _TITLE_MENU),
                        is_interactive=bool(flags & _TITLE_INTERACTIVE),
                        chapters=max(
                            0,
                            vlc.libvlc_media_player_get_chapter_count_for_title(
                                self._player, number
                            ),
                        ),
                    )
                )
        finally:
            self._release_array("libvlc_title_descriptions_release", pointer, count)

        self._titles_cache = out
        return list(out)

    def _release_array(self, function: str, pointer: object, count: int) -> None:
        """Hand a description array back to libvlc.

        Called against the library directly rather than through python-vlc's
        wrapper: that wrapper declares the argument one pointer level short of
        what libvlc actually writes, and calling it that way is an access
        violation rather than a free.
        """
        try:
            release = getattr(self._vlc.dll, function)
            release.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            release.restype = None
            release(ctypes.cast(pointer, ctypes.c_void_p), count)
        except (AttributeError, OSError):
            # A leak is bad; taking the Player down to avoid one is worse.
            pass

    def _forget_titles(self) -> None:
        self._titles_cache = None

    @property
    def current_title(self) -> int:
        if self._may_ask():
            self._last_title = self._player.get_title()
        return self._last_title

    def select_title(self, number: int) -> None:
        def turn_to() -> None:
            if self._clock is not None:
                self._clock.start_over(0)
            self._player.set_title(number)

        self._do(turn_to)

    def chapters(self, title: int | None = None) -> list[int]:
        """Chapter marks for a title. Same allocation rules as :meth:`titles`."""
        number = self.current_title if title is None else title
        cached = self._chapters_cache.get(number)
        if cached is not None:
            return list(cached)
        if not self._may_ask():
            return []

        vlc = self._vlc
        pointer = ctypes.POINTER(vlc.ChapterDescription)()
        count = vlc.libvlc_media_player_get_full_chapter_descriptions(
            self._player, number, ctypes.byref(pointer)
        )
        if count <= 0:
            return []
        try:
            array = ctypes.cast(
                pointer, ctypes.POINTER(ctypes.POINTER(vlc.ChapterDescription) * count)
            ).contents
            marks = [int(array[index].contents.time_offset) for index in range(count)]
        finally:
            self._release_array("libvlc_chapter_descriptions_release", pointer, count)

        self._chapters_cache[number] = marks
        return list(marks)

    def select_chapter(self, number: int) -> None:
        self._do(lambda: self._player.set_chapter(number))

    def navigate(self, action: NavAction) -> None:
        if self._pieces is not None:
            # A DVD's buttons are ours. libvlc knows of none, and would take
            # "left" for a jump back, which it does badly: see Pieces.
            return
        if action == NavAction.TOP_MENU:
            # A disc's Top Menu is the title libbluray flags as the menu; on a
            # DVD, dvdnav answers the same request through the popup action.
            for title in self.titles():
                if title.is_menu:
                    self.select_title(title.number)
                    return
            action = NavAction.POPUP_MENU
        name = _NAVIGATE.get(action)
        if name is None:
            return
        mode = getattr(self._vlc.NavigateMode, name)
        self._do(lambda: self._vlc.libvlc_media_player_navigate(self._player, mode.value))

    @property
    def supports_dvd(self) -> bool:
        """Whether the bound runtime carries the DVD plugin.

        ``has_plugin`` answers False for a runtime that is missing; a
        runtime that is present and refused (``RuntimeRefused``) is also
        not one we play DVDs with, and it used to escape as an exception
        from a property the window reads while opening a disc.
        """
        try:
            return has_plugin("libdvdnav_plugin.dll")
        except RuntimeRefused:
            return False

    def main_feature_title(self) -> int | None:
        """The longest ordinary title — what "Play main feature" should start.

        Menus are skipped, and so is First Play: libbluray reports it as a
        title with the *menu clip's* length on it, which on a short menu is
        longer than the feature's reported length, because a Blu-ray does not
        tell a player how long a title is until it plays one. Skipping both
        leaves only the titles a viewer would call titles.
        """
        candidates = [
            title for title in self.titles() if not title.is_menu and not title.is_interactive
        ]
        if not candidates:
            return None
        timed = [title for title in candidates if title.duration_ms]
        if timed:
            return max(timed, key=lambda title: title.duration_ms).number
        return candidates[0].number

    def _meta(self, item: object, field: str) -> str:
        """One metadata field, by name.

        Asked for by name because ``libvlc_meta_t`` has grown members over
        the years and the bundled python-vlc may be older than the one this
        was written against. A field that does not exist is a field the disc
        did not have.
        """
        key = getattr(self._vlc.Meta, field, None)
        if key is None:
            return ""
        try:
            return _text(item.get_meta(key))
        except Exception:
            return ""

    def audio_cd_tracks(self, target: MediaTarget, timeout_ms: int = 8000) -> list[str]:
        """Track names from an audio CD, one string per track.

        Kept because it is the smallest thing a caller can want. Everything
        it knows comes from :meth:`audio_cd_info`.
        """
        info = self.audio_cd_info(target, timeout_ms)
        return [
            f"{track.title} · {track.artist}" if track.artist and track.title else track.title
            for track in info.tracks
        ]

    def audio_cd_info(self, target: MediaTarget, timeout_ms: int = 8000) -> AudioCdInfo:
        """What an audio CD says about itself, from CD-TEXT where it has any.

        The disc is parsed rather than played: libvlc reads the table of
        contents and any CD-TEXT, and hands back one sub-item per track. A
        disc with no CD-TEXT gives numbered tracks and no album name, which
        is what a disc with no CD-TEXT deserves — the table of contents is
        still real, so the track *lengths* are right either way.
        """
        media = self._instance.media_new(target.mrl)
        try:
            media.parse_with_options(self._vlc.MediaParseFlag.local, timeout_ms)
        except AttributeError:  # older python-vlc
            media.parse()
        deadline = timeout_ms / 1000.0
        step = 0.1
        waited = 0.0
        while waited < deadline:
            try:
                if media.get_parsed_status() == self._vlc.MediaParsedStatus.done:
                    break
            except AttributeError:
                break
            time.sleep(step)
            waited += step

        tracks: list[CdTrack] = []
        album = ""
        album_artist = ""
        subitems = media.subitems()
        if subitems is not None:
            subitems.lock()
            try:
                for index in range(subitems.count()):
                    item = subitems.item_at_index(index)
                    if item is None:
                        continue
                    title = _text(item.get_meta(self._vlc.Meta.Title))
                    artist = _text(item.get_meta(self._vlc.Meta.Artist))
                    album = album or _text(item.get_meta(self._vlc.Meta.Album))
                    album_artist = album_artist or self._meta(item, "AlbumArtist") or artist
                    try:
                        duration = max(0, int(item.get_duration()))
                    except Exception:
                        duration = 0
                    tracks.append(
                        CdTrack(
                            number=index + 1,
                            title=title or f"Track {index + 1}",
                            artist=artist,
                            duration_ms=duration,
                        )
                    )
            finally:
                subitems.unlock()
        return AudioCdInfo(album=album, artist=album_artist, tracks=tuple(tracks))

    # -- tracks ------------------------------------------------------------

    def audio_tracks(self) -> list[Track]:
        if not self._may_ask():
            return []
        found = self._describe(self._player.audio_get_track_description(), "Audio")
        return self._with_their_streams(found, sound=True)

    def select_audio_track(self, identifier: int) -> None:
        self._do(lambda: self._player.audio_set_track(identifier))

    def subtitle_tracks(self) -> list[Track]:
        if not self._may_ask():
            return []
        found = self._describe(self._player.video_get_spu_description())
        return self._with_their_streams(found, sound=False)

    def _with_their_streams(self, tracks: list[Track], *, sound: bool) -> list[Track]:
        """A DVD's tracks, each with its number on the disc.

        libvlc lists them in the order it was told of them, and we told it.
        Any that comes after those turned up by itself, and is nobody we know.
        """
        if self._pieces is None:
            return tracks
        told = [stream for stream in self._pieces.introduced if (stream >= 0x80) is sound]
        out: list[Track] = []
        for track in tracks:
            known = track.identifier >= 0 and bool(told)
            out.append(replace(track, stream=told.pop(0)) if known else track)
        return out

    def select_subtitle_track(self, identifier: int) -> None:
        self._do(lambda: self._player.video_set_spu(identifier))

    def tracks_in_use(self) -> tuple[int, int] | None:
        """Which audio track and which subtitles are on, by their identifiers."""
        if not self._may_ask():
            return None
        return int(self._player.audio_get_track()), int(self._player.video_get_spu())

    @staticmethod
    def _describe(descriptions: object, kind: str = "Subtitles") -> list[Track]:
        # ``kind`` is a caller-supplied word, not copy: see wti_player.strings.
        """VLC's track list, in our words.

        ``kind`` matters: both lists carry a "Disable" entry, and calling the
        one at the top of the AUDIO menu "Subtitles off" is how a disc ends
        up offering to turn off something it is not showing.
        """
        out: list[Track] = []
        for identifier, name in descriptions or []:  # type: ignore[union-attr]
            label = _text(name)
            # VLC calls the "none of them" entry "Disable", which is its word
            # for a setting, not ours for a choice a viewer makes.
            if label.lower() in ("disable", "disabled"):
                label = kind + " off"
            out.append(Track(identifier=int(identifier), name=label))
        return out
