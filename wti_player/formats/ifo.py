"""Read a DVD's structure from its own IFO files.

The Player does not ship a DVD engine, and that is deliberate: the ones that
exist carry a CSS descrambler, and we would rather pay for the key than break
the lock. So DVD support is built the same way Blu-ray support is — we read
the disc's own tables ourselves, and hand libvlc the video.

The happy consequence is that there is no encrypted path anywhere in this
code. It reads `VIDEO_TS.IFO` and `VTS_nn_0.IFO`, which are never scrambled on
any disc, and works out titles, chapters, durations and stream lists. The
video is then the VOB files, which libvlc plays as the program streams they
are. On a protected disc the VOBs are scrambled, their packet headers say so,
and the Player says so plainly. Nothing here can decrypt anything, by
construction.

Field layouts follow libdvdread's ``ifo_types.h``, which is the practical
authority on what real discs contain.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from ..litter import matching, spelled
from .dvd_vm import chain_linked_to

#: A DVD sector. Every offset in an IFO is counted in these.
SECTOR = 2048

VMG_MAGIC = b"DVDVIDEO-VMG"
VTS_MAGIC = b"DVDVIDEO-VTS"

# The format's own maxima. Every count in an IFO is a 16-bit field the disc
# fills in, and a disc that lies about one is either damaged or hostile.
# Clamping to what the specification allows costs nothing on a real disc and
# is the difference between a bad disc and a hung program.

#: DVD-Video allows 99 titles in a title set, and 99 across the disc.
MAX_TITLES_PER_SET = 99
MAX_TITLES = 99
#: And 99 chapters in a title.
MAX_CHAPTERS = 99
#: Program chains per table. The specification's own ceiling.
MAX_CHAINS = 999
#: And 2048 places in a chain's map of its time.
MAX_TIMES = 2048

#: Menu language units on a disc. DVD-Video allows sixteen; this is generous
#: to a disc that stretched the format, and still not 65535.
MAX_LANGUAGE_UNITS = 64

#: And how many menus to collect in total, across every language. A disc with
#: more than this is not a disc with a lot of menus, and the count is read on
#: insertion while somebody waits for a window to paint.
MAX_MENUS = 2000

#: Where the sixteen-colour palette sits inside a program chain. Used, not
#: decorative: it was defined here and the parser called with the literal,
#: so changing it changed nothing and a test could not tell.
_PGC_PALETTE = 0xA4

#: And the rest of what a menu's chain says about itself: which picture stream
#: its buttons are drawn in for each shape of screen, the chains either side of
#: it, and the program that runs before and after it.
_PGC_SOUNDS = 0x0C
_PGC_SUBPICTURES = 0x1C
_PGC_NEIGHBOURS = 0x9C
_PGC_COMMANDS = 0xE4

#: The most commands one chain can have.
MAX_COMMANDS = 255

#: Where the tables live in VMGI_MAT and VTSI_MAT, in sectors.
_VMG_TT_SRPT = 0xC4
_VTS_TITLE_VOBS = 0xC4
_VTS_PTT_SRPT = 0xC8
_VTS_PGCIT = 0xCC
_VTS_TMAPTI = 0xD4

#: VTS stream attributes.
_VTS_VIDEO_ATTR = 0x200
_VTS_AUDIO_COUNT = 0x203
_VTS_AUDIO_ATTR = 0x204
_VTS_SUBP_COUNT = 0x255
_VTS_SUBP_ATTR = 0x256

_AUDIO_FORMATS = {0: "AC-3", 2: "MPEG-1", 3: "MPEG-2", 4: "LPCM", 6: "DTS"}
_AUDIO_CHANNELS = {0: "mono", 1: "stereo"}

#: The number a sound stream has in the video files, by how it is coded: these
#: and its place. A subpicture's is 0x20 and its place.
_AUDIO_STREAMS = {"AC-3": 0x80, "DTS": 0x88, "LPCM": 0xA0, "MPEG-1": 0xC0, "MPEG-2": 0xC0}
_SUBPICTURE_STREAMS = 0x20

#: What a stream is for, when the disc says that it is not the ordinary one.
COMMENTARY, DESCRIBED, CAPTIONS, FORCED = "commentary", "described", "captions", "forced"
_AUDIO_PURPOSES = {2: DESCRIBED, 3: COMMENTARY, 4: COMMENTARY}
_SUBTITLE_PURPOSES = {
    5: CAPTIONS, 6: CAPTIONS, 7: CAPTIONS, 9: FORCED,
    13: COMMENTARY, 14: COMMENTARY, 15: COMMENTARY,
}


class IfoError(ValueError):
    """This is not a DVD structure we can read."""


def _u8(data: bytes, offset: int) -> int:
    return data[offset]


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def _bcd(value: int) -> int:
    return ((value >> 4) & 0x0F) * 10 + (value & 0x0F)


def dvd_time_ms(data: bytes, offset: int) -> int:
    """A ``dvd_time_t``: BCD hours, minutes, seconds, then frames and a rate.

    The top two bits of the fourth byte are the frame rate — 0b11 is 30 fps
    (meaning 29.97), 0b10 is 25. Discs in the wild do leave that field zero,
    which is why an unknown rate falls back to 30 rather than dividing by it.
    """
    return _time_ms(data[offset : offset + 4])


@lru_cache(maxsize=4096)
def _time_ms(time: bytes) -> int:
    """A film's cells are mostly of a few lengths, and a false table's of one."""
    hours = _bcd(time[0])
    minutes = _bcd(time[1])
    seconds = _bcd(time[2])
    frame_byte = time[3]
    frames = _bcd(frame_byte & 0x3F)
    rate = {0b11: 30000 / 1001, 0b10: 25.0}.get((frame_byte >> 6) & 0x03, 30000 / 1001)
    total = hours * 3600 + minutes * 60 + seconds
    return int(total * 1000 + (frames / rate) * 1000)


@dataclass(frozen=True)
class AudioStream:
    number: int
    coding: str
    language: str
    channels: int
    #: What it is for, when it is not the film's ordinary sound.
    purpose: str = ""
    #: Its number in the video files, when the title says it has this sound.
    stream: int | None = None

    @property
    def name(self) -> str:
        parts = [self.language.upper() if self.language else f"Track {self.number + 1}"]
        parts.append(self.coding)
        if self.channels:
            parts.append(_AUDIO_CHANNELS.get(self.channels - 1, f"{self.channels}ch"))
        return " ".join(parts)


@dataclass(frozen=True)
class SubtitleStream:
    number: int
    language: str
    purpose: str = ""
    #: The one of its streams that is drawn for the whole picture.
    stream: int | None = None
    #: And those drawn for a wide picture on an old, narrow television.
    copies: tuple[int, ...] = ()

    @property
    def name(self) -> str:
        return self.language.upper() if self.language else f"Subtitle {self.number + 1}"


@dataclass(frozen=True)
class Cell:
    """One cell of a program chain: a span of sectors and how long it runs."""

    first_sector: int
    last_sector: int
    duration_ms: int
    #: How long the last picture stands: 255 is until somebody presses something.
    still_seconds: int = 0
    #: Which of the chain's cell commands runs after it, counted from 1.
    command: int = 0
    #: One of several angles, or laid between the sectors of another cell.
    shared: bool = False


@dataclass(frozen=True)
class ProgramChain:
    """A PGC: the thing a DVD actually plays."""

    number: int
    duration_ms: int
    cells: tuple[Cell, ...]
    #: 1-based cell number each program starts at.
    program_cells: tuple[int, ...]
    #: Sixteen colours, as ``(Y << 16) | (Cb << 8) | Cr``. Everything a menu
    #: is drawn in comes out of this: the subpicture's four colours are four
    #: indices into it, and so are the four a lit button uses.
    palette: tuple[int, ...] = ()
    #: The disc's own small programs: before the chain, after it, and the ones
    #: a cell can call. Eight bytes to a command.
    before: tuple[bytes, ...] = ()
    after: tuple[bytes, ...] = ()
    cell_commands: tuple[bytes, ...] = ()
    #: Thirty-two words: is this subpicture there, and in which stream.
    subpictures: tuple[int, ...] = ()
    #: Eight words: is this sound there, and in which stream.
    sounds: tuple[int, ...] = ()
    #: Chain numbers. Zero is none.
    next_chain: int = 0
    previous_chain: int = 0
    parent_chain: int = 0

    def subpicture_stream(self, number: int, *, widescreen: bool) -> int | None:
        """The stream that holds subpicture ``number`` when all of the picture is shown.

        A 16:9 disc keeps each one two or three times over: for a wide screen,
        for the picture between two bars on an old television, and for one with
        its sides cut off. The buttons have moved in the last two.
        """
        if not 0 <= number < len(self.subpictures):
            return None
        word = self.subpictures[number]
        if not word >> 31:
            return None
        return (word >> (16 if widescreen else 24)) & 0x1F

    def audio_stream(self, number: int) -> int | None:
        """The place among its own kind that sound ``number`` has in the files."""
        if not 0 <= number < len(self.sounds) or not self.sounds[number] >> 15:
            return None
        return (self.sounds[number] >> 8) & 0x07

    def program_start_ms(self, program: int) -> int:
        """Where program ``program`` (1-based) starts, from the PGC's start."""
        if program < 1 or program > len(self.program_cells):
            return 0
        first_cell = self.program_cells[program - 1]
        if first_cell < 1:
            # Cell numbers are 1-based and come off the disc unchecked, so a
            # zero means cells[:-1] — the sum of every cell but the last, i.e.
            # chapter one placed nine minutes into a ten-minute film. It goes
            # straight onto the scrub bar and into the next-chapter key.
            return 0
        return sum(cell.duration_ms for cell in self.cells[: first_cell - 1])

    @property
    def first_sector(self) -> int:
        return self.cells[0].first_sector if self.cells else 0


