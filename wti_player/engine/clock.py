"""The time on a Blu-ray, while libvlc has not found it yet.

libvlc reads a Blu-ray on one thread and takes it apart on another. When a film
starts, and after every jump, the second one needs a moment to get ready, and
the first does not wait for it. From a folder on a fast disk it reads many
seconds of film in that moment, and the time libvlc gives goes wrong twice:

* At first it is often how far it has read, and not what plays.
* Then there is none until the film has caught up. The clock stands still and
  the film plays on, for seconds or for half a minute, and ten seconds forward
  from there is ten seconds from the wrong place.

libvlc errs in one direction only. It may have read ahead of the film, never
behind it. So until it has given the time steadily for a while, the lowest it
gave is where the film is, and the highest is how far there is film to play.
Between those two the time is counted here. It never passes the highest: a
drive that struggles stops the clock with the picture, as it always did.

What this cannot know: when somebody picks a film from the list and the disc
starts it at a later chapter, the time counts from nought for several seconds.
And when a drive hangs before libvlc has said a word, its first one is believed.
"""

from __future__ import annotations

import threading
import time

#: libvlc is believed once it has kept time for this long, in seconds.
STEADY = 3.0

#: So far apart, in seconds, two times are not one steady run.
PAUSE = 1.2

#: And so far apart, in milliseconds, when the seconds between them are taken off.
#: libvlc's clock moves in steps of one second.
STEP = 1200

#: So its lowest is up to a step behind the film, and half a step on average.
HALF = 500

#: A jump lands on the last whole picture before the place, so this far behind
#: it is still the jump. Further back is a word from before it, except on a disc
#: with few whole pictures. In milliseconds.
BEHIND = 3000

#: Jumps of ours may come faster than libvlc makes them, and its buffer fills
#: for each. In this long after one, in seconds, that is no jump of the disc's.
LATE = 1.0

#: A step back this small is held until the film has made up for it. In milliseconds.
HELD = 1500

#: After a jump under a pause libvlc first repeats the place it was asked for, and
#: says where the picture is as soon as its buffer is full. An answer that has
#: stood for this long since then, in seconds, is that. Tried with drives as slow
#: as a second for every search: it took a thirtieth of a second.
SETTLED = 0.5

#: On a slow drive the buffer may be empty again at once, and stay so until the
#: film goes on. That looks like one more jump on its way, so it takes longer.
EMPTIED = 2.0


class CarriedClock:
    """The time of one Blu-ray, from being opened until something else is.

    libvlc's own threads tell it things, and the window asks it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs = False
        #: The last time libvlc gave. The same again is no news, also after a jump.
        self._given = 0
        self.start_over(0)

    def start_over(self, position: int) -> None:
        """The film begins where somebody asked: opened, a title chosen, a jump."""
        with self._lock:
            self._begin(position)
            self._shown = position
            #: When libvlc's buffer was full for the first time since.
            self._ready: float | None = None

    def runs(self, on: bool) -> None:
        """The film plays, or it does not any more."""
        with self._lock:
            self._count()
            self._runs = on

    def filled(self, percent: float) -> None:
        """How full libvlc's buffer is. Nothing plays until it has been full once."""
        with self._lock:
            self._count()
            full = percent >= 100
            if full and self._ready is None:
                self._ready = self._at
            if not full and (self._full or self._steady):
                # Filled again without a jump of ours: the disc made one, or a
                # drive was too slow. Either way only libvlc knows where it is.
                ours = self._ready is not None and self._at - self._ready < LATE
                self._begin(self._reckoned() if ours else None)
            self._full, self._still = full, self._at

    def heard(self, position: int) -> None:
        """libvlc gave the time."""
        with self._lock:
            self._hear(max(0, position))

    def read(self, given: int) -> int:
        """The time to show. ``given`` is what libvlc answers when it is asked."""
        with self._lock:
            if given != self._given:
                # After a jump libvlc may know the time and tell nobody.
                self._hear(given)
            else:
                self._count()
            if self._stands() and self._ready is not None:
                if self._at - self._still >= (SETTLED if self._full else EMPTIED):
                    self._low = self._high = given
            now = given if self._steady else self._reckoned()
            if not 0 < self._shown - now <= HELD:
                self._shown = now
            return self._shown

    def _begin(self, place: int | None) -> None:
        #: Where the film was started, if that is known.
        self._place = place
        #: How long it has played since, in milliseconds, counted up to ``_at``.
        #: And how long it may have, had there been film enough.
        self._played, self._at = 0.0, time.monotonic()
        self._passed = 0.0
        #: The lowest and the highest libvlc gave: where the film was when the
        #: count began, and how far it was read.
        self._low, self._high = place, place
        #: Whether its buffer is full, and whether it is believed.
        self._full = self._steady = False
        #: When it last gave the time. Since when it keeps time, and with what.
        self._last = self._since = self._at
        self._pace = 0.0
        #: When it last gave another answer, or said a word about its buffer.
        self._still = self._at

    def _stands(self) -> bool:
        """Jumped while the film is paused, and nothing has played since."""
        return not self._runs and self._played == 0

    def _count(self) -> None:
        now = time.monotonic()
        if self._runs and self._full:
            self._played += (now - self._at) * 1000
            self._passed += (now - self._at) * 1000
            if self._low is not None and self._high is not None:
                # There is no film to play beyond the highest, give or take a
                # step. So a drive or a computer that hangs is not counted.
                self._played = min(self._played, self._high + STEP - self._low)
        self._at = now

    def _hear(self, position: int) -> None:
        self._count()
        if position != self._given:
            self._given, self._still = position, self._at
        if self._steady:
            return
        pace = position - self._at * 1000
        if abs(pace - self._pace) > STEP or self._at - self._last > PAUSE:
            self._since, self._pace = self._at, pace
        self._last = self._at
        self._steady = self._at - self._since >= STEADY
        behind = self._place is not None and position < self._place - BEHIND
        if self._stands():
            # Nothing is read ahead of a paused film, so this is where the picture
            # is, and that may be seconds past the place. Far before the place it
            # may also be a late word, from before the jump: see SETTLED.
            if not behind:
                self._low = self._high = position
        elif self._full and not behind:
            if self._low is not None and position <= self._low + self._passed + STEP:
                # No further than the film can be by now. So there was film
                # enough, and the count was held for nothing.
                self._played = max(self._played, min(self._passed, position - self._low))
            self._passed = self._played
            start = position - self._played + HALF
            self._low = start if self._low is None else min(self._low, start)
            self._high = position if self._high is None else max(self._high, position)

    def _reckoned(self) -> int:
        if self._low is None or self._high is None:
            return self._given
        return int(max(0, min(self._low + self._played, self._high)))


__all__ = ["CarriedClock"]
