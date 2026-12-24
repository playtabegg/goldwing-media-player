"""An audio CD on Linux: the disc is a drive with music in it, and no folder.

Windows and a Mac both show a CD's tracks as files. Linux does not, so the
drive is asked for the disc's table of contents: where each track begins, and
which ones are files for a computer and not music. The names, where the disc
carries any, are CD-TEXT, laid out the same for every system. libvlc then plays
the drive, one track at a time. Nothing is asked of the internet.

A desktop may put up a folder of its own for the disc, with made-up files in
it. That folder is not the disc and is not used.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

from . import linux_ask
from .mac_audio_cd import BLOCKS_PER_SECOND
from .mac_cd_text import CdText, understand

#: What the table calls the end of the disc.
_THE_END = 0xAA
#: Between the music and a second session lie the end of the one, the beginning
#: of the other and a pause: 1 minute 30, 1 minute, and 2 seconds.
_BETWEEN_SESSIONS = (90 + 60 + 2) * BLOCKS_PER_SECOND


@dataclass(frozen=True)
class CdTrack:
    number: int
    start: int
    end: int
    is_data: bool

    @property
    def duration_ms(self) -> int:
        return max(0, self.end - self.start) * 1000 // BLOCKS_PER_SECOND


@dataclass(frozen=True)
class Table:
    tracks: tuple[CdTrack, ...]

    @property
    def music(self) -> tuple[CdTrack, ...]:
        return tuple(track for track in self.tracks if not track.is_data)

    @property
    def is_an_album(self) -> bool:
        """Music from the first track on. A game with its music behind it is a game."""
        return bool(self.tracks) and not self.tracks[0].is_data


def understand_table(tracks: bytes, sessions: bytes = b"") -> Table | None:
    """The drive's own words: four bytes, then eight for each track and for the end."""
    marks = sorted(
        (int.from_bytes(entry[4:8], "big"), entry[2], bool(entry[1] & 0x04))
        for entry in (tracks[at : at + 8] for at in range(4, len(tracks) - 7, 8))
    )
    if len(marks) < 2 or marks[-1][1] != _THE_END:
        return None
    # The first track of the last session, and how many sessions there are.
    second = sessions[6] if len(sessions) >= 12 and sessions[3] > sessions[2] else 0
    found = []
    for (start, number, is_data), (following, next_number, _) in pairwise(marks):
        end = following
        if second and next_number == second and not is_data:
            end -= _BETWEEN_SESSIONS
        found.append(CdTrack(number, start, max(start, end), is_data))
    return Table(tuple(found))


def table(device: str) -> Table | None:
    """What is on the disc in ``/dev/sr0``. ``None`` when the drive has no such table."""
    try:
        tracks = linux_ask.table_of_contents(device, linux_ask.TRACKS)
    except OSError:
        return None
    try:
        sessions = linux_ask.table_of_contents(device, linux_ask.SESSIONS)
    except OSError:
        sessions = b""
    return understand_table(tracks, sessions)


def names(device: str) -> CdText:
    """The names on the disc. Empty for the many that have none."""
    try:
        return understand(linux_ask.table_of_contents(device, linux_ask.CD_TEXT))
    except OSError:
        return CdText()


__all__ = ["CdTrack", "Table", "names", "table", "understand_table"]