@dataclass(frozen=True)
class Title:
    """A title as the disc's own table of contents lists it."""

    number: int
    title_set: int
    title_set_title: int
    chapter_count: int
    angle_count: int
    duration_ms: int = 0
    chapters_ms: tuple[int, ...] = ()
    audio: tuple[AudioStream, ...] = ()
    subtitles: tuple[SubtitleStream, ...] = ()
    #: Where in the title set's VOB stream this title starts.
    start_ms: int = 0
    #: The program chain it starts with, by its number in the title set.
    chain: int = 0
    #: Has that one no picture, and only commands that lead on from it?
    starts_with_commands: bool = False
    #: And do those lead nowhere but to other titles and to menus? Else it has a
    #: film of its own, in a chain that no title starts with.
    only_commands: bool = False
    #: How many of its chapters come before that film.
    chapters_before: int = 0
    #: The sectors of that stream that are this title and no other one, when the
    #: disc says plainly which they are.
    sectors: tuple[tuple[int, int], ...] = ()
    #: And how many of them come before a time: at the start of each cell, and
    #: every few seconds where the disc says so. The last is the title's end.
    places: tuple[tuple[int, int], ...] = ()

    @property
    def name(self) -> str:
        return f"Title {self.number}"

    def chapter(self, number: int) -> int:
        """Which of ``chapters_ms``, from 1, the disc means by this number."""
        return max(1, number - self.chapters_before)


