"""Starting a program that is not Goldwing's own, on Linux.

A packed Goldwing brings its own libraries and tells the system to look there
first. A program started from here is told the same, and a browser or a file
manager that loads Goldwing's libraries in place of its own may not start. So
each is given the settings Goldwing itself was started with, without what the
package put there.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

#: Set for Goldwing by the package it came in, or by the desktop for this one
#: start. Neither is any business of the next program.
_OURS = frozenset(
    {"APPDIR", "APPIMAGE", "APPIMAGE_UUID", "ARGV0", "OWD", "_MEIPASS2", "DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN"}
)
_LIBRARIES = "LD_LIBRARY_PATH"
_KEPT_BESIDE = _LIBRARIES + "_ORIG"

#: How long to wait to hear that nothing here opens it. A program still going
#: after that has opened.
OPEN_WAIT = 6.0


def started_with() -> dict[str, str]:
    """The settings this process began with, before Goldwing changed any for itself."""
    try:
        raw = Path("/proc/self/environ").read_bytes()
    except OSError:
        return dict(os.environ)
    pairs = (os.fsdecode(line).partition("=") for line in raw.split(b"\0") if b"=" in line)
    return {name: value for name, _, value in pairs}


def _inside(path: str, folders: tuple[str, ...]) -> bool:
    return any(path == folder or path.startswith(folder.rstrip("/") + "/") for folder in folders)


def clean_environment(
    settings: Mapping[str, str] | None = None, inside: str | None = None
) -> dict[str, str]:
    """What another program is started with: the person's own settings, and none of ours.

    PyInstaller keeps the library path that was there as ``LD_LIBRARY_PATH_ORIG``.
    An AppImage puts folders of its own into lists such as ``PATH``, and those
    are taken out wherever they stand. ``inside`` is where a packed Goldwing
    has its files. A checkout has no such place, and changes nothing.
    """
    given = dict(started_with() if settings is None else settings)
    if inside is None:
        inside = getattr(sys, "_MEIPASS", "")
    folders = tuple(folder for folder in (inside, given.get("APPDIR", "")) if folder)
    clean: dict[str, str] = {}
    for name, value in given.items():
        if name in _OURS or name.startswith("_PYI_"):
            continue
        if name == _KEPT_BESIDE and inside:
            continue
        if name == _LIBRARIES and inside:
            if _KEPT_BESIDE not in given:
                # Packed, and nothing kept beside it: there was none.
                continue
            value = given[_KEPT_BESIDE]
        if any(folder in value for folder in folders):
            value = ":".join(part for part in value.split(":") if not _inside(part, folders))
            if not value:
                continue
        clean[name] = value
    return clean


def address_of(path: Path) -> str:
    """A file or a folder as an address. Qt's own way loses a name that is not UTF-8."""
    return path.absolute().as_uri()


def open_outside(address: str, *, wait: float = OPEN_WAIT) -> bool:
    """Hand a web page, a folder or a file, as an address, to whatever opens it on this desktop.

    False when nothing does. This waits for the answer, so it is not for the
    window's own thread.
    """
    try:
        asked = subprocess.Popen(
            ["xdg-open", address],
            env=clean_environment(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return False
    try:
        return asked.wait(wait) == 0
    except subprocess.TimeoutExpired:
        return True


__all__ = ["address_of", "clean_environment", "open_outside", "started_with"]
