"""The Linux version of a game, when a disc carries one.

A game disc is a Windows disc: its menu and its installer are ``.exe`` files.
Some discs carry a Linux build as well, in a folder called ``Linux``. Rialto
puts one archive there with a ``START HERE.txt`` beside it, because a disc
cannot say which file is a program and an archive can. A developer's own disc
may hold an AppImage, or the build itself.

This finds that build and says what it is. It starts nothing, and what it
offers starts nothing either: a file is copied off the disc, a folder is shown.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from itertools import islice
from pathlib import Path

from ..litter import without_litter
from .identify import DiscProfile
from .mac_game import is_windows_program

_FOLDERS = frozenset(
    {"linux", "linux64", "linux32", "linux x64", "linux-x64", "linux_x64", "linux-x86_64", "linux_x86_64", "steamos"}
)
_ARCHIVES = (".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar", ".7z")
_INSTRUCTIONS = ("start here.txt", "readme.txt", "read me.txt")

#: What Linux can start or install, by the end of its name.
_PROGRAMS = (
    ".appimage", ".x86_64", ".x86", ".sh", ".run", ".desktop", ".deb", ".rpm", ".flatpak", ".flatpakref", ".jar",
)
_ELF = b"\x7fELF"

#: What only Windows runs, beside what a Mac's list names. Not ``.js``: on a
#: disc that is mostly part of a web page, and it opens as words.
_WINDOWS_SCRIPTS = frozenset({".cpl", ".hta", ".msp", ".pif", ".ps1", ".reg", ".vbe", ".vbs", ".wsf"})
#: How a Windows program begins, and a Windows shortcut. The desktop goes by
#: this where the name says nothing, and gives both to Wine.
_WINDOWS_BEGINS = (b"MZ", b"\x4c\0\0\0\x01\x14\x02\0")

#: A disc is slow. This is as much of a loose build as is looked at.
_MOST_FILES = 400
_MOST_FOLDERS = 50
_MOST_HEADS = 12


class LinuxGameKind(Enum):
    #: One archive. It is unpacked once it is off the disc.
    PACKED = "packed"
    #: One file that is the whole game. A disc cannot mark it as a program.
    APPIMAGE = "appimage"
    #: The build as it is, or more files than Goldwing can choose between.
    FOLDER = "folder"


@dataclass(frozen=True)
class LinuxGame:
    kind: LinuxGameKind
    #: The archive, the AppImage or the folder.
    path: Path
    #: The folder's own instructions, when it has them.
    instructions: Path | None = None


def _children(folder: Path) -> list[Path]:
    try:
        return sorted(without_litter(folder.iterdir()), key=lambda path: path.name.casefold())
    except OSError:
        return []


class FileKind(Enum):
    """What may be done with a file in a disc's list."""

    #: Runs on Windows only. Wine would start it, so the desktop is not given it.
    WINDOWS = "windows"
    #: Linux would start or install it. The person does that.
    PROGRAM = "program"
    #: Anything else: whatever opens it on this desktop may have it.
    FILE = "file"
    #: No file at all, or one that cannot be read.
    NOTHING = "nothing"


def _begins(path: Path) -> bytes:
    """The first bytes. Raises ``OSError``, also for a pipe, which would never answer."""
    if not path.is_file():
        raise OSError(f"{path} is not a file")
    with path.open("rb") as file:
        return file.read(8)


def _is_elf(path: Path) -> bool:
    try:
        return _begins(path).startswith(_ELF)
    except OSError:
        return False


def by_name(path: Path) -> FileKind | None:
    """What the name alone says, or ``None`` when it takes a look inside."""
    if is_windows_program(path) or path.suffix.lower() in _WINDOWS_SCRIPTS:
        return FileKind.WINDOWS
    return FileKind.PROGRAM if path.name.lower().endswith(_PROGRAMS) else None


def what_it_is(path: Path) -> FileKind:
    """By the name, and then by how the file begins, whatever it is called. Reads the disc."""
    if (named := by_name(path)) is not None:
        return named
    try:
        begins = _begins(path)
    except OSError:
        return FileKind.NOTHING
    if begins.startswith(_WINDOWS_BEGINS):
        return FileKind.WINDOWS
    return FileKind.PROGRAM if begins.startswith(_ELF) else FileKind.FILE


def _files(folder: Path) -> Iterator[Path]:
    """The files in ``folder``, then the ones a folder further down."""
    here = _children(folder)
    for path in here:
        if path.is_file():
            yield path
    folders = (path for path in here if path.is_dir() and not path.is_symlink())
    for path in islice(folders, _MOST_FOLDERS):
        yield from (child for child in _children(path) if child.is_file())


def _holds_a_build(folder: Path) -> bool:
    files = list(islice(_files(folder), _MOST_FILES))
    if any(path.name.lower().endswith(_PROGRAMS) for path in files):
        return True
    return any(_is_elf(path) for path in [path for path in files if not path.suffix][:_MOST_HEADS])


def find(root: Path, *, promised: bool = False) -> LinuxGame | None:
    """The Linux game on this disc, or ``None``.

    ``promised`` is the disc's own record saying that there is one. Then a
    folder with anything in it beside instructions is taken at its word.
    """
    if not root.is_dir():
        return None
    children = _children(root)
    for folder in children:
        if folder.name.casefold() in _FOLDERS and folder.is_dir():
            game = _in_folder(folder, promised)
            if game is not None:
                return game
    loose = [path for path in children if path.name.lower().endswith(".appimage") and path.is_file()]
    return LinuxGame(LinuxGameKind.APPIMAGE, loose[0]) if len(loose) == 1 else None


def on(profile: DiscProfile) -> LinuxGame | None:
    """The Linux game on the disc that was read, with what its record says of it."""
    game = profile.meta.game if profile.meta is not None else None
    return find(profile.root, promised=bool(game is not None and game.linux_build))


def _in_folder(folder: Path, promised: bool) -> LinuxGame | None:
    files = _children(folder)
    named = {path.name.casefold(): path for path in files if path.is_file()}
    instructions = next((named[name] for name in _INSTRUCTIONS if name in named), None)
    images = [path for name, path in named.items() if name.endswith(".appimage")]
    archives = [path for name, path in named.items() if name.endswith(_ARCHIVES)]
    if len(images) == 1:
        return LinuxGame(LinuxGameKind.APPIMAGE, images[0], instructions)
    # Beside a build that is not packed, an archive is the music or the mods.
    if len(archives) == 1 and not images and not _holds_a_build(folder):
        return LinuxGame(LinuxGameKind.PACKED, archives[0], instructions)
    more = any(path.name.casefold() not in _INSTRUCTIONS for path in files)
    if images or archives or (promised and more) or _holds_a_build(folder):
        return LinuxGame(LinuxGameKind.FOLDER, folder, instructions)
    return None


__all__ = ["FileKind", "LinuxGame", "LinuxGameKind", "by_name", "find", "on", "what_it_is"]