@dataclass(frozen=True)
class Disc:
    """A whole DVD, read from its IFOs."""

    root: Path
    titles: tuple[Title, ...] = ()
    title_set_count: int = 0

    @property
    def main_feature(self) -> Title | None:
        """The longest title, which is the feature on every disc in practice."""
        films = [title for title in self.titles if not title.only_commands] or self.titles
        timed = [title for title in films if title.duration_ms]
        if not timed:
            return films[0] if films else None
        return max(timed, key=lambda title: title.duration_ms)

    def title(self, number: int) -> Title | None:
        for entry in self.titles:
            if entry.number == number:
                return entry
        return None

    def vob_files(self, title: Title) -> list[Path]:
        """The VOB files a title's video lives in, in order.

        ``VTS_01_0.VOB`` is the title set's *menu*, not its content, so it is
        left out — including it would put the menu in front of the film.
        """
        video_ts = spelled(self.root, "VIDEO_TS")
        if not video_ts.is_dir():
            video_ts = self.root
        return sorted(
            path
            for path in matching(video_ts, f"VTS_{title.title_set:02d}_[1-9].VOB")
            if path.is_file()
        )


def _parse_tt_srpt(data: bytes) -> list[Title]:
    """VMG's title search pointer table: every title on the disc."""
    start = _u32(data, _VMG_TT_SRPT) * SECTOR
    if start == 0 or start + 8 > len(data):
        raise IfoError("this DVD has no title table")
    count = min(_u16(data, start), MAX_TITLES)
    titles: list[Title] = []
    for index in range(count):
        entry = start + 8 + index * 12
        if entry + 12 > len(data):
            break
        titles.append(
            Title(
                number=index + 1,
                angle_count=_u8(data, entry + 1),
                chapter_count=_u16(data, entry + 2),
                title_set=_u8(data, entry + 6),
                title_set_title=_u8(data, entry + 7),
            )
        )
    return titles


#: What it is, how long its last picture stands, its command, its length, and
#: its first and last sector.
_CELL = struct.Struct(">BxBB4sI8xI")


def _parse_pgc(data: bytes, offset: int, number: int) -> ProgramChain:
    program_count = _u8(data, offset + 0x02)
    cell_count = _u8(data, offset + 0x03)
    duration = dvd_time_ms(data, offset + 0x04)
    program_map_offset = _u16(data, offset + 0xE6)
    cell_playback_offset = _u16(data, offset + 0xE8)

    program_cells: list[int] = []
    for index in range(program_count):
        position = offset + program_map_offset + index
        if position < len(data):
            program_cells.append(_u8(data, position))

    cells: list[Cell] = []
    for index in range(cell_count):
        base = offset + cell_playback_offset + index * 24
        if base + 24 > len(data):
            break
        kind, still, command, time, first, last = _CELL.unpack_from(data, base)
        cells.append(
            Cell(
                shared=bool(kind & 0x34),
                still_seconds=still,
                command=command,
                duration_ms=_time_ms(time),
                first_sector=first,
                last_sector=last,
            )
        )
    return ProgramChain(
        number=number,
        duration_ms=duration,
        cells=tuple(cells),
        program_cells=tuple(program_cells),
        palette=_parse_palette(data, offset + _PGC_PALETTE),
        sounds=struct.unpack_from(">8H", data, offset + _PGC_SOUNDS),
        subpictures=struct.unpack_from(">32I", data, offset + _PGC_SUBPICTURES),
        next_chain=_u16(data, offset + _PGC_NEIGHBOURS),
        previous_chain=_u16(data, offset + _PGC_NEIGHBOURS + 2),
        parent_chain=_u16(data, offset + _PGC_NEIGHBOURS + 4),
        **_parse_commands(data, offset),
    )


def _parse_commands(data: bytes, offset: int) -> dict[str, tuple[bytes, ...]]:
    """A chain's three lists of commands, by the names the chain gives them."""
    start = _u16(data, offset + _PGC_COMMANDS)
    if not start or offset + start + 8 > len(data):
        return {}
    place = offset + start + 8
    lists: dict[str, tuple[bytes, ...]] = {}
    for index, name in enumerate(("before", "after", "cell_commands")):
        count = min(_u16(data, offset + start + index * 2), MAX_COMMANDS)
        found = [data[at : at + 8] for at in range(place, place + count * 8, 8)]
        lists[name] = tuple(command for command in found if len(command) == 8)
        place += count * 8
    return lists


