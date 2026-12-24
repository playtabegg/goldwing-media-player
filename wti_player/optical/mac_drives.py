"""The disc drives on a Mac, and what is in them.

A Mac has no drive letters. A drive is an entry in the system's own list of
hardware, a disc in it is a second entry under the first, and a disc that can
be read is a folder in ``/Volumes`` a few seconds later. So a drive with a disc
in it goes through three states: empty, being read, and mounted. This asks the
hardware list which drives there are and which disc each one holds, asks the
list of mounted disks where that disc is, and waits for the folder to stop
changing before calling the disc ready.

Both questions are answered from memory by the system. Nothing here spins a
drive up, opens a device or runs another program, so asking every second and a
half costs nothing.

The questions are passed in, so every state can be tried without a drive. No
real drive has been asked yet (21 Dec 2026): the entries were written from
Apple's documented classes.
"""

from __future__ import annotations

import ctypes
import os
import platform
import plistlib
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .drives import OpticalDrive
from .mac_audio_cd import TOC_NAME, starts_with_data

#: Every optical drive is one of these: a DVD drive is a kind of CD drive to
#: the system, and a Blu-ray drive is a kind of DVD drive.
_DRIVE_CLASS = b"IOCDBlockStorageDevice"

#: How long a disc may be in the drive with nothing mounted before it is
#: called unreadable. A slow drive takes fifteen seconds over a scratched disc.
SPIN_UP_SECONDS = 30.0

#: The folder has to look the same this many times running, this far apart.
#: An audio CD's tracks arrive one by one, and a disc read half way through is
#: a different disc.
LOOKS = 4
LOOK_PAUSE = 0.25
#: And how long to give it in one scan. The next scan takes it up again.
SETTLE_SECONDS = 5.0

#: A disc that has just stopped playing can be busy for a moment.
EJECT_TRIES = 6
EJECT_PAUSE = 0.5


@dataclass(frozen=True)
class DriveEntry:
    """One drive, as the hardware list has it."""

    key: str
    name: str = ""
    #: ``disk4`` when there is a disc in it.
    disc: str = ""


@dataclass(frozen=True)
class Mount:
    """One mounted disk."""

    device: str
    folder: str
    filesystem: str


# -- asking the system ---------------------------------------------------------


