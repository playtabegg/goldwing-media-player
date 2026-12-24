"""What an audio CD calls itself, asked of the drive on a Mac.

A Mac shows an audio CD as files called ``1 Audio Track.aiff``, and leaves out
the names the disc carries. CD-TEXT is those names: the album, who made it and
what each track is called, kept beside the table of contents by whoever made
the disc. libvlc reads it on the other systems.

The asking follows Apple's ``IOCDMediaBSDClient.h`` and the reading follows the
layout in MMC-3, Annex J. Both have been tried on made-up answers only: no
real disc has been read by this yet (22 Dec 2026). A drive that says no, or
says something odd, leaves the disc with numbered tracks, as before.
"""

from __future__ import annotations

import binascii
import ctypes
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from unicodedata import category

#: ``_IOWR('d', 100, dk_cd_read_toc_t)``: 24 bytes, there and back.
_READ_TOC = 0xC0000000 | (24 << 16) | (ord("d") << 8) | 100
_FORMAT_CD_TEXT = 5

_PACK = 18
_TITLE, _PERFORMER, _SIZES = 0x80, 0x81, 0x8F
#: The first of a disc's up to eight languages.
_FIRST_LANGUAGE = 0
#: Character codes a disc may be written in, by the number it gives.
#: Both the Latin and the Japanese one are as Windows has them, because the
#: programs that wrote these discs did. The last is what a Mac writes.
_CODES = {0x00: "cp1252", 0x01: "cp1252", 0x80: "cp932", 0x42: "utf-8"}
#: A name goes in at most this many letters. The disc's own rule is 160 bytes.
_LONGEST = 160
#: As long as libvlc is given for the same question on the other systems.
_PATIENCE_SECONDS = 8.0


class _ReadToc(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_uint8),
        ("format_as_time", ctypes.c_uint8),
        ("reserved_1", ctypes.c_uint8 * 5),
        ("session", ctypes.c_uint8),
        ("reserved_2", ctypes.c_uint8 * 6),
        ("length", ctypes.c_uint16),
        ("buffer", ctypes.c_void_p),
    ]


@dataclass(frozen=True)
class CdText:
    """The names on a disc. Track 0 is the disc itself."""

    titles: dict[int, str] = field(default_factory=dict)
    performers: dict[int, str] = field(default_factory=dict)

    @property
    def album(self) -> str:
        return self.titles.get(0, "")

    @property
    def artist(self) -> str:
        return self.performers.get(0, "")


def read(device: str) -> CdText:
    """The names on the disc in ``/dev/disk4``. Empty when it has none.

    A drive may think about a worn disc for as long as it likes, and nothing
    can call the question back. The album opens without its names instead.
    """
    if sys.platform != "darwin":
        return CdText()
    said: list[CdText] = []
    asking = threading.Thread(
        target=lambda: said.append(_ask(device)), name="goldwing-cd-text", daemon=True
    )
    asking.start()
    asking.join(_PATIENCE_SECONDS)
    return said[0] if said else CdText()


def _ask(device: str) -> CdText:
    import fcntl

    raw = re.sub(r"^(?:/dev/)?r?disk(\d+).*$", r"/dev/rdisk\1", device)
    answer = ctypes.create_string_buffer(0xFFFE)
    ask = _ReadToc(
        format=_FORMAT_CD_TEXT, length=len(answer), buffer=ctypes.cast(answer, ctypes.c_void_p)
    )
    try:
        handle = os.open(raw, os.O_RDONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(handle, _READ_TOC, ask)
        finally:
            os.close(handle)
    except OSError:
        return CdText()
    return understand(answer.raw[: ask.length])


def understand(answer: bytes) -> CdText:
    """The drive's answer: four bytes about itself, then packs of eighteen."""
    if len(answer) < 4:
        return CdText()
    # The length counts itself out: two bytes for it, and the rest after them.
    body = answer[4 : 2 + int.from_bytes(answer[:2], "big")]
    packs = [body[at : at + _PACK] for at in range(0, len(body) - _PACK + 1, _PACK)]
    packs = [
        pack
        for pack in packs
        if _is_sound(pack) and (pack[3] >> 4) & 0x07 == _FIRST_LANGUAGE
    ]
    sizes = next((pack for pack in packs if pack[0] == _SIZES and pack[1] == 0), None)
    code = _CODES.get(sizes[4]) if sizes else _CODES[0x00]
    if code is None:
        return CdText()  # Letters nobody here can name. Numbers are better.
    return CdText(
        titles=_strings(packs, _TITLE, code), performers=_strings(packs, _PERFORMER, code)
    )


def _is_sound(pack: bytes) -> bool:
    """Does the pack's checksum agree? Drives hand on what they misread."""
    said = int.from_bytes(pack[16:], "big")
    return said in (binascii.crc_hqx(pack[:16], 0) ^ 0xFFFF, 0)


def _legible(name: str) -> str:
    """The name without what nobody can read, and no longer than a name is."""
    return "".join(letter for letter in name if category(letter) != "Cc")[:_LONGEST].strip()


def _strings(packs: list[bytes], kind: int, code: str) -> dict[int, str]:
    """One kind of name, track by track.

    The names run on from pack to pack with a zero after each, and a pack says
    which track its first letter belongs to. A name can start in the middle of
    one pack and end three packs later.
    """
    mine = sorted((pack for pack in packs if pack[0] == kind), key=lambda pack: pack[2])
    found: dict[int, str] = {}
    before = ""
    text = bytearray()
    track = None
    wide = any(pack[3] & 0x80 for pack in mine)
    if wide and code != _CODES[0x80]:
        return {}  # Two bytes to a letter, and no telling which letters.
    step = 2 if wide else 1
    expected = None
    for pack in mine:
        if expected is None or pack[2] != expected:
            # The first, or one was lost: what it interrupted cannot be told.
            text.clear()
            before = ""
            track = pack[1] & 0x7F
            letters = pack[3] & 0x0F
            if letters:
                # It starts in the middle of a name whose beginning is gone.
                track = None
        expected = (pack[2] + 1) & 0xFF
        for at in range(4, 16, step):
            letter = pack[at : at + step]
            if any(letter):
                text += letter
                continue
            if track is not None:
                same = text == b"\t" * step  # "The same as the track before."
                before = before if same else _legible(text.decode(code, "ignore"))
                if before:
                    found[track] = before
                track += 1
            else:
                track = (pack[1] & 0x7F) + 1
            text.clear()
    return {number: name for number, name in found.items() if number <= 99}


__all__ = ["CdText", "read", "understand"]
