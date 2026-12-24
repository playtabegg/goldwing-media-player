"""The disc drives on Linux, and what is in them.

A drive is ``/dev/sr0``. A disc with files on it is a folder somewhere, once
somebody has mounted it: a desktop does that by itself and puts the disc in
``/media/<person>/`` or ``/run/media/<person>/``, by the disc's own name. So a
drive with a disc in it goes through the states it has on a Mac: empty, being
read, and mounted. The kernel is asked which drives there are, the drive
whether a disc is in, and the kernel's list of mounts where the disc is.
Folders are never searched for something that looks like a disc.

Where nothing mounts discs by itself, Goldwing asks udisks to, which is what a
person's file manager does when they click the disc. An audio CD is never
mounted. It is played from the drive, so its place is the drive.

The questions are passed in, so every state can be tried without a drive.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import linux_ask, linux_audio_cd
from .drives import OpticalDrive

log = logging.getLogger(__name__)

_BLOCK = Path("/sys/block")
_MOUNTS = Path("/proc/self/mountinfo")
#: What the system's device manager knows of a device, by its two numbers.
_KNOWN = Path("/run/udev/data")

#: As on a Mac: a slow drive takes fifteen seconds over a scratched disc.
SPIN_UP_SECONDS = 30.0
#: A desktop that mounts discs has done it by now. Then udisks is asked, and
#: again a few times, because a disc can still be spinning up.
DESKTOP_SECONDS = 4.0
ASK_AGAIN_SECONDS = 6.0

EJECT_TRIES = 6
EJECT_PAUSE = 0.5


@dataclass(frozen=True)
class DriveEntry:
    """One drive, as it answers."""

    #: ``sr0``.
    name: str
    #: Who made it, and what they call it.
    model: str = ""
    #: Another one for each disc that goes in. Empty without a disc.
    disc: str = ""
    #: What the disc has written on it to be known by, once that has been read.
    written: str = ""
    #: There is a disc, and the drive is not done with it yet.
    spinning: bool = False

    @property
    def device(self) -> str:
        return f"/dev/{self.name}"


@dataclass(frozen=True)
class Mount:
    """One mounted disc."""

    #: The kernel's number for it, which is given out again later, and the folder.
    key: str
    #: The drive it is in, ``sr0``, or for an image ``loop3``.
    name: str
    folder: str
    filesystem: str


# -- asking the system ---------------------------------------------------------


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def known_of(name: str) -> dict[str, str]:
    """``ID_FS_LABEL`` and its like, for ``sr0``."""
    number = _read(_BLOCK / name / "dev")
    lines = (line[2:].partition("=") for line in _read(_KNOWN / f"b{number}").splitlines() if line.startswith("E:"))
    return {name: value for name, _equals, value in lines}


def label_of(name: str) -> str:
    """The disc's own name. Its folder can have a number behind it, or be ``cdrom``."""
    said = known_of(name).get("ID_FS_LABEL_ENC", "")
    plain = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda two: bytes([int(two[1], 16)]), said.encode())
    return plain.decode("utf-8", "replace").strip()


def system_drives() -> list[DriveEntry]:
    found = []
    try:
        names = [entry.name for entry in _BLOCK.iterdir() if re.fullmatch(r"sr\d+", entry.name)]
    except OSError:
        return []
    for name in sorted(names, key=lambda name: int(name[2:])):
        folder = _BLOCK / name
        try:
            says = linux_ask.status(f"/dev/{name}")
        except OSError:
            says = linux_ask.NO_INFO
        if says == linux_ask.NO_INFO and known_of(name).get("ID_CDROM_MEDIA") == "1":
            says = linux_ask.DISC_IN  # An odd drive, or one this person may not open.
        there = says in (linux_ask.DISC_IN, linux_ask.NOT_READY)
        known = known_of(name) if there else {}
        words = (_read(folder / "device" / part) for part in ("vendor", "model"))
        found.append(
            DriveEntry(
                name=name,
                model=" ".join(" ".join(words).split()),
                # The kernel counts the discs. Before Linux 5.15 it did not.
                disc=(_read(folder / "diskseq") or "a disc") if there else "",
                written=" ".join(filter(None, map(known.get, ("ID_FS_UUID", "ID_FS_LABEL_ENC")))),
                spinning=says == linux_ask.NOT_READY,
            )
        )
    return found