def _parse_palette(data: bytes, offset: int) -> tuple[int, ...]:
    """A program chain's sixteen colours.

    Stored on the disc as four bytes per entry: a reserved byte, then Y, Cr,
    Cb. Returned as ``(Y << 16) | (Cb << 8) | Cr`` — Cb and Cr swapped round
    — because that is the order :func:`dvd_spu.resolve_palette` expects, and
    doing it once here beats doing it at every call site and getting it wrong
    at one of them.
    """
    if offset + 64 > len(data):
        return ()
    out: list[int] = []
    for index in range(16):
        base = offset + index * 4
        luma = data[base + 1]
        chroma_red = data[base + 2]
        chroma_blue = data[base + 3]
        out.append((luma << 16) | (chroma_blue << 8) | chroma_red)
    return tuple(out)


def _parse_pgcit(data: bytes, start: int) -> dict[int, ProgramChain]:
    if start == 0 or start + 8 > len(data):
        return {}
    count = min(_u16(data, start), MAX_CHAINS)
    chains: dict[int, ProgramChain] = {}
    for index in range(count):
        entry = start + 8 + index * 8
        if entry + 8 > len(data):
            break
        pgc_offset = start + _u32(data, entry + 4)
        if pgc_offset + 0xEC > len(data):
            continue
        chains[index + 1] = _parse_pgc(data, pgc_offset, index + 1)
    return chains


def _parse_ptt_srpt(data: bytes, start: int) -> list[list[tuple[int, int]]]:
    """Per title in this set, the chapters as (program chain, program).

    Every number here comes off the disc, and two of them used to be trusted.
    A table claiming 65535 titles whose offsets alternate between 0 and 4 GB
    makes half of them re-scan the whole file in four-byte steps: no read goes
    out of bounds, nothing raises, and the Player sits there allocating until
    the machine gives up. It happens on insertion, before anybody has pressed
    anything.

    So: the format's own maxima are enforced, and an offset table that does
    not climb is refused rather than walked.
    """
    if start == 0 or start + 8 > len(data):
        return []
    count = min(_u16(data, start), MAX_TITLES_PER_SET)
    if start + 8 + count * 4 > len(data):
        return []
    last_byte = min(_u32(data, start + 4), len(data))
    offsets = [_u32(data, start + 8 + index * 4) for index in range(count)]

    titles: list[list[tuple[int, int]]] = []
    for index, offset in enumerate(offsets):
        end = offsets[index + 1] if index + 1 < len(offsets) else last_byte + 1
        chapters: list[tuple[int, int]] = []
        position = start + offset
        # A title's chapter list runs from its own offset to the next one.
        # An entry that does not move forward is a corrupt table, not a
        # title with a lot of chapters.
        stop = min(start + end, len(data), position + MAX_CHAPTERS * 4)
        while position + 4 <= stop:
            chapters.append((_u16(data, position), _u16(data, position + 2)))
            position += 4
        titles.append(chapters)
    return titles


def _parse_streams(data: bytes) -> tuple[tuple[AudioStream, ...], tuple[SubtitleStream, ...]]:
    audio: list[AudioStream] = []
    count = min(_u8(data, _VTS_AUDIO_COUNT), 8)
    for index in range(count):
        base = _VTS_AUDIO_ATTR + index * 8
        if base + 8 > len(data):
            break
        attributes = _u8(data, base)
        coding = _AUDIO_FORMATS.get((attributes >> 5) & 0x07, "unknown")
        channels = (_u8(data, base + 1) & 0x07) + 1
        language = ""
        if (attributes >> 2) & 0x03 == 1:
            language = data[base + 2 : base + 4].decode("latin-1").strip("\x00 ")
        audio.append(
            AudioStream(
                number=index,
                coding=coding,
                language=language,
                channels=channels,
                purpose=_AUDIO_PURPOSES.get(_u8(data, base + 5), ""),
            )
        )

    subtitles: list[SubtitleStream] = []
    count = min(_u8(data, _VTS_SUBP_COUNT), 32)
    for index in range(count):
        base = _VTS_SUBP_ATTR + index * 6
        if base + 6 > len(data):
            break
        language = ""
        # In the lowest two bits, where a sound has it two bits higher.
        if _u8(data, base) & 0x03 == 1:
            language = data[base + 2 : base + 4].decode("latin-1").strip("\x00 ")
        purpose = _SUBTITLE_PURPOSES.get(_u8(data, base + 5), "")
        subtitles.append(SubtitleStream(number=index, language=language, purpose=purpose))
    return tuple(audio), tuple(subtitles)


def _sounds_of(chain: ProgramChain, audio: tuple[AudioStream, ...]) -> tuple[AudioStream, ...]:
    """The title set's sounds, each with the number it has in the files for this chain."""
    out: list[AudioStream] = []
    for sound in audio:
        place, first = chain.audio_stream(sound.number), _AUDIO_STREAMS.get(sound.coding)
        known = place is not None and first is not None
        out.append(replace(sound, stream=first + place) if known else sound)
    return tuple(out)


