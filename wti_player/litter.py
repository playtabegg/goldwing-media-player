"""The files a Mac leaves on a disc, and how a Mac spells the rest.

Two small differences between the machines, kept in one place.

**Litter.** A Mac writes files of its own beside everybody else's: a
``.DS_Store`` in each folder somebody has looked at, and on a disk that cannot
hold a Mac's extra information a ``._NAME`` beside every ``NAME``. Those come
along when a folder is copied, and ``._00001.mpls`` ends in ``.mpls`` without
being a playlist.

**Case.** Windows finds ``AUTORUN.INF`` when asked for ``autorun.inf``. A Mac's
own disk does too, but a disc's does not, so a name is looked for by reading
the folder. Linux tells capitals apart everywhere, and it shows the plainest kind
of disc in small letters, or with the ``;1`` those discs number their files with.

On Windows everything here does nothing at all: the same names, in the same
order, by the same calls as before.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from collections.abc import Iterable
from pathlib import Path

_NAMES = frozenset(
    {
        ".DS_Store",
        ".Trashes",
        ".fseventsd",
        ".Spotlight-V100",
        ".TemporaryItems",
        ".DocumentRevisions-V100",
        ".apdisk",
    }
)

#: ``VIDEO_TS.IFO;1``, and the point left behind by a name without an ending.
_NUMBERED = re.compile(r"\.?(?:;\d+)?$")


def _on_linux() -> bool:
    return sys.platform.startswith("linux")


def _fold(name: str) -> str:
    """A name as it is compared: without its capitals, and on Linux without its number."""
    return (_NUMBERED.sub("", name) if _on_linux() else name).casefold()


def is_litter(name: str) -> bool:
    """Is this one of the Mac's own files, and nothing to do with the disc?"""
    return sys.platform == "darwin" and (name.startswith("._") or name in _NAMES)


def without_litter(paths: Iterable[Path]) -> Iterable[Path]:
    if sys.platform != "darwin":
        return paths
    return [path for path in paths if not is_litter(path.name)]


def matching(folder: Path, pattern: str) -> Iterable[Path]:
    """``folder.glob(pattern)`` for a plain file pattern, as Windows answers it."""
    if sys.platform != "darwin" and not _on_linux():
        return folder.glob(pattern)
    wanted = pattern.casefold()
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return [
        path
        for path in entries
        if not is_litter(path.name) and fnmatch.fnmatchcase(_fold(path.name), wanted)
    ]


def child(folder: Path, *names: str) -> Path:
    """``folder/names...``, spelled the way the disc spells it.

    The path as asked for when there is nothing of that name, so the caller's
    own ``is_file`` says no.
    """
    path = folder
    for name in names:
        exact = path / name
        if (sys.platform == "darwin" or _on_linux()) and not exact.exists():
            wanted = _fold(name)
            try:
                exact = next(
                    (entry for entry in path.iterdir() if _fold(entry.name) == wanted), exact
                )
            except OSError:
                pass
        path = exact
    return path


def spelled(folder: Path, *names: str) -> Path:
    """:func:`child` on Linux, and the path as asked for on Windows and a Mac.

    Never raises. In a folder this person may not look into it is the path as
    asked for as well, and the caller's own ``is_file`` says what is wrong.
    """
    try:
        return child(folder, *names) if _on_linux() else folder.joinpath(*names)
    except OSError:
        return folder.joinpath(*names)


__all__ = ["child", "is_litter", "matching", "spelled", "without_litter"]