def _unescaped(folder: str) -> str:
    """The list keeps to one word for a folder, so a space in its name is ``\\040``."""
    raw = re.sub(rb"\\([0-7]{3})", lambda digits: bytes([int(digits[1], 8)]), os.fsencode(folder))
    return os.fsdecode(raw)


#: The numbers Linux gives to disc drives and to files made into devices.
_DRIVES_AND_IMAGES = ("11", "7")


def _name_of(number: str) -> str:
    """``sr0`` for ``11:0``."""
    return Path(os.path.realpath(f"/sys/dev/block/{number}")).name


def understand_mounts(text: str, name_of: Callable[[str], str] = _name_of) -> list[Mount]:
    """The discs in the kernel's list of mounts. It has everything else in it too."""
    found = []
    for line in text.splitlines():
        left, dash, right = line.partition(" - ")
        fields, more = left.split(" "), right.split(" ")
        if not dash or len(fields) < 6 or fields[2].partition(":")[0] not in _DRIVES_AND_IMAGES:
            continue
        # Only a disc's own top folder. A piece of one can be put elsewhere too.
        if fields[3] == "/":
            found.append(Mount(f"{fields[0]} {fields[4]}", name_of(fields[2]), _unescaped(fields[4]), more[0]))
    return found


def system_mounts() -> list[Mount]:
    try:
        return understand_mounts(_MOUNTS.read_text(encoding="utf-8", errors="surrogateescape"))
    except OSError:
        return []


def has_music(device: str) -> bool:
    table = linux_audio_cd.table(device)
    return table is not None and table.is_an_album


def ask_to_mount(device: str) -> None:
    linux_ask.udisks("mount", "-b", device)


def ask_to_unmount(device: str) -> None:
    linux_ask.udisks("unmount", "-b", device)


# -- making sense of the answers -------------------------------------------------


def best_mount(mounts: list[Mount]) -> Mount | None:
    """A disc can be mounted in two places, and one of them may be closed to this person."""
    return next((one for one in mounts if os.access(one.folder, os.R_OK | os.X_OK)), mounts[0] if mounts else None)


def drive_of(path: Path) -> str:
    """``/dev/sr0`` when that is what this path is, by any of its names. Else nothing.

    GNOME and its like show an audio CD as a folder of their own, and that is
    the drive as well.
    """
    text = path.as_posix()
    if made_up := re.search(r"/gvfs/cdda:host=(sr\d+)(?:/|$)", text):
        return f"/dev/{made_up[1]}"
    if not text.startswith("/dev/"):
        return ""
    real = os.path.realpath(text)
    return real if re.fullmatch(r"/dev/sr\d+", real) else ""


def _mounts_of(device: str) -> list[Mount]:
    return [mount for mount in system_mounts() if mount.name == Path(device).name]


def folder_of(device: str) -> Path | None:
    """Where the disc in this drive is, mounted for the person if nobody has."""
    if not _mounts_of(device):
        try:
            ask_to_mount(device)
        except (linux_ask.NoUdisks, linux_ask.NotAllowed, linux_ask.WouldNot):
            pass
    mount = best_mount(_mounts_of(device))
    return Path(mount.folder) if mount is not None else None


def is_refused(device: str) -> bool:
    return not os.access(device, os.R_OK)