def _subtitles_of(
    chain: ProgramChain, subtitles: tuple[SubtitleStream, ...], *, widescreen: bool
) -> tuple[SubtitleStream, ...]:
    """The same for its subtitles, which a wide film keeps more than once."""
    wanted = {
        line.number: _SUBPICTURE_STREAMS + place
        for line in subtitles
        if (place := chain.subpicture_stream(line.number, widescreen=widescreen)) is not None
    }
    out: list[SubtitleStream] = []
    for line in subtitles:
        if line.number not in wanted:
            out.append(line)
            continue
        word = chain.subpictures[line.number]
        others = {_SUBPICTURE_STREAMS + (word >> shift & 0x1F) for shift in (24, 16, 8, 0)}
        copies = sorted(others - set(wanted.values())) if widescreen else ()
        out.append(replace(line, stream=wanted[line.number], copies=tuple(copies)))
    return tuple(out)


def _time_map(data: bytes, chain: int) -> dict[int, int]:
    """Which sector of the title set a chain has come to, every few seconds.

    A disc need not have the table. By time in milliseconds.
    """
    table = _u32(data, _VTS_TMAPTI) * SECTOR
    if not table or not 1 <= chain <= _u16(data, table):
        return {}
    start = table + _u32(data, table + 8 + (chain - 1) * 4)
    seconds, count = _u8(data, start), min(_u16(data, start + 2), MAX_TIMES)
    if not seconds or start + 4 + count * 4 > len(data):
        return {}
    # The highest bit says that the video's own clock starts again there.
    words = struct.unpack_from(f">{count}I", data, start + 4)
    return {
        number * seconds * 1000: word & 0x7FFFFFFF for number, word in enumerate(words, 1)
    }


def _open_ended(chains: dict[int, ProgramChain], beginnings: set[int]) -> set[int]:
    """The chains whose commands may go on in a film that no title starts with.

    Then that film belongs to theirs, though no table says so. Many discs end
    all their titles in one chain that has only commands, and what counts is
    where those lead. ``beginnings`` are the chains that titles start with.
    """
    leading_to: dict[int, list[int]] = {}
    for number, chain in chains.items():
        commands = (*chain.before, *chain.cell_commands, *chain.after)
        for target in {chain.next_chain, *map(chain_linked_to, commands)}:
            if target in chains:
                leading_to.setdefault(target, []).append(number)
    # Backwards, from the films without a name.
    waiting = [n for n, chain in chains.items() if chain.cells and n not in beginnings]
    found: set[int] = set()
    while waiting:
        for number in leading_to.get(waiting.pop(), ()):
            if number not in found:
                found.add(number)
                if not chains[number].cells:
                    waiting.append(number)
    return found


def _laid_out(
    entries: list[tuple[int, int]],
    chains: dict[int, ProgramChain],
    open_ended: set[int],
    clock: dict[int, int],
) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    """What a title plays, as runs of its title set's sectors, and when it gets where.

    Both are empty when it is not plain. A title of more than one chain, one
    with a choice of angles, and one woven into another are left to be played
    the way they lie in the files. ``open_ended`` are the chains that may go on
    in a film without a name, and ``clock`` is the chain's :func:`_time_map`.
    """
    numbers = {chain for chain, _program in entries}
    chain = chains.get(entries[0][0]) if len(numbers) == 1 else None
    if chain is None or not chain.cells:
        return (), ()
    following = chains.get(chain.next_chain)
    if following is not None and following.cells:
        return (), ()
    if chain.number in open_ended:
        return (), ()
    runs: list[tuple[int, int]] = []
    places: list[tuple[int, int]] = []
    ticks = list(clock.items())
    time = sectors = tick = 0
    for cell in chain.cells:
        if cell.shared or cell.last_sector < cell.first_sector:
            return (), ()
        if runs and runs[-1][1] + 1 == cell.first_sector:
            runs[-1] = (runs[-1][0], cell.last_sector)
        else:
            runs.append((cell.first_sector, cell.last_sector))
        places.append((time, sectors))
        while tick < len(ticks) and ticks[tick][0] < time + cell.duration_ms:
            (when, sector), tick = ticks[tick], tick + 1
            inside = sectors + sector - cell.first_sector
            # Only what goes on from the one before. A wrong table is no help.
            if (
                cell.first_sector < sector <= cell.last_sector
                and when > places[-1][0]
                and inside > places[-1][1]
            ):
                places.append((when, inside))
        time += cell.duration_ms
        sectors += cell.last_sector - cell.first_sector + 1
    return tuple(runs), (*places, (time, sectors))


def _video_ts(root: Path) -> Path:
    if (inside := spelled(root, "VIDEO_TS")).is_dir():
        return inside
    if root.name.upper() == "VIDEO_TS":
        return root
    return root / "VIDEO_TS"


