"""A Mac's engine commands, one at a time, off the interface's thread.

libvlc's Mac video output puts its picture on screen by asking the main
thread to do it and waiting for the answer. So a command that waits for the
video output, given *from* the main thread, waits for itself: pressing Stop
within the first moments of a film froze the whole Player, for good, with the
stack sitting in ``libvlc_media_player_stop`` (measured on 21 Dec 2026).

The cure is that the main thread never gives such a command itself. It puts
the command here and goes back to being the main thread, which is all libvlc
was waiting for. One thread takes them in the order they were given, so the
engine sees exactly the sequence it would have seen without this.

Windows does not use this module: there the window belongs to libvlc's own
thread and nothing asks the main one for anything.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import threading
import time
from collections import deque
from collections.abc import Callable

log = logging.getLogger(__name__)

#: How long a question waits for the commands ahead of it, once. Long enough
#: for the ordinary ones, which take a few milliseconds; short enough that a
#: person never sees it.
QUESTION_WAIT = 0.05


class Lane:
    """Runs what it is given, in order, on a thread of its own."""

    def __init__(self, name: str = "goldwing-engine") -> None:
        self._waiting: deque[Callable[[], None]] = deque()
        self._changed = threading.Condition()
        self._busy = False
        self._closed = False
        #: Set when a question gave up waiting, so the next ones do not each
        #: wait again for the same slow command.
        self._gave_up = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def put(self, command: Callable[[], None]) -> None:
        """Run ``command`` after everything already put here."""
        with self._changed:
            if self._closed:
                return
            self._waiting.append(command)
            self._changed.notify_all()

    def close(self) -> None:
        """Take nothing more. What is already here still runs."""
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    @property
    def idle(self) -> bool:
        with self._changed:
            return not self._busy and not self._waiting

    @property
    def here(self) -> bool:
        """Is the caller itself running in the lane?"""
        return threading.current_thread() is self._thread

    def wait(self, seconds: float) -> bool:
        """Wait for the lane to empty. True when it did."""
        with self._changed:
            return self._changed.wait_for(
                lambda: not self._busy and not self._waiting, timeout=seconds
            )

    def ready(self) -> bool:
        """May a question be put to libvlc directly, right now?

        libvlc holds its lock for as long as a stop takes, so a question asked
        meanwhile waits exactly as long, on the main thread, and the freeze is
        back. A question is allowed a moment for the quick commands to finish
        and then has to do without an answer. Once the lane is closed there is
        nobody left to ask: the player is being released, or has been.
        """
        with self._changed:
            if self._closed:
                return False
            if not self._busy and not self._waiting:
                self._gave_up = False
                return True
            if self._gave_up:
                return False
        self.wait(QUESTION_WAIT)
        with self._changed:
            self._gave_up = self._busy or bool(self._waiting)
            return not self._gave_up and not self._closed

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._waiting or self._closed)
                if not self._waiting:
                    return
                command = self._waiting.popleft()
                self._busy = True
            try:
                command()
            except Exception:
                # The thread outlives any one command. A failure to play is
                # reported by libvlc's own error event, not from here.
                log.exception("an engine command failed")
            finally:
                # Let go of the command before saying it is over: it may hold
                # the last reference to something of libvlc's.
                command = None  # type: ignore[assignment]
                with self._changed:
                    self._busy = False
                    if not self._waiting:
                        self._gave_up = False
                    self._changed.notify_all()


def turn_main_loop(seconds: float) -> None:
    """Let the Mac's main loop run for a moment, from inside a function call.

    For the one place that cannot go back to the event loop because the
    program is ending: the video output still needs the main thread to take
    its picture down. Does nothing useful on any other thread, so it only
    sleeps there.
    """
    if threading.current_thread() is not threading.main_thread():
        time.sleep(seconds)
        return
    loop = _core_foundation()
    if loop is None:
        time.sleep(seconds)
        return
    run, mode = loop
    # Finishes straight away when there is nothing to wait for, so the sleep
    # makes up the difference.
    started = time.monotonic()
    run(mode, seconds, False)
    left = seconds - (time.monotonic() - started)
    if left > 0:
        time.sleep(min(left, 0.005))


_CF: tuple[Callable[..., int], ctypes.c_void_p] | None = None


def _core_foundation() -> tuple[Callable[..., int], ctypes.c_void_p] | None:
    global _CF
    if _CF is None:
        try:
            library = ctypes.CDLL(ctypes.util.find_library("CoreFoundation") or "")
            run = library.CFRunLoopRunInMode
            run.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_bool]
            run.restype = ctypes.c_int32
            mode = ctypes.c_void_p.in_dll(library, "kCFRunLoopDefaultMode")
        except (OSError, AttributeError, ValueError):
            return None
        _CF = (run, mode)
    return _CF


__all__ = ["QUESTION_WAIT", "Lane", "turn_main_loop"]
