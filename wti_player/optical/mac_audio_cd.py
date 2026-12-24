"""An audio CD, the way a Mac shows one.

Windows shows a CD's tracks as ``Track01.cda`` files with nothing in them, and
libvlc reads the disc itself. A Mac does the reading: the disc appears as a
folder of ``1 Audio Track.aiff``, ``2 Audio Track.aiff`` and so on, each one
the whole track, with the disc's table of contents beside them in a hidden
``.TOC.plist``. So here a CD's tracks are files, and playing one is playing a
file.

The table of contents is what makes such a folder a CD and not a folder of
somebody's AIFF files.

Written from Apple's documented layout and tried against folders made to
match. No real disc has been read by this yet (21 Dec 2026).
"""

from __future__ import annotations

import plistlib
import re
import unicodedata
from pathlib import Path
from typing import Any

TOC_NAME = ".TOC.plist"
_SUFFIXES = (".aiff", ".aif", ".cdda")

#: A CD plays 75 blocks a second. Red Book, the same on every disc ever made.
BLOCKS_PER_SECOND = 75
#: And a second of it is this many bytes: 44,100 samples, two channels, 16 bits.
BYTES_PER_SECOND = 44_100 * 2 * 2

#: What a Mac calls a track it knows nothing about, in every language it speaks.
#: From ``cddafs.fs/Contents/Resources/Localizable.loctable``, macOS 26.
_UNNAMED = frozenset(
    (
        "audio track", "audio zapis", "audiospur", "audiotrack", "bản nhạc", "faixa de áudio",
        "hangsáv", "ljudspår", "lydspor", "pista de audio", "pista d’àudio", "piste audio",  # noqa: RUF001
        "pistă audio", "ses i̇zi", "traccia audio", "track audio", "trek audio",
        "zvočni posnetek", "zvuková stopa", "ääniraita", "ścieżka audio", "κομμάτι ήχου",
        "звукова доріжка", "звуковая дорожка", "רצועת שמע", "المسار الصوتي", "ऑडियो ट्रैक",
        "แทร็กเสียง", "オーディオトラック", "音軌", "音频轨道", "오디오 트랙",
    )
)
_NUMBER = re.compile(r"^(\d+)")
#: A Mac writes the number, one space and the name. A name may begin with dots.
_LEADER = re.compile(r"^\d+(?: |$)")


def track_number(path: Path) -> int:
    found = _NUMBER.match(path.name)
    return int(found.group(1)) if found else 10_000


def tracks(entries: list[Path]) -> list[Path]:
    """The disc's tracks in the order they play, or [] when this is not a CD."""
    if not any(path.name == TOC_NAME for path in entries):
        return []
    found = [
        path
        for path in entries
        if path.suffix.lower() in _SUFFIXES and not path.name.startswith("._")
    ]
    # By number, not by name: "10 Audio Track" sorts before "2 Audio Track".
    return sorted(found, key=lambda path: (track_number(path), path.name))


def device_of(root: Path) -> str:
    """The drive a CD's folder is really in, or "" for a folder that is only a folder."""
    from .mac_drives import system_mounts

    try:
        return next(
            (
                mount.device
                for mount in system_mounts()
                if mount.filesystem == "cddafs" and Path(mount.folder) == root
            ),
            "",
        )
    except OSError:
        return ""


def as_shown(name: str) -> str:
    """A name the way Finder shows it.

    A slash cannot be in a file's name, so a Mac keeps it as a colon.
    """
    return name.replace(":", "/")


def is_named(path: Path) -> bool:
    """Did the Mac know what this track is called?"""
    # A folder may give its letters and their accents one by one.
    name = unicodedata.normalize("NFC", _LEADER.sub("", path.stem)).strip().casefold()
    return bool(name) and name not in _UNNAMED


def track_name(path: Path, position: int) -> str:
    """The track's own name where the Mac knew one, "Track 3" where it did not."""
    return as_shown(_LEADER.sub("", path.stem)) if is_named(path) else f"Track {position + 1}"


def lengths_ms(root: Path, files: list[Path]) -> list[int]:
    """How long each track is, from the table of contents.

    A track ends where the next one starts, and the last one where its session
    ends. When the table cannot be read the size of the file says the same
    thing nearly as well, because the file is the track and nothing else.
    """
    from_toc = _toc_lengths(root)
    out: list[int] = []
    for position, path in enumerate(files):
        length = from_toc.get(track_number(path), 0) or from_toc.get(position + 1, 0)
        if not length:
            try:
                length = path.stat().st_size * 1000 // BYTES_PER_SECOND
            except OSError:
                length = 0
        out.append(length)
    return out


def starts_with_data(root: Path) -> bool:
    """Is the disc's first track files, with the music after it?

    That is an old game with its music on the same disc. An album with extras
    for a computer has them the other way about.
    """
    try:
        with (root / TOC_NAME).open("rb") as handle:
            table: Any = plistlib.load(handle)
        _start, data = min(
            (int(track["Start Block"]), bool(track.get("Data")))
            for session in table["Sessions"]
            for track in session["Track Array"]
        )
        return data
    except (OSError, plistlib.InvalidFileException, KeyError, TypeError, ValueError, AttributeError):
        return False


def _toc_lengths(root: Path) -> dict[int, int]:
    """Track number to milliseconds. Empty for a table that makes no sense."""
    try:
        with (root / TOC_NAME).open("rb") as handle:
            table: Any = plistlib.load(handle)
        lengths: dict[int, int] = {}
        for session in table["Sessions"]:
            marks = sorted(
                (int(track["Start Block"]), int(track["Point"]), bool(track.get("Data")))
                for track in session["Track Array"]
            )
            ends = [start for start, _number, _data in marks[1:]] + [int(session["Leadout Block"])]
            for (start, number, data), end in zip(marks, ends, strict=True):
                if not data and end > start:
                    lengths[number] = (end - start) * 1000 // BLOCKS_PER_SECOND
        return lengths
    except (OSError, plistlib.InvalidFileException, KeyError, TypeError, ValueError, AttributeError):
        return {}


__all__ = ["TOC_NAME", "device_of", "is_named", "lengths_ms", "starts_with_data", "track_name", "track_number", "tracks"]