def film_is_withheld(root: Path, film: list[Path]) -> bool:
    """Is this a locked DVD whose drive will not hand over the film at all?

    Many drives read nothing of a locked film to a program that has not opened
    the lock, so there is no scrambled sector to know it by. The disc says so.
    """
    if not sys.platform.startswith("linux") or not film:
        return False
    folder = os.path.realpath(root)
    name = next((one.name for one in system_mounts() if one.folder == folder), "")
    if not name.startswith("sr") or not linux_ask.says_css(f"/dev/{name}"):
        return False
    longest = max(film, key=lambda path: path.stat().st_size)
    try:
        with longest.open("rb", buffering=0) as handle:
            handle.seek(longest.stat().st_size // 2 // 2048 * 2048)
            handle.read(2048)
    except OSError:
        return True
    return False


@dataclass
class _Disc:
    """What is remembered of the disc in one drive."""

    name: str
    written: str
    since: float
    #: Folders of the disc that was in the drive before. Pulled out by hand, a
    #: disc leaves its folder behind for a moment, and now and then for good.
    stale: set[str]
    music: bool | None = None
    ask_next: float = 0.0
    #: After this a drive that said "no music" is not asked again.
    ask_music_until: float = 0.0
    refused: bool = False
    no_udisks: bool = False
    #: Its name, kept because a drive that has slept can have forgotten it.
    label: str = ""
    #: Every place it has been mounted at.
    folders: set[str] = field(default_factory=set)

    @property
    def was_ready(self) -> bool:
        return bool(self.folders or self.music)

    def is_still(self, entry: DriveEntry) -> bool:
        """Is this the disc that is in the drive now?

        The kernel's count can go on while a disc stays in. So what is written
        on the disc decides, where there is anything.
        """
        if entry.disc and self.written and entry.written:
            return self.written == entry.written
        if entry.spinning and self.was_ready:
            return True  # Nobody can tell yet, and it was playing a moment ago.
        return self.name == entry.disc


class LinuxScanner:
    """Every disc drive on this computer, each time it is asked.

    Remembers what it said last, as the Mac's does and for the same reason: a
    disc that is in and mounted nowhere is being read, or cannot be read, or
    has been let go of.
    """

    def __init__(
        self,
        drives: Callable[[], list[DriveEntry]] = system_drives,
        mounts: Callable[[], list[Mount]] = system_mounts,
        music: Callable[[str], bool] = has_music,
        mount: Callable[[str], None] = ask_to_mount,
        unmount: Callable[[str], None] = ask_to_unmount,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._drives, self._mounts, self._music = drives, mounts, music
        self._mount, self._unmount = mount, unmount
        self._clock, self._sleep = clock, sleep
        self._discs: dict[str, _Disc] = {}
        #: The folders of the last disc in each drive that is empty now.
        self._behind: dict[str, set[str]] = {}

    def scan(self) -> list[OpticalDrive]:
        entries = self._drives()
        present = {entry.device for entry in entries}
        self._discs = {device: disc for device, disc in self._discs.items() if device in present}
        in_use = self._discs or self._behind or any(entry.disc for entry in entries)
        mounts = self._mounts() if in_use else []
        self._forget_what_has_gone({mount.key for mount in mounts})
        return [self._describe(entry, mounts) for entry in entries]

    def _forget_what_has_gone(self, here: set[str]) -> None:
        for disc in self._discs.values():
            disc.stale &= here
        self._behind = {device: left & here for device, left in self._behind.items() if left & here}

    def _describe(self, entry: DriveEntry, mounts: list[Mount]) -> OpticalDrive:
        from .. import strings

        drive = {"description": entry.model or "Disc drive", "device": entry.device}
        disc = self._discs.get(entry.device)
        if disc is not None and not disc.is_still(entry):
            left = self._discs.pop(entry.device).folders & {mount.key for mount in mounts}
            self._behind[entry.device] = left
            disc = None
        if not entry.disc:
            return OpticalDrive(mount="", **drive)
        if disc is None:
            left = self._behind.pop(entry.device, set())
            disc = _Disc(entry.disc, entry.written, self._clock(), left)
            self._discs[entry.device] = disc
        waited = self._clock() - disc.since
        ready = self._folders(entry, disc, mounts)
        # A drive that has slept says "not ready" while its disc is still there
        # and in use. That is a pause in a film, and not the end of one.
        if not entry.spinning:
            disc.name, disc.written = entry.disc, entry.written or disc.written
        elif not disc.was_ready:
            late = waited > SPIN_UP_SECONDS
            return OpticalDrive(mount="", unreadable=late, settling=not late, **drive)
        if disc.music is None:
            disc.ask_music_until = self._clock() + SPIN_UP_SECONDS
            disc.music = self._music(entry.device)
        elif not (disc.was_ready or ready) and self._clock() < disc.ask_music_until:
            # More than once, while nothing is mounted: a drive that is not
            # done yet gives no answer, or a poor one. But not for ever, or a
            # blank disc would keep the drive awake.
            disc.music = self._music(entry.device)
        if disc.music:
            return OpticalDrive(
                mount=entry.device, has_media=True, label=strings.AUDIO_CD, filesystem="cdda", **drive
            )
        if (
            not ready and not disc.folders and waited >= DESKTOP_SECONDS
            and self._ask(entry.device, disc)
        ):
            ready = self._folders(entry, disc, self._mounts())
        mount = best_mount(ready)
        if mount is None:
            if disc.folders:
                return OpticalDrive(mount="", leaving=True, **drive)
            if disc.refused:
                return OpticalDrive(mount="", unreadable=True, refused=True, **drive)
            if disc.no_udisks:
                return OpticalDrive(mount="", unreadable=True, no_udisks=True, **drive)
            late = waited > SPIN_UP_SECONDS
            return OpticalDrive(mount="", unreadable=late, settling=not late, **drive)
        if mount.key not in disc.folders:
            if entry not in self._drives():
                # Another disc went in meanwhile, and the folder may be that one's.
                return OpticalDrive(mount="", settling=True, **drive)
            disc.folders.add(mount.key)
        disc.label = disc.label or label_of(entry.name)
        return OpticalDrive(
            mount=mount.folder,
            has_media=True,
            label=disc.label or Path(mount.folder).name,
            filesystem=mount.filesystem,
            **drive,
        )

    @staticmethod
    def _folders(entry: DriveEntry, disc: _Disc, mounts: list[Mount]) -> list[Mount]:
        return [mount for mount in mounts if mount.name == entry.name and mount.key not in disc.stale]

    def _ask(self, device: str, disc: _Disc) -> bool:
        now = self._clock()
        if disc.refused or now < disc.ask_next or now - disc.since > SPIN_UP_SECONDS:
            return False
        disc.ask_next = now + ASK_AGAIN_SECONDS
        disc.no_udisks = False
        try:
            if disc.stale:
                self._unmount(device)
                disc.stale.clear()
            self._mount(device)
        except linux_ask.NotAllowed:
            disc.refused = True
        except (linux_ask.NoUdisks, linux_ask.WouldNot) as error:
            disc.no_udisks = isinstance(error, linux_ask.NoUdisks)
            log.info("%s was not mounted: %r", device, error)
        else:
            return True
        return False

    def eject_media(self, mount: str) -> bool:
        """Let the disc go and open the drive. Takes seconds: never on the interface's thread.

        A disc that another program is using stays in, and the answer is no.
        """
        entry = next((one for one in self._drives() if one.device == mount), None)
        if entry is None:
            name = next((one.name for one in self._mounts() if mount and one.folder == mount), "")
            entry = next((one for one in self._drives() if one.name == name), None)
        if entry is None:
            return False
        for attempt in range(EJECT_TRIES):
            if attempt:
                self._sleep(EJECT_PAUSE)
            try:
                if any(one.name == entry.name for one in self._mounts()):
                    self._unmount(entry.device)
                    if any(one.name == entry.name for one in self._mounts()):
                        continue  # Mounted in a second place as well.
                linux_ask.open_the_tray(entry.device, an_album=mount == entry.device)
                return True
            except linux_ask.WouldNot:
                continue  # A disc that has just stopped playing can be busy for a moment.
            except (linux_ask.NoUdisks, linux_ask.NotAllowed):
                return False
            except OSError as error:
                log.info("%s did not open: %s", entry.device, error)
        return False


__all__ = [
    "DriveEntry",
    "LinuxScanner",
    "Mount",
    "best_mount",
    "drive_of",
    "film_is_withheld",
    "folder_of",
    "has_music",
    "is_refused",
    "known_of",
    "label_of",
    "system_drives",
    "system_mounts",
    "understand_mounts",
]