def read(root: Path) -> Disc:
    """Read a DVD at ``root`` — a drive, a folder, or a VIDEO_TS directory."""
    video_ts = _video_ts(root)
    vmg_path = spelled(video_ts, "VIDEO_TS.IFO")
    if not vmg_path.is_file():
        raise IfoError("no VIDEO_TS.IFO, so this is not a DVD-Video disc")
    try:
        vmg = vmg_path.read_bytes()
    except OSError as exc:
        raise IfoError(f"VIDEO_TS.IFO could not be read: {exc}") from exc
    if not vmg.startswith(VMG_MAGIC):
        raise IfoError("VIDEO_TS.IFO does not start the way a DVD's does")

    try:
        titles = _parse_tt_srpt(vmg)
    except (struct.error, IndexError) as exc:
        raise IfoError(f"the title table is damaged: {exc}") from exc
    by_set: dict[int, list[Title]] = {}
    for title in titles:
        by_set.setdefault(title.title_set, []).append(title)

    filled: list[Title] = []
    for title_set, group in sorted(by_set.items()):
        vts_path = spelled(video_ts, f"VTS_{title_set:02d}_0.IFO")
        if not vts_path.is_file():
            filled.extend(group)
            continue
        try:
            vts = vts_path.read_bytes()
        except OSError:
            filled.extend(group)
            continue
        if not vts.startswith(VTS_MAGIC):
            filled.extend(group)
            continue

        try:
            chains = _parse_pgcit(vts, _u32(vts, _VTS_PGCIT) * SECTOR)
            chapters_by_title = _parse_ptt_srpt(vts, _u32(vts, _VTS_PTT_SRPT) * SECTOR)
            audio, subtitles = _parse_streams(vts)
            widescreen = (_u8(vts, _VTS_VIDEO_ATTR) >> 2) & 0x03 == 3
        except (struct.error, IndexError):
            # One damaged title set should not hide the rest of the disc.
            filled.extend(group)
            continue

        # Titles inside one set share its VOB stream, so a title's own start
        # is where its first program chain starts within that stream.
        #
        # Worked out once for the whole set, not once per chapter mark. It
        # used to be a sum over the whole chain table inside a double loop,
        # which at the format's own maxima is ~9900 walks of 999 entries:
        # 1.5 seconds of pure CPU, and _play_dvd_title runs read() again on
        # the GUI thread for every title change and every menu Play button.
        starts = _chain_starts(chains)
        beginnings = {each[0][0] for each in chapters_by_title if each}
        open_ended = _open_ended(chains, beginnings)
        nameless = {n for n, chain in chains.items() if chain.cells and n not in beginnings}
        for title in group:
            index = title.title_set_title - 1
            entries = (
                chapters_by_title[index] if 0 <= index < len(chapters_by_title) else []
            )
            marks: list[int] = []
            sectors, places = (), ()
            sounds, lines = audio, subtitles
            duration = 0
            start_ms = 0
            leads_on = False
            before = 0
            if entries:
                first_chain = chains.get(entries[0][0])
                if first_chain is not None:
                    # One with nothing at all in it could not be read.
                    leads_on = not first_chain.cells and bool(
                        first_chain.before or first_chain.after or first_chain.next_chain
                    )
                    if leads_on:
                        # Its own chapters may say which one is its film.
                        before = next((i for i, (n, _) in enumerate(entries) if n in nameless), 0)
                        first_chain = chains[entries[before][0]]
                    start_ms = starts.get(entries[before][0], 0)
                    duration = first_chain.duration_ms
                    sounds = _sounds_of(first_chain, audio)
                    lines = _subtitles_of(first_chain, subtitles, widescreen=widescreen)
                try:
                    clock = _time_map(vts, entries[before][0])
                except (struct.error, IndexError):
                    clock = {}
                # What may lead to yet another film is not plain.
                plain = entries[0][0] not in open_ended
                sectors, places = _laid_out(
                    entries[before if plain else 0 :], chains, open_ended, clock
                )
                for chain_number, program in entries[before:]:
                    chain = chains.get(chain_number)
                    if chain is None:
                        continue
                    marks.append(
                        starts.get(chain_number, 0)
                        - start_ms
                        + chain.program_start_ms(program)
                    )
            filled.append(
                Title(
                    number=title.number,
                    title_set=title.title_set,
                    title_set_title=title.title_set_title,
                    chapter_count=title.chapter_count,
                    angle_count=title.angle_count,
                    duration_ms=duration,
                    chapters_ms=tuple(sorted({mark for mark in marks if mark >= 0})),
                    audio=sounds,
                    subtitles=lines,
                    start_ms=start_ms,
                    chain=entries[0][0] if entries else 0,
                    starts_with_commands=leads_on,
                    only_commands=leads_on and not before and entries[0][0] not in open_ended,
                    chapters_before=before,
                    sectors=sectors,
                    places=places,
                )
            )

    filled.sort(key=lambda title: title.number)
    return Disc(root=root, titles=tuple(filled), title_set_count=len(by_set))


def _chain_starts(chains: dict[int, ProgramChain]) -> dict[int, int]:
    """Where every program chain starts within its title set's stream.

    One pass in chain order, carrying a running total. The version this
    replaced summed the whole table afresh for every chapter mark on the
    disc, which is the same answer computed thousands of times.
    """
    running = 0
    starts: dict[int, int] = {}
    for number in sorted(chains):
        starts[number] = running
        running += chains[number].duration_ms
    return starts


# --------------------------------------------------------------------------
# Menus
#
# A disc's menus are program chains like any other, kept in a separate table
# indexed by language and by what kind of menu each one is. Finding the root
# menu means: open the language unit table, pick a language, then find the
# chain whose entry id says "root".
#
# There are two of these tables. VMGM_PGCI_UT in VIDEO_TS.IFO holds the disc's
# own menus; VTSM_PGCI_UT in each VTS_nn_0.IFO holds that title set's. Most
# discs put the menu people actually see in the title set's table.
# --------------------------------------------------------------------------

_VMG_PGCI_UT = 0xC8
_VTS_PGCI_UT = 0xD0
_VMG_MENU_VOBS = 0xC0
_VTS_MENU_VOBS = 0xC0

