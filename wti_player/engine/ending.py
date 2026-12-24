"""Noticing the end of a Blu-ray that never says it has ended.

A disc with no menu of its own, the kind a plain tsMuxeR makes, has nothing to
do when its film runs out, and libbluray does nothing as fast as it can: it
asks the disc's program what comes next, for ever. libvlc says "playing" all
the while, one processor core is kept busy and no end is ever reported. The
same happens in the middle of a film whose file is cut short.

What gives it away is the one thread that reads the disc. The system can say
how hard it is working:

* While a film plays, the clock moves, and the thread hardly works at all.
* While a picture is held or a menu waits, the clock may stand still, but the
  thread sleeps. A held picture with moving buttons on it is some work, but
  libvlc then gives the time twenty times a second. The loop gives none at
  all, or gives the same one ten thousand times.
* While a drive struggles with a scratch, the clock stands still and the
  thread waits for the drive. That is no work either.
* In the loop the clock stands still and the thread takes most of a core. On
  Linux it lies down for an instant in every round, which on a slow or busy
  computer leaves it little of a core. There the rounds are counted as well, and
  the two are looked at together.

A paused film is left alone. libvlc reads ahead under a pause, so somebody who
pauses and then skips to the end has the loop running before the last of the
film was shown. It is looked at when they press Play.

Nothing is asked of the film to find this out, so nobody can see or hear the
looking, and it cannot get in the way of a button somebody presses.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

from .thread_work import naps, seconds_worked

#: How often to look.
POLL = 0.25

#: How much of one core the reading thread has to be using. It was three
#: hundredths at most in every film, still picture and slow drive tried. In the
#: loop it was most of a core, and never less than three tenths of one on a
#: machine with thirty times more to do than it could.
BUSY = 0.25

#: How many naps a second are no rest at all. A held picture and a menu are 45 at
#: most on Linux. The loop was never under 150, on a machine with three times more
#: to do than it could, and is thousands on an idle one.
#: Counted over the last four looks, because a virtual machine can stand still for
#: the length of one, and that is no rest either.
RESTLESS = 100
NAP_LOOKS = 4

#: Where a computer's timers are coarse, a virtual one's for instance, a round of
#: the loop takes a hundredth of a second. Then it is 104 naps or more, and never
#: under fifteen hundredths of a core. A held picture is 45 and three at most, so
#: both of these at once are the loop too.
SOME_NAPS = 65
SOME_WORK = 0.08

#: The most work, in seconds, that goes with giving the same time once more, for
#: it to be the loop. There it is a few hundred-thousandths.
A_REPEAT = 0.001

#: How long the loop has to have run, in seconds, before the film is over. The
#: last of the sound is out well before.
AT_THE_END = 2.0

#: The same in the middle of a film, where being wrong would be worse.
IN_THE_MIDDLE = 4.0

#: How close to the end counts as the end, in milliseconds. A Blu-ray's clock
#: moves in steps of up to a second.
NEAR = 1500


class EndWatch:
    """Watches one Blu-ray, from being opened until it is over or is replaced.

    ``put`` runs a command wherever the engine runs its commands. ``playing``
    says whether the film is. ``over`` is called once, from that same place. It
    is never called from inside one of libvlc's callbacks: it is where the film
    gets stopped, and libvlc cannot stop from inside itself.

    A film that ran out and one that was cut short look the same from here.
    libvlc's clock can stand seconds short of the end of a healthy film whose
    sound goes on after its last picture, so it is no proof. Whoever knows how
    long the film is, and how much of it was played, can tell them apart.
    """

    def __init__(
        self,
        player: object,
        *,
        put: Callable[[Callable[[], None]], None],
        playing: Callable[[], bool],
        over: Callable[[], None],
    ) -> None:
        self._player = player
        self._put = put
        self._playing = playing
        self._over = over
        #: The thread that reads the disc, and the last time it gave.
        self._reader: int | None = None
        self._time = 0
        #: How often it has spoken since the last look.
        self._said = 0
        #: When anything last happened that is not the loop.
        self._since = time.monotonic()
        #: When the last look was, and how much the thread had worked by then.
        self._looked_at = self._since
        self._worked = 0.0
        self._naps: deque[tuple[float, int, float]] = deque(maxlen=NAP_LOOKS)
        self._waiting = False
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="goldwing-end", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self, wait: float = 0.0) -> None:
        """Stop looking. ``wait`` is for whoever is about to release the player."""
        self._closed.set()
        if wait and self._thread is not threading.current_thread():
            self._thread.join(wait)

    def started(self) -> None:
        """The film plays. libvlc says so on the thread that reads the disc.

        The time and the filling of the buffer it also reports from others.
        """
        self._reader = threading.get_native_id()

    def heard(self, position: int | None = None) -> None:
        """The time, or with no ``position`` that the buffer is filling."""
        self._said += 1
        if position is None:
            self.start_over()
        elif position != self._time:
            self._time = position
            self.start_over()

    def start_over(self) -> None:
        """Something happened, or somebody asked for something. That goes first."""
        self._since = time.monotonic()

    def _run(self) -> None:
        while not self._closed.wait(POLL):
            if self._waiting or not self._playing():
                continue
            self._waiting = True
            self._put(self._look_in_turn)

    def _look_in_turn(self) -> None:
        try:
            # Asked again after the look, in case something else was opened.
            if self._wanted() and self.look() and self._wanted():
                self._closed.set()
                self._over()
        finally:
            self._waiting = False

    def _wanted(self) -> bool:
        return not self._closed.is_set() and self._playing()

    def look(self) -> bool:
        """Has it ended? Runs where the engine's commands run."""
        worked = None if self._reader is None else seconds_worked(self._reader)
        if worked is None:
            return False
        now = time.monotonic()
        work, passed, said = worked - self._worked, now - self._looked_at, self._said
        self._worked, self._looked_at, self._said = worked, now, 0
        napped = naps(self._reader) if self._reader is not None else 0
        since, before, had_worked = self._naps[0] if self._naps else (now, napped, worked)
        self._naps.append((now, napped, worked))
        rounds, meanwhile = napped - before, now - since
        restless = 0 < SOME_NAPS * meanwhile <= rounds and worked - had_worked >= SOME_WORK * meanwhile
        never_rests = work >= BUSY * passed or 0 < RESTLESS * meanwhile <= rounds or restless
        looping = never_rests and (not said or work < said * A_REPEAT)
        if not looping:
            self.start_over()
            return False
        lasted = now - self._since
        if lasted < AT_THE_END:
            return False
        length = self._player.get_length()  # type: ignore[attr-defined]
        if length <= 0:
            return False  # a menu, or a film started from one, which goes back to it
        # Asked of libvlc and not of what it last gave: after a skip under a
        # pause it knows where it is, and has told nobody.
        near = length - self._player.get_time() <= NEAR  # type: ignore[attr-defined]
        return near or lasted >= IN_THE_MIDDLE


__all__ = ["EndWatch"]
