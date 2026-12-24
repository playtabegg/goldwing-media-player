"""The Mac version of a game, when a disc carries one.

A game disc is a Windows disc: its menu and its installer are ``.exe`` files
and a Mac cannot run them. Some discs carry a Mac build as well, in a folder
called ``Mac``. Rialto puts one archive there with a ``START HERE.txt`` beside
it; a developer's own disc may hold the app itself, or a ``.dmg``.

This finds that build and says what it is. It starts nothing: opening is one
press of one button, and the button says what it does.
"""

from __future__ import annotations

import ctypes
import os
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from ..litter import without_litter

_FOLDERS = frozenset({"mac", "macos", "mac os", "mac os x", "osx", "os x", "macintosh"})
_ARCHIVES = (".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar", ".7z")
_INSTRUCTIONS = ("start here.txt", "readme.txt", "read me.txt")

#: How much of an archive to copy between looks at whether to go on.
_PIECE = 4 * 1024 * 1024

#: How far into the Mac folder to look for the app itself.
_DEPTH = 2


class MacGameKind(Enum):
    #: The game itself. Opening it starts it.
    APP = "app"
    #: A disk image or an installer package, which the Mac opens in its own way.
    IMAGE = "image"
    #: An archive. It has to be copied off the disc before it can be unpacked.
    ARCHIVE = "archive"


@dataclass(frozen=True)
class MacGame:
    kind: MacGameKind
    #: The app, the image or the archive.
    path: Path
    #: The folder's own instructions, when it has them.
    instructions: Path | None = None

    @property
    def folder(self) -> Path:
        return self.path.parent


def is_app(path: Path) -> bool:
    """A Mac program: a folder that ends in ``.app`` and is built like one."""
    return (
        path.suffix.lower() == ".app"
        and (path / "Contents" / "MacOS").is_dir()
        and (path / "Contents" / "Info.plist").is_file()
    )


def _children(folder: Path) -> list[Path]:
    try:
        return sorted(without_litter(folder.iterdir()), key=lambda path: path.name.casefold())
    except OSError:
        return []


def _apps(folder: Path, depth: int) -> list[Path]:
    found: list[Path] = []
    for path in _children(folder):
        if is_app(path):
            found.append(path)
        elif depth > 1 and path.is_dir() and not path.is_symlink():
            found += _apps(path, depth - 1)
    return found


def find(root: Path) -> MacGame | None:
    """The Mac game on this disc, or ``None``. Reads folder names, nothing more."""
    if not root.is_dir():
        return None
    children = _children(root)
    for folder in children:
        if folder.name.casefold() in _FOLDERS and folder.is_dir():
            game = _in_folder(folder)
            if game is not None:
                return game
    # A disc that is a Mac disc as well has the app where anyone can see it.
    loose = [path for path in children if is_app(path)]
    return MacGame(MacGameKind.APP, loose[0]) if loose else None


def _in_folder(folder: Path) -> MacGame | None:
    files = _children(folder)
    named = {path.name.casefold(): path for path in files if path.is_file()}
    instructions = next((named[name] for name in _INSTRUCTIONS if name in named), None)
    apps = _apps(folder, _DEPTH)
    if apps:
        return MacGame(MacGameKind.APP, apps[0], instructions)
    for path in files:
        if path.suffix.lower() in (".dmg", ".pkg") and not path.is_dir():
            return MacGame(MacGameKind.IMAGE, path, instructions)
    for path in files:
        if path.name.lower().endswith(_ARCHIVES) and path.is_file():
            return MacGame(MacGameKind.ARCHIVE, path, instructions)
    return None


#: What a Mac cannot run, by the end of its name.
WINDOWS_PROGRAMS = frozenset({".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".lnk"})


def is_windows_program(path: Path) -> bool:
    return path.suffix.lower() in WINDOWS_PROGRAMS


#: ``COPYFILE_XATTR``, from the system's ``copyfile.h``.
_COPYFILE_XATTR = 1 << 2


def _keep_the_marks(source: Path, copy: Path) -> None:
    """What the Mac knows about ``source`` beside its bytes, given to ``copy`` too.

    A file from the internet is marked, and the mark is why the Mac checks a
    program before it runs for the first time. A copy of the bytes alone has
    no mark, and neither has the game unpacked from it. The system's own call
    does this and not a copy of the one mark, because on a disc image the mark
    is on the whole disc and no file there shows it. Raises ``OSError``.
    """
    system = ctypes.CDLL(None, use_errno=True)
    system.copyfile.restype = ctypes.c_int
    system.copyfile.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32,
    ]
    if system.copyfile(os.fsencode(source), os.fsencode(copy), None, _COPYFILE_XATTR) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(copy))


class CopyStopped(OSError):
    """Goldwing was closed while a game was being copied."""


def copy_off_the_disc(
    archive: Path, folder: Path, stop: Callable[[], bool] = lambda: False
) -> Path:
    """The archive, copied into ``folder``. Never over a file already there.

    An archive is unpacked beside itself, and there is no beside on a disc.
    Copied under a name of its own until it is whole, so a disc pulled out
    half way leaves nothing that looks finished. A copy that cannot be marked
    the way the archive is marked is not kept. Raises ``OSError``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    suffix = next((end for end in _ARCHIVES if archive.name.lower().endswith(end)), archive.suffix)
    stem = archive.name[: len(archive.name) - len(suffix)]
    # A name nobody else has, so two copies at once never write into one file.
    part = folder / f"{archive.name}.{uuid.uuid4().hex[:8]}.part"
    try:
        with archive.open("rb") as source, part.open("xb") as out:
            while piece := source.read(_PIECE):
                if stop():
                    raise CopyStopped(str(archive))
                out.write(piece)
        if sys.platform == "darwin":
            _keep_the_marks(archive, part)
        target = folder / archive.name
        number = 2
        while target.exists():
            target = folder / f"{stem} {number}{archive.name[len(stem):]}"
            number += 1
        part.rename(target)
    except OSError:
        part.unlink(missing_ok=True)
        raise
    return target


__all__ = [
    "CopyStopped",
    "MacGame",
    "MacGameKind",
    "copy_off_the_disc",
    "find",
    "is_app",
    "is_windows_program",
]