#: What the low nibble of a menu chain's entry id means.
MENU_KINDS = {
    2: "title",
    3: "root",
    4: "subtitle",
    5: "audio",
    6: "angle",
    7: "chapter",
}


@dataclass(frozen=True)
class Menu:
    """One menu on a disc: which chain plays it, and what kind it is."""

    kind: str
    language: str
    chain: ProgramChain
    #: Which table this came from: "disc" or "title-set".
    domain: str = "title-set"
    title_set: int = 0

    @property
    def name(self) -> str:
        return {
            "root": "Main menu",
            "title": "Title menu",
            "chapter": "Chapter menu",
            "audio": "Audio menu",
            "subtitle": "Subtitle menu",
            "angle": "Angle menu",
        }.get(self.kind, self.kind.title())


@dataclass(frozen=True)
class MenuSet:
    """Every menu found on a disc, and the files their video is in."""

    menus: tuple[Menu, ...] = ()
    #: Menu video lives in VIDEO_TS.VOB or VTS_nn_0.VOB, never the title VOBs.
    vob_files: tuple[Path, ...] = ()

    @property
    def has_menus(self) -> bool:
        return bool(self.menus)

    def of_kind(self, kind: str) -> Menu | None:
        for menu in self.menus:
            if menu.kind == kind:
                return menu
        return None

    @property
    def root(self) -> Menu | None:
        """What pressing "menu" should show: the root, or the next best thing."""
        for kind in ("root", "title", "chapter"):
            found = self.of_kind(kind)
            if found is not None:
                return found
        return self.menus[0] if self.menus else None


def _parse_pgci_ut(data: bytes, start: int, *, domain: str, title_set: int) -> list[Menu]:
    if start == 0 or start + 8 > len(data):
        return []
    try:
        # Both counts are unclamped u16s off the disc, and this runs on
        # insertion — identify() calls it only to decide whether to light the
        # Menu button. 65535 units of 65535 chains never finished: 24 MB to
        # 744 MB in twenty-five seconds and still climbing, with the window
        # not painting. The chain table next door has had MAX_CHAINS since
        # the day it was written; this one never got it.
        unit_count = min(_u16(data, start), MAX_LANGUAGE_UNITS)
        menus: list[Menu] = []
        for index in range(unit_count):
            if len(menus) >= MAX_MENUS:
                break
            entry = start + 8 + index * 8
            if entry + 8 > len(data):
                break
            language = data[entry : entry + 2].decode("latin-1").strip("\x00 ")
            unit_start = start + _u32(data, entry + 4)
            if unit_start + 8 > len(data):
                continue

            chain_count = min(_u16(data, unit_start), MAX_CHAINS)
            for chain_index in range(chain_count):
                if len(menus) >= MAX_MENUS:
                    break
                srp = unit_start + 8 + chain_index * 8
                if srp + 8 > len(data):
                    break
                entry_id = _u8(data, srp)
                kind = MENU_KINDS.get(entry_id & 0x0F)
                if kind is None:
                    continue
                pgc_offset = unit_start + _u32(data, srp + 4)
                if pgc_offset + 0xEC > len(data):
                    continue
                menus.append(
                    Menu(
                        kind=kind,
                        language=language,
                        chain=_parse_pgc(data, pgc_offset, chain_index + 1),
                        domain=domain,
                        title_set=title_set,
                    )
                )
        return menus
    except (struct.error, IndexError):
        return []


def read_menus(root: Path, title_set: int = 1) -> MenuSet:
    """Every menu on a disc: the title set's own, then the disc's.

    The title set's come first because that is the menu a viewer means when
    they press the menu button during a film.
    """
    video_ts = _video_ts(root)
    menus: list[Menu] = []
    vobs: list[Path] = []

    vts_path = spelled(video_ts, f"VTS_{title_set:02d}_0.IFO")
    if vts_path.is_file():
        try:
            vts = vts_path.read_bytes()
            if vts.startswith(VTS_MAGIC):
                menus += _parse_pgci_ut(
                    vts,
                    _u32(vts, _VTS_PGCI_UT) * SECTOR,
                    domain="title-set",
                    title_set=title_set,
                )
                menu_vob = spelled(video_ts, f"VTS_{title_set:02d}_0.VOB")
                if _u32(vts, _VTS_MENU_VOBS) and menu_vob.is_file():
                    vobs.append(menu_vob)
        except (OSError, struct.error):
            pass

    vmg_path = spelled(video_ts, "VIDEO_TS.IFO")
    if vmg_path.is_file():
        try:
            vmg = vmg_path.read_bytes()
            if vmg.startswith(VMG_MAGIC):
                menus += _parse_pgci_ut(
                    vmg, _u32(vmg, _VMG_PGCI_UT) * SECTOR, domain="disc", title_set=0
                )
                menu_vob = spelled(video_ts, "VIDEO_TS.VOB")
                if _u32(vmg, _VMG_MENU_VOBS) and menu_vob.is_file():
                    vobs.append(menu_vob)
        except (OSError, struct.error):
            pass

    return MenuSet(menus=tuple(menus), vob_files=tuple(vobs))


