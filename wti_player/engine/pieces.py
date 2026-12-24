"""Reading a DVD's video as the disc's tables lay it out.

The pages of a DVD's menu lie one after another in a single file, and each one
is a run of sectors that the tables name. libvlc plays files whole, so it went
through every page in turn under the first page's buttons.

A film is the other way round: a DVD splits it into files of a gigabyte. libvlc
can join files, but between two of them it hears "nothing left" once, and its
reader for DVDs takes that for the end. The film stopped there.

So libvlc is handed the sectors instead, by four small functions that it reads
through. They are called from its own threads. None of them may raise, and all
of them have to live as long as libvlc may still call them.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from collections.abc import Sequence
from io import RawIOBase
from itertools import pairwise
from pathlib import Path
from types import ModuleType
from typing import Any

from .introduction import PADDING_SECTOR, believed, closing, introduction, streams_in

log = logging.getLogger(__name__)

#: A DVD's sector.
SECTOR = 2048

#: How much of a film's start is looked through for the sounds it should have.
#: They come many times a second, and this is a second at the least.
LOOK_AHEAD = 512 * SECTOR

#: The most to hand over at a time. libvlc asks for sixteen megabytes, and
#: shows nothing until it has them: seconds, from a disc in a drive. Given less
#: it starts with that, and asks again.
HELPING = 64 * SECTOR

#: What a scratch takes with it at the least: a DVD's sectors are written, and
#: put right again, sixteen at a time.
PATCH = 16 * SECTOR
#: How far apart two times in the tables may be for the time to be counted
#: between them. A disc's time map has one every few seconds; its chapters are
#: minutes apart.
CLOSE_TOGETHER_MS = 15_000
#: How often in a row something may be left out before the film is given up.
#: Each time it is four times as much: from 32 KB to 8 MB, some ten seconds.
MOST_MISSES = 5


def _size_of(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError as error:
        log.warning("could not measure %s: %s", path, error)
        return 0


class Pieces:
    """Runs of sectors, read as if they were a file of their own.

    ``paths`` are counted through as one, the way a DVD counts them. Without
    ``sectors`` that is all of them. ``streams`` are the numbers of the sounds
    and subtitles to announce in front: see :mod:`.introduction`. ``places``
    are times, and how many sectors come before each.
    """

    def __init__(
        self,
        paths: Path | Sequence[Path],
        sectors: Sequence[tuple[int, int]] = (),
        streams: Sequence[int] = (),
        places: Sequence[tuple[int, int]] = (),
    ) -> None:
        self.paths = (paths,) if isinstance(paths, Path) else tuple(paths)
        self.streams = tuple(streams)
        self.places = tuple(places)
        #: Which of the streams libvlc has been told of, once it is reading.
        self.introduced: tuple[int, ...] = ()
        #: Set, from any thread, when nobody waits for this any more.
        self.unwanted = False
        #: Every stretch to read: the file, where in it, and how long, in bytes.
        self.runs = self._laid_out(sectors)
        self._lead = self._tail = b""
        self._handle: RawIOBase | None = None
        self._open_path: Path | None = None
        self._place = 0
        self._ready = False
        self._forgive()
        self._lock = threading.Lock()

    def _laid_out(self, sectors: Sequence[tuple[int, int]]) -> list[tuple[Path, int, int]]:
        files: list[tuple[Path, int, int]] = []
        end = 0
        for path in self.paths:
            start, end = end, end + _size_of(path)
            files.append((path, start, end))
        if sectors:
            wanted = [
                (first * SECTOR, (last + 1) * SECTOR)
                for first, last in sectors
                if 0 <= first <= last
            ]
        else:
            wanted = [(0, end)]
        return [
            (path, max(begin, start) - start, min(stop, finish) - max(begin, start))
            for begin, stop in wanted
            for path, start, finish in files
            if max(begin, start) < min(stop, finish)
        ]

    @property
    def size(self) -> int:
        film = sum(length for _path, _start, length in self.runs)
        return len(self._lead) + film + len(self._tail)

    def share_before(self, time_ms: int, length_ms: int) -> float | None:
        """How much of all this comes before ``time_ms``: 0 is none, 1 is all.

        libvlc can work that out itself, and does it badly. It goes by the
        length alone, as if every minute were as large as the next, and starts
        from the wrong moment: the very beginning came out as before the film,
        which it takes for the end. ``None`` when we cannot say either.
        """
        size = self.size
        if not size:
            return None
        places = self.places or ((0, 0), (length_ms, (size - len(self._lead)) // SECTOR))
        for (begin, before), (end, after) in pairwise(places):
            if begin <= time_ms < end:
                sectors = before + (after - before) * (time_ms - begin) // (end - begin)
                break
        else:
            if places[-1][0] <= 0:
                return None
            sectors = 0 if time_ms <= 0 else places[-1][1]
        # A little before the sector and not after it: libvlc looks for the
        # next one to start, and takes a share that is not quite exact.
        there = len(self._lead) + sectors * SECTOR - SECTOR // 2 if sectors > 0 else 0
        return min(max(there, 0), size) / size

    @property
    def length_ms(self) -> int:
        """How long all this runs by the disc's tables. 0 when they do not say."""
        return self.places[-1][0] if self.places else 0

    def time_at(self, share: float) -> int:
        """The time that has so much of all this before it: :meth:`share_before`, backwards."""
        sectors = (share * self.size - len(self._lead)) / SECTOR
        for (begin, before), (end, after) in pairwise(self.places):
            if sectors < after:
                return begin + int((end - begin) * max(0, sectors - before) / (after - before))
        return self.length_ms

    def times_around(self, share: float) -> tuple[int, int]:
        """The two times in the tables that :meth:`time_at` lies between.

        How a film comes from one to the other the tables do not say. A quiet
        minute takes less room than a busy one.
        """
        sectors = (share * self.size - len(self._lead)) / SECTOR
        found = (0, self.length_ms)
        for (begin, _before), (end, after) in pairwise(self.places):
            found = (begin, end)
            if sectors < after:
                break
        return found

    @property
    def is_close_meshed(self) -> bool:
        """Do the tables say often enough where a film has got to, to go by them alone?"""
        return all(end - begin <= CLOSE_TOGETHER_MS for (begin, _), (end, _) in pairwise(self.places))

    def open(self) -> bool:
        with self._lock:
            self._let_go()
            self._place = 0
            self._lead = self._tail = b""
            self.unwanted = False
            self._forgive()
            try:
                self._take(self.runs[0][0] if self.runs else self.paths[0])
                self._introduce()
            except OSError as error:
                log.warning("could not open %s: %s", self.paths[0], error)
                self._let_go()
                return False
            self._ready = True
            return True

    def _introduce(self) -> None:
        tail = closing(self.length_ms)
        if not self.runs or not (self.streams or tail):
            return
        path, start, length = self.runs[0]
        length = min(LOOK_AHEAD, length)
        try:
            beginning = self._handle_at(start).read(min(HELPING, length))
        except OSError:
            # A film that cannot be read from its first moment does not open.
            beginning = self._handle_at(start).read(min(PATCH, length))
        try:
            beginning += self._handle_at(start + len(beginning)).read(length - len(beginning))
        except OSError as error:
            log.warning("could not read all of the beginning of %s: %s", path, error)
        streams = believed(self.streams, streams_in(beginning))
        self._lead = introduction(beginning[:SECTOR], streams, measured=bool(tail))
        if self._lead:
            self.introduced, self._tail = streams, tail

    def _take(self, path: Path) -> None:
        """Have this file open, and no other."""
        if self._open_path != path:
            self._let_go()
            # Unbuffered: what was read before a scratch is handed over, and
            # not thrown away with the error.
            self._handle = path.open("rb", buffering=0)
            self._open_path = path

    def _handle_at(self, place: int) -> RawIOBase:
        self._handle.seek(place)
        return self._handle

    def read(self, count: int) -> bytes | None:
        """The next bytes: none at the end, ``None`` when the disc would not say.

        Never more than one :data:`HELPING`, whatever is asked for.
        """
        with self._lock:
            if not self._ready or self.unwanted:
                return None
            found = self._read_at(self._place, min(count, HELPING))
            self._place += len(found or b"")
            return found

    def _read_at(self, place: int, count: int) -> bytes | None:
        if place < len(self._lead):
            return self._lead[place : place + count]
        place -= len(self._lead)
        for path, start, length in self.runs:
            if place < length:
                return self._read_from(path, start + place, min(count, length - place))
            place -= length
        return self._tail[place : place + count]

    # -- a disc with a scratch ---------------------------------------------
    #
    # libvlc takes one read that fails for the end of the film, and it reads a
    # good way ahead. So a scratch would end the film before it is reached, and
    # a jump past it would end it too. What cannot be read is left out instead,
    # and the film goes on after it.

    def _forgive(self) -> None:
        self._misses = 0
        #: Up to here in all this, small helpings are asked of the disc.
        self._careful_until = 0
        #: And up to here nothing is.
        self._left_out_until = 0

    def _read_from(self, path: Path, place: int, count: int) -> bytes | None:
        if self._place < self._left_out_until:
            return _nothing_there(place, min(count, self._left_out_until - self._place))
        first = min(count, PATCH) if self._place < self._careful_until else count
        found = self._ask(path, place, first)
        if found is None and self.unwanted:
            return None  # Each time can take a drive many seconds.
        if found is None and first > PATCH:
            # Perhaps only the end of it is scratched.
            self._careful_until = self._place + first
            first = PATCH
            found = self._ask(path, place, first)
        if found is not None:
            self._misses = 0
            return found
        if self._misses >= MOST_MISSES or not os.path.exists(path):
            return None
        size = PATCH * 4**self._misses
        self._misses += 1
        self._left_out_until = self._place + size
        self._careful_until = max(self._careful_until, self._left_out_until + PATCH)
        return _nothing_there(place, min(count, size))

    def _ask(self, path: Path, place: int, count: int) -> bytes | None:
        try:
            self._take(path)
            return self._handle_at(place).read(count)
        except OSError as error:
            log.warning("could not read %s at %d: %s", path, place, error)
            return None

    def seek(self, place: int) -> bool:
        with self._lock:
            if not self._ready or not 0 <= place <= self.size:
                return False
            self._place = place
            self._forgive()
            return True

    def close(self) -> None:
        with self._lock:
            self._ready = False
            self._let_go()

    def _let_go(self) -> None:
        if self._handle is not None:
            self._handle.close()
        self._handle = self._open_path = None


def _nothing_there(place: int, count: int) -> bytes:
    """Sectors a film's reader passes over, as they would lie at ``place`` in a file."""
    begin = place % SECTOR
    return (PADDING_SECTOR * ((begin + count) // SECTOR + 1))[begin : begin + count]


def media_of(vlc: ModuleType, instance: Any, pieces: Pieces) -> tuple[Any, tuple]:
    """A libvlc media that reads ``pieces``, and what has to be kept for it."""
    decorators = vlc.CallbackDecorators

    @decorators.MediaOpenCb
    def opened(_opaque, _data, size):
        if not pieces.open():
            return -1
        size[0] = pieces.size
        return 0

    @decorators.MediaReadCb
    def read(_opaque, into, count):
        found = pieces.read(int(count))
        if found is None:
            return -1
        ctypes.memmove(into, found, len(found))
        return len(found)

    @decorators.MediaSeekCb
    def sought(_opaque, place):
        return 0 if pieces.seek(int(place)) else -1

    @decorators.MediaCloseCb
    def closed(_opaque):
        pieces.close()

    media = instance.media_new_callbacks(opened, read, sought, closed, None)
    return media, (opened, read, sought, closed, pieces)


__all__ = ["SECTOR", "Pieces", "media_of"]
