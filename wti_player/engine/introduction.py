"""Telling libvlc which sounds and subtitles a DVD's film has, before it starts.

libvlc lists a track when the first of it comes along, and counts them in that
order. A film's first line of subtitles can be minutes in: until then there is
none to choose, and afterwards nobody can say which language "Track 2" is.

So the film is read with one sector of ours in front. It has an empty packet
for every stream the disc's tables name, in a known order, at the film's own
first moment. libvlc lists them all at once, and in that order.

And so is its length, or nearly. libvlc takes the last time in the files less
the first one, but a title can be made of several videos, and each has a clock
that starts from nothing. Then the length can come out as two seconds for two
hours, and libvlc's word on where the film is goes wrong with it. So one small
packet lies in front of the film and one behind it, a little less far apart
than the disc's tables say the film is long. They belong to a kind of stream
that libvlc goes by when it measures, and never plays. A film that has one
clock is longer than that, and libvlc finds its true length as ever.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

SECTOR = 2048

_PACK = b"\x00\x00\x01\xba"
_PRIVATE = b"\x00\x00\x01\xbd"
_PADDING = b"\x00\x00\x01\xbe"
#: ISO 13522 streams, which no DVD has. libvlc's reader throws them away.
_MEASURE = b"\x00\x00\x01\xf3"
#: The first mark's time, in ninety thousandths of a second. Nought is "none".
_BEGINNING = 90_000

#: A sector that says nothing, and says so.
PADDING_SECTOR = _PADDING + (SECTOR - 6).to_bytes(2, "big") + b"\xff" * (SECTOR - 6)

#: Streams below this lie inside the "private" one, each under its own number.
_FIRST_PLAIN = 0xC0

#: libvlc measures a film by the first forty packets, and these are among them.
MOST_STREAMS = 24


def _pack_header(sector: bytes) -> bytes:
    if len(sector) < 14 or not sector.startswith(_PACK):
        return b""
    return sector[: 14 + (sector[13] & 0x07)]


def _mark(time_ms: int) -> bytes:
    """A packet that says nothing but what time it is."""
    ticks = _BEGINNING + time_ms * 90
    stamp = bytes(
        (
            0x21 | (ticks >> 29 & 0x0E),
            ticks >> 22 & 0xFF,
            0x01 | (ticks >> 14 & 0xFE),
            ticks >> 7 & 0xFF,
            0x01 | (ticks << 1 & 0xFE),
        )
    )
    return _MEASURE + b"\x00\x09\x81\x80\x05" + stamp + b"\xff"


def closing(length_ms: int) -> bytes:
    """The sector to put behind a film that is this long. Empty for a very short one."""
    least = length_ms * 99 // 100 - 1000
    if least <= 0:
        return b""
    mark = _mark(least)
    spare = SECTOR - len(mark) - 6
    return mark + _PADDING + spare.to_bytes(2, "big") + b"\xff" * spare


def introduction(
    first_sector: bytes, streams: Sequence[int], *, measured: bool = False
) -> bytes:
    """The sector to put before ``first_sector``. Empty when there is nothing to say.

    ``measured`` is for a film with a :func:`closing` sector behind it.
    """
    head = _pack_header(first_sector)
    if not head or not (streams or measured):
        return b""
    out = bytearray(head)
    if measured:
        out += _mark(0)
    for stream in streams[:MOST_STREAMS]:
        # Marked as MPEG-2, with no time and nothing in it but its own number.
        if stream < _FIRST_PLAIN:
            out += _PRIVATE + b"\x00\x04\x81\x00\x00" + bytes([stream])
        else:
            out += b"\x00\x00\x01" + bytes([stream]) + b"\x00\x03\x81\x00\x00"
    spare = SECTOR - len(out) - 6
    return bytes(out) + _PADDING + spare.to_bytes(2, "big") + b"\xff" * spare


def streams_in(data: bytes) -> set[int]:
    """The numbers of the streams that really are in these sectors."""
    found: set[int] = set()
    for start in range(0, len(data) - SECTOR + 1, SECTOR):
        sector = data[start : start + SECTOR]
        place = len(_pack_header(sector))
        while place and place + 9 < SECTOR and sector.startswith(b"\x00\x00\x01", place):
            code = sector[place + 3]
            if code == 0xBD:
                inside = place + 9 + sector[place + 8]
                if inside < SECTOR:
                    found.add(sector[inside])
            elif code >= _FIRST_PLAIN:
                found.add(code)
            place += 6 + int.from_bytes(sector[place + 4 : place + 6], "big")
    return found


def believed(streams: Iterable[int], heard: set[int]) -> tuple[int, ...]:
    """Which of the streams a disc's tables name are safe to introduce.

    libvlc starts with the first sound it is told of. One that is not on the
    disc would be a silent film, so unless every sound is really there none is
    named. Subtitles are quiet for minutes, and are taken at the disc's word.
    """
    named = tuple(dict.fromkeys(streams))
    lines = tuple(stream for stream in named if stream < 0x80)
    sounds = tuple(stream for stream in named if stream >= 0x80)
    return ((*sounds, *lines) if set(sounds) <= heard else lines)[:MOST_STREAMS]


__all__ = [
    "MOST_STREAMS",
    "PADDING_SECTOR",
    "believed",
    "closing",
    "introduction",
    "streams_in",
]