# --------------------------------------------------------------------------
# A menu's pages
#
# The menus above are the ones a remote control has a button for. Most of the
# pages of a menu have none: "Chapters 5 to 8" is only reached from the page
# before it, by the number of its chain. So here is every chain of a table,
# with or without a name.
# --------------------------------------------------------------------------

_VMG_FIRST_PLAY = 0x84
_MENU_VIDEO = 0x100


@dataclass(frozen=True)
class MenuUnit:
    """The pages of a menu in one language, by the number of their chain."""

    language: str
    chains: dict[int, ProgramChain]
    #: The ones that a remote control has a button for.
    kinds: dict[int, str]

    def of_kind(self, kind: str) -> int:
        """The chain that is this kind of menu. Zero when there is none."""
        return next((number for number, has in self.kinds.items() if has == kind), 0)


@dataclass(frozen=True)
class MenuTable:
    """All the menus of one domain: the disc's own, or those of a title set."""

    #: Zero is the disc's own.
    title_set: int = 0
    units: tuple[MenuUnit, ...] = ()
    #: The file their video is in, when it is there.
    vob: Path | None = None
    widescreen: bool = False
    #: The height of the picture, and of the page the buttons are placed on.
    lines: int = 480

    def of_kind(self, kind: str) -> tuple[MenuUnit, int] | None:
        for unit in self.units:
            number = unit.of_kind(kind)
            if number:
                return unit, number
        return None


def _table_file(root: Path, title_set: int) -> tuple[Path, bytes, int]:
    if title_set:
        name = f"VTS_{title_set:02d}_0"
        return spelled(_video_ts(root), f"{name}.IFO"), VTS_MAGIC, _VTS_PGCI_UT
    return spelled(_video_ts(root), "VIDEO_TS.IFO"), VMG_MAGIC, _VMG_PGCI_UT


def read_menu_table(root: Path, title_set: int) -> MenuTable:
    """Every page of the menus of a title set, or of the disc itself for zero.

    Empty for a disc without them, and for one that cannot be read.
    """
    path, magic, where = _table_file(root, title_set)
    try:
        data = path.read_bytes()
        if not data.startswith(magic):
            return MenuTable(title_set)
        units = _parse_menu_units(data, _u32(data, where) * SECTOR)
        video = _u16(data, _MENU_VIDEO)
        vob = spelled(path.parent, f"{path.name.split('.')[0]}.VOB")
        there = bool(_u32(data, _VTS_MENU_VOBS)) and vob.is_file()
    except (OSError, struct.error, IndexError):
        return MenuTable(title_set)
    return MenuTable(
        title_set=title_set,
        units=units,
        vob=vob if there else None,
        widescreen=(video >> 10) & 0x03 == 3,
        lines=576 if (video >> 12) & 0x03 == 1 else 480,
    )


def _parse_menu_units(data: bytes, start: int) -> tuple[MenuUnit, ...]:
    if start == 0 or start + 8 > len(data):
        return ()
    units: list[MenuUnit] = []
    read = 0
    for index in range(min(_u16(data, start), MAX_LANGUAGE_UNITS)):
        entry = start + 8 + index * 8
        if entry + 8 > len(data) or read >= MAX_MENUS:
            break
        unit_start = start + _u32(data, entry + 4)
        if unit_start + 8 > len(data):
            continue
        chains: dict[int, ProgramChain] = {}
        kinds: dict[int, str] = {}
        for chain in range(min(_u16(data, unit_start), MAX_CHAINS)):
            pointer = unit_start + 8 + chain * 8
            if pointer + 8 > len(data) or read >= MAX_MENUS:
                break
            offset = unit_start + _u32(data, pointer + 4)
            if offset + 0xEC > len(data):
                continue
            try:
                chains[chain + 1] = _parse_pgc(data, offset, chain + 1)
            except (struct.error, IndexError):
                continue
            read += 1
            kind = MENU_KINDS.get(_u8(data, pointer) & 0x0F)
            if kind is not None:
                kinds[chain + 1] = kind
        language = data[entry : entry + 2].decode("latin-1").strip("\x00 ")
        units.append(MenuUnit(language, chains, kinds))
    return tuple(units)


def read_first_play(root: Path) -> ProgramChain | None:
    """The program a disc runs when it is put in, if it has one."""
    try:
        data = spelled(_video_ts(root), "VIDEO_TS.IFO").read_bytes()
        offset = _u32(data, _VMG_FIRST_PLAY)
        if not data.startswith(VMG_MAGIC) or not offset or offset + 0xEC > len(data):
            return None
        return _parse_pgc(data, offset, 0)
    except (OSError, struct.error, IndexError):
        return None


def read_chains(root: Path, title_set: int) -> tuple[dict[int, ProgramChain], list[list[int]]]:
    """A title set's chains by number, and the ones each of its titles is made of."""
    path, magic, _ = _table_file(root, title_set)
    try:
        data = path.read_bytes()
        if not title_set or not data.startswith(magic):
            return {}, []
        chains = _parse_pgcit(data, _u32(data, _VTS_PGCIT) * SECTOR)
        titles = _parse_ptt_srpt(data, _u32(data, _VTS_PTT_SRPT) * SECTOR)
    except (OSError, struct.error, IndexError):
        return {}, []
    return chains, [
        [number for number in dict.fromkeys(chain for chain, _program in title) if number in chains]
        for title in titles
    ]