class _Hardware:
    """The little of IOKit this needs, by way of ctypes."""

    def __init__(self) -> None:
        self.kit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        self.core = ctypes.CDLL(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        pointer, number = ctypes.c_void_p, ctypes.c_uint32
        for library, name, result, arguments in (
            (self.kit, "IOServiceMatching", pointer, [ctypes.c_char_p]),
            (self.kit, "IOServiceGetMatchingServices", ctypes.c_int, [number, pointer, ctypes.POINTER(number)]),
            (self.kit, "IOIteratorNext", number, [number]),
            (self.kit, "IOObjectRelease", ctypes.c_int, [number]),
            (self.kit, "IORegistryEntryGetRegistryEntryID", ctypes.c_int, [number, ctypes.POINTER(ctypes.c_uint64)]),
            (self.kit, "IORegistryEntrySearchCFProperty", pointer, [number, ctypes.c_char_p, pointer, pointer, number]),
            (self.core, "CFStringCreateWithCString", pointer, [pointer, ctypes.c_char_p, number]),
            (self.core, "CFPropertyListCreateData", pointer, [pointer, pointer, ctypes.c_long, ctypes.c_ulong, pointer]),
            (self.core, "CFDataGetLength", ctypes.c_long, [pointer]),
            (self.core, "CFDataGetBytePtr", pointer, [pointer]),
            (self.core, "CFRelease", None, [pointer]),
        ):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments

    def property(self, entry: int, name: str) -> Any:
        """``name`` on this entry or the first thing under it that has one."""
        key = self.core.CFStringCreateWithCString(None, name.encode(), 0x08000100)
        # IOService is the plane; 1 is "and everything below".
        found = self.kit.IORegistryEntrySearchCFProperty(entry, b"IOService", key, None, 1)
        self.core.CFRelease(key)
        if not found:
            return None
        data = self.core.CFPropertyListCreateData(None, found, 200, 0, None)
        self.core.CFRelease(found)
        if not data:
            return None
        try:
            raw = ctypes.string_at(self.core.CFDataGetBytePtr(data), self.core.CFDataGetLength(data))
            return plistlib.loads(raw)
        except (plistlib.InvalidFileException, ValueError):
            return None
        finally:
            self.core.CFRelease(data)

    def drives(self, kind: bytes = _DRIVE_CLASS) -> list[DriveEntry]:
        entries = ctypes.c_uint32(0)
        # The matching dictionary is used up by the call.
        if self.kit.IOServiceGetMatchingServices(0, self.kit.IOServiceMatching(kind), ctypes.byref(entries)):
            return []
        found: list[DriveEntry] = []
        try:
            while entry := self.kit.IOIteratorNext(entries.value):
                try:
                    number = ctypes.c_uint64(0)
                    self.kit.IORegistryEntryGetRegistryEntryID(entry, ctypes.byref(number))
                    found.append(
                        DriveEntry(
                            key=f"drive-{number.value:x}",
                            name=_drive_name(self.property(entry, "Device Characteristics")),
                            disc=str(self.property(entry, "BSD Name") or ""),
                        )
                    )
                finally:
                    self.kit.IOObjectRelease(entry)
        finally:
            self.kit.IOObjectRelease(entries.value)
        return sorted(found, key=lambda drive: drive.key)


def _drive_name(characteristics: Any) -> str:
    """``HL-DT-ST BDDVDRW UH12NS30``, tidied: makers pad these with spaces."""
    if not isinstance(characteristics, dict):
        return ""
    parts = (str(characteristics.get(key) or "") for key in ("Vendor Name", "Product Name"))
    return " ".join(" ".join(parts).split())


class _StatFs(ctypes.Structure):
    """``struct statfs``, the same on both kinds of Mac."""

    _fields_ = [
        ("f_bsize", ctypes.c_uint32),
        ("f_iosize", ctypes.c_int32),
        ("f_counts", ctypes.c_uint64 * 5),
        ("f_fsid", ctypes.c_int32 * 2),
        ("f_owner", ctypes.c_uint32),
        ("f_type", ctypes.c_uint32),
        ("f_flags", ctypes.c_uint32),
        ("f_fssubtype", ctypes.c_uint32),
        ("f_fstypename", ctypes.c_char * 16),
        ("f_mntonname", ctypes.c_char * 1024),
        ("f_mntfromname", ctypes.c_char * 1024),
        ("f_flags_ext", ctypes.c_uint32),
        ("f_reserved", ctypes.c_uint32 * 7),
    ]


#: "Answer from memory": a network disk that has gone away must not hold this up.
_MNT_NOWAIT = 2


def system_mounts() -> list[Mount]:
    libc = ctypes.CDLL(None)
    # An Intel Mac still carries the older, smaller answer under the plain name.
    name = "getfsstat$INODE64" if platform.machine() == "x86_64" else "getfsstat"
    ask = getattr(libc, name)
    ask.restype, ask.argtypes = ctypes.c_int, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    count = ask(None, 0, _MNT_NOWAIT)
    if count <= 0:
        return []
    table = (_StatFs * (count + 8))()
    count = ask(ctypes.byref(table), ctypes.sizeof(table), _MNT_NOWAIT)
    return [
        Mount(
            device=os.fsdecode(entry.f_mntfromname),
            folder=os.fsdecode(entry.f_mntonname),
            filesystem=os.fsdecode(entry.f_fstypename),
        )
        for entry in table[: max(0, count)]
    ]


_hardware: _Hardware | None = None


def system_drives() -> list[DriveEntry]:
    global _hardware
    if _hardware is None:
        _hardware = _Hardware()
    return _hardware.drives()


# -- making sense of the answers -------------------------------------------------


def mounts_of(disc: str, mounts: list[Mount]) -> list[Mount]:
    """Where ``disk4`` is: itself, or a part of it (``disk4s1``), never ``disk41``."""
    whole = re.compile(rf"^(?:/dev/)?{re.escape(disc)}(?:s\d+)*$")
    return [mount for mount in mounts if whole.match(mount.device)]


def best_mount(mounts: list[Mount]) -> Mount | None:
    """A disc can hold a part for each kind of computer. The one with a film on it."""
    for name in ("BDMV", "VIDEO_TS"):
        for mount in mounts:
            if os.path.isdir(os.path.join(mount.folder, name)):
                return mount
    for mount in mounts:
        # An album with a part for computers on it is an album first. A game
        # with its music behind it is a game first.
        if mount.filesystem == "cddafs" or os.path.isfile(os.path.join(mount.folder, TOC_NAME)):
            files = [other for other in mounts if other is not mount]
            if files and starts_with_data(Path(mount.folder)):
                return files[0]
            return mount
    return mounts[0] if mounts else None


def look_at(folder: str) -> object:
    """What the disc's own folder holds, to tell whether it has stopped changing."""
    try:
        return tuple(sorted(os.listdir(folder)))
    except OSError as error:
        # Refused is an answer as well, and a steady one: the reader says so.
        return error.errno


class MacScanner:
    """Every disc drive on this Mac, each time it is asked.

    Remembers what it said last, because "a disc is in and nothing is mounted"
    is a disc being read for the first half minute and a disc that cannot be
    read after that. Unless it was mounted before: then it is on its way out.
    """

    def __init__(
        self,
        drives: Callable[[], list[DriveEntry]] = system_drives,
        mounts: Callable[[], list[Mount]] = system_mounts,
        look: Callable[[str], object] = look_at,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._drives, self._mounts, self._look = drives, mounts, look
        self._clock, self._sleep = clock, sleep
        #: Drive key to the disc in it and when that disc was first seen.
        self._since: dict[str, tuple[str, float]] = {}
        #: Drive key to the disc and folder already called ready.
        self._ready: dict[str, tuple[str, str]] = {}
        #: Drive key to the last disc that has been mounted from it.
        self._mounted: dict[str, str] = {}

    def scan(self) -> list[OpticalDrive]:
        entries = self._drives()
        present = {entry.key for entry in entries}
        for memory in (self._since, self._ready, self._mounted):
            for key in [key for key in memory if key not in present]:
                del memory[key]  # type: ignore[attr-defined]
        mounts = self._mounts() if any(entry.disc for entry in entries) else []
        return [self._describe(entry, mounts) for entry in entries]

    def _describe(self, entry: DriveEntry, mounts: list[Mount]) -> OpticalDrive:
        empty = OpticalDrive(mount="", description=entry.name or "Disc drive", device=entry.key)
        if not entry.disc:
            self._since.pop(entry.key, None)
            self._ready.pop(entry.key, None)
            self._mounted.pop(entry.key, None)
            return empty
        disc, since = self._since.get(entry.key, ("", 0.0))
        if disc != entry.disc:
            since = self._clock()
            self._since[entry.key] = (entry.disc, since)
        mount = best_mount(mounts_of(entry.disc, mounts))
        if mount is None:
            self._ready.pop(entry.key, None)
            if self._mounted.get(entry.key) == entry.disc:
                return OpticalDrive(
                    mount="", description=empty.description, device=entry.key, leaving=True
                )
            waited = self._clock() - since
            return OpticalDrive(
                mount="",
                description=empty.description,
                device=entry.key,
                unreadable=waited > SPIN_UP_SECONDS,
                settling=waited <= SPIN_UP_SECONDS,
            )
        self._mounted[entry.key] = entry.disc
        if self._ready.get(entry.key) != (entry.disc, mount.folder):
            if not self._settled(mount.folder):
                return OpticalDrive(
                    mount="", description=empty.description, device=entry.key, settling=True
                )
            self._ready[entry.key] = (entry.disc, mount.folder)
        return OpticalDrive(
            mount=mount.folder,
            description=empty.description,
            has_media=True,
            label=Path(mount.folder).name,
            filesystem=mount.filesystem,
            device=entry.key,
        )

    def _settled(self, folder: str) -> bool:
        """Has the disc's folder stopped changing? Takes a second when it has."""
        deadline = self._clock() + SETTLE_SECONDS
        last, same = self._look(folder), 1
        while same < LOOKS:
            if self._clock() >= deadline:
                return False
            self._sleep(LOOK_PAUSE)
            now = self._look(folder)
            last, same = now, same + 1 if now == last else 1
        return True

    def eject_media(self, mount: str) -> bool:
        """Let the disc go and open the drive. Takes seconds: never on the interface's thread."""
        if not mount:
            return False
        for attempt in range(EJECT_TRIES):
            if attempt:
                self._sleep(EJECT_PAUSE)
            try:
                answer = subprocess.run(
                    ["/usr/sbin/diskutil", "eject", mount],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                return False
            if answer.returncode == 0:
                return True
        return False


__all__ = ["DriveEntry", "MacScanner", "Mount", "best_mount", "mounts_of", "system_drives", "system_mounts"]
