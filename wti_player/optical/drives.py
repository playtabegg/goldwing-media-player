"""Find the optical drives, and notice when a disc goes in or comes out.

Everything that touches Windows is behind :class:`DriveScanner`, so the rest
of the Player — and every test — can run against :class:`FakeScanner` with a
disc that does not exist. The untestable surface is one function,
:func:`_scan_windows`, and it is deliberately dull.

Insertion is noticed by polling. A drive takes a few seconds to spin up and
mount anyway, so a poll every second and a half costs nothing and is far less
to get wrong than a window-message hook — and it works the same whether the
Player has a window yet or not.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Protocol

#: What Windows calls an optical drive in ``GetDriveTypeW``.
_DRIVE_CDROM = 5


@dataclass(frozen=True)
class OpticalDrive:
    """One optical drive, and whatever is in it right now."""

    #: ``E:\\`` on Windows, a mount point elsewhere. An audio CD on Linux is
    #: mounted nowhere, and this is the drive then: ``/dev/sr0``.
    mount: str
    #: A name to put in front of a person: "BD-ROM Drive (E:)".
    description: str = ""
    has_media: bool = False
    #: The disc's volume label, when it has one.
    label: str = ""
    #: ``UDF``, ``CDFS``, ``ISO9660``... empty when nothing is mounted.
    filesystem: str = ""
    #: A disc is in the drive and Windows cannot read it (scratched, blank,
    #: or a format it does not know). Not the same as an empty tray.
    unreadable: bool = False
    #: What the drive is called whatever is in it. Empty on Windows, where the
    #: letter does that job; on a Mac and on Linux the mount belongs to the disc.
    device: str = ""
    #: macOS and Linux: a disc is in and is still being read.
    settling: bool = False
    #: macOS and Linux: a disc that was read has been let go of and is still in
    #: the drive.
    leaving: bool = False
    #: Linux: a disc this person's account may not open. Unreadable as well.
    refused: bool = False
    #: Linux: a disc nobody has mounted, and no udisks to do it. Unreadable as well.
    no_udisks: bool = False

    @property
    def key(self) -> str:
        """What makes two scans of a drive the same drive."""
        return self.device or self.mount

    @property
    def letter(self) -> str:
        """``E`` on Windows, the mount point's name elsewhere."""
        return self.mount[0] if self.mount[1:2] == ":" else Path(self.mount).name

    @property
    def root(self) -> Path:
        return Path(self.mount)

    @property
    def device_path(self) -> str:
        r"""The raw device, ``\\.\E:``, for engines that want it over a path."""
        if self.mount[1:2] == ":":
            return rf"\\.\{self.mount[0]}:"
        return self.mount

    def describe(self) -> str:
        if self.refused:
            return f"{self.description or self.mount} · a disc your account may not open"
        if self.no_udisks:
            return f"{self.description or self.mount} · opening this disc takes the package udisks2"
        if self.unreadable:
            return f"{self.description or self.mount} · a disc that cannot be read"
        if self.settling:
            return f"{self.description or self.mount} · reading the disc"
        if self.leaving:
            return f"{self.description or self.mount} · the disc has been let go"
        if not self.has_media:
            return f"{self.description or self.mount} · empty"
        return f"{self.description or self.mount} · {self.label or 'untitled disc'}"


class DriveScanner(Protocol):
    """Anything that can list the optical drives."""

    def scan(self) -> list[OpticalDrive]:
        """Every optical drive on the machine, in a stable order."""
        ...


class FakeScanner:
    """A scanner tests drive by hand.

    ``insert`` and ``eject`` do to a fake drive what a person does to a real
    one, so a test can exercise the whole insertion path without hardware.
    """

    def __init__(self, drives: Iterable[OpticalDrive] = ()) -> None:
        self._drives = list(drives)

    def scan(self) -> list[OpticalDrive]:
        return list(self._drives)

    def add(self, drive: OpticalDrive) -> None:
        self._drives.append(drive)

    def insert(self, mount: str, *, label: str = "", filesystem: str = "UDF") -> None:
        self._replace(mount, has_media=True, label=label, filesystem=filesystem)

    def eject(self, mount: str) -> None:
        self._replace(mount, has_media=False, label="", filesystem="")

    def eject_media(self, mount: str) -> bool:
        """What the Eject button does: here, the fake tray opens."""
        self.eject(mount)
        return True

    def _replace(self, mount: str, **changes: object) -> None:
        for index, drive in enumerate(self._drives):
            if drive.mount == mount:
                self._drives[index] = replace(drive, **changes)  # type: ignore[arg-type]
                return
        raise KeyError(f"no fake drive at {mount}")


#: ``GetLastError`` after a failed ``GetVolumeInformationW`` on an empty tray.
_ERROR_NOT_READY = 21


def unreadable_error(code: int) -> bool:
    """Does this Windows error mean "a disc is there and cannot be read"?

    An empty tray answers ``ERROR_NOT_READY``. Anything else from a drive
    that exists is a disc Windows could not mount: ``ERROR_UNRECOGNIZED_VOLUME``
    for a blank or foreign disc, ``ERROR_CRC`` and its kin for a scratched one.
    Zero is "no error was recorded", which is not evidence of a disc.
    """
    return code not in (0, _ERROR_NOT_READY)


def _scan_windows() -> list[OpticalDrive]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    # Stop Windows popping "There is no disc in the drive" at the user while
    # we are the ones asking. SEM_FAILCRITICALERRORS.
    previous = kernel32.SetErrorMode(0x0001)
    try:
        drives: list[OpticalDrive] = []
        mask = kernel32.GetLogicalDrives()
        for index in range(26):
            if not mask & (1 << index):
                continue
            mount = f"{chr(ord('A') + index)}:\\"
            if kernel32.GetDriveTypeW(mount) != _DRIVE_CDROM:
                continue
            label_buffer = ctypes.create_unicode_buffer(261)
            fs_buffer = ctypes.create_unicode_buffer(261)
            ctypes.set_last_error(0)  # type: ignore[attr-defined]
            ok = kernel32.GetVolumeInformationW(
                mount,
                label_buffer,
                ctypes.sizeof(label_buffer) // ctypes.sizeof(ctypes.c_wchar),
                None,
                None,
                None,
                fs_buffer,
                ctypes.sizeof(fs_buffer) // ctypes.sizeof(ctypes.c_wchar),
            )
            drives.append(
                OpticalDrive(
                    mount=mount,
                    description=f"Disc drive ({mount[:2]})",
                    has_media=bool(ok),
                    label=label_buffer.value if ok else "",
                    filesystem=fs_buffer.value if ok else "",
                    unreadable=not ok and unreadable_error(ctypes.get_last_error()),  # type: ignore[attr-defined]
                )
            )
        return drives
    finally:
        kernel32.SetErrorMode(previous)


class SystemScanner:
    """The real one."""

    def __init__(self) -> None:
        self._own: DriveScanner | None = None
        if sys.platform == "darwin":
            from .mac_drives import MacScanner

            self._own = MacScanner()
        elif sys.platform.startswith("linux"):
            from .linux_drives import LinuxScanner

            self._own = LinuxScanner()

    def scan(self) -> list[OpticalDrive]:
        if sys.platform == "win32":
            return _scan_windows()
        return self._own.scan() if self._own is not None else []

    def eject_media(self, mount: str) -> bool:
        """Open the tray of the drive at ``mount``."""
        if sys.platform == "win32":
            return _eject_windows(mount)
        return bool(self._own is not None and self._own.eject_media(mount))  # type: ignore[attr-defined]


def _eject_windows(mount: str) -> bool:
    r"""Ask Windows to open the tray of ``E:\``. False on any refusal.

    The order is the documented one: lock the volume, dismount it, allow
    removal, eject. A volume something else still has open cannot be locked;
    then nothing is forced and the caller tells the person to use the button.
    """
    if len(mount) < 2 or mount[1] != ":":
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    generic_read, share_read_write, open_existing = 0x80000000, 0x00000003, 3
    handle = kernel32.CreateFileW(rf"\\.\{mount[0]}:", generic_read, share_read_write, None, open_existing, 0, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return False
    returned = ctypes.c_ulong(0)

    def control(code: int, buffer: object = None, size: int = 0) -> bool:
        return bool(kernel32.DeviceIoControl(ctypes.c_void_p(handle), code, buffer, size, None, 0, ctypes.byref(returned), None))

    try:
        fsctl_lock_volume, fsctl_dismount_volume = 0x00090018, 0x00090020
        ioctl_media_removal, ioctl_eject_media = 0x002D4804, 0x002D4808
        if not control(fsctl_lock_volume):
            return False
        control(fsctl_dismount_volume)
        allow_removal = ctypes.c_ubyte(0)
        control(ioctl_media_removal, ctypes.byref(allow_removal), 1)
        return control(ioctl_eject_media)
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


class DriveEventKind(Enum):
    APPEARED = "appeared"
    INSERTED = "inserted"
    EJECTED = "ejected"
    REMOVED = "removed"


@dataclass(frozen=True)
class DriveEvent:
    kind: DriveEventKind
    drive: OpticalDrive


class DriveWatcher:
    """Turns repeated scans into "a disc went in" / "a disc came out".

    The caller decides how often to :meth:`poll` — the UI hangs it off a
    timer. Nothing here starts a thread, which keeps the whole thing testable
    by calling ``poll`` by hand.
    """

    def __init__(self, scanner: DriveScanner | None = None) -> None:
        self._scanner: DriveScanner = scanner or SystemScanner()
        self._known: dict[str, OpticalDrive] = {}
        self._started = False

    @property
    def drives(self) -> list[OpticalDrive]:
        return list(self._known.values())

    def find(self, mount: str) -> OpticalDrive | None:
        return self._known.get(mount) or next(
            (drive for drive in self._known.values() if mount and drive.mount == mount), None
        )

    def eject(self, mount: str) -> bool:
        """Open the drive's tray. False when the scanner cannot, or the drive refuses."""
        opener = getattr(self._scanner, "eject_media", None)
        if opener is None:
            return False
        try:
            return bool(opener(mount))
        except OSError:
            return False

    @property
    def slow(self) -> bool:
        """Does a scan ask the machine itself? Then it can take seconds (a
        drive spinning up answers when it is ready) and belongs off the
        interface thread. A scanner a test drives by hand answers at once."""
        return isinstance(self._scanner, SystemScanner)

    def scan(self) -> list[OpticalDrive]:
        """The slow half of :meth:`poll`: ask what is in the drives. Touches
        nothing of the watcher's own, so it is safe on a worker thread."""
        return self._scanner.scan()

    def poll(self) -> list[DriveEvent]:
        """Rescan and report what changed since last time.

        The first poll reports every drive as ``APPEARED`` and any disc
        already in one as ``INSERTED``, so start-up and insertion take the
        same path through the app.
        """
        return self.apply(self.scan())

    def apply(self, drives: list[OpticalDrive]) -> list[DriveEvent]:
        """The quick half of :meth:`poll`: what changed, given a scan."""
        events: list[DriveEvent] = []
        current = {drive.key: drive for drive in drives}

        for key, drive in current.items():
            previous = self._known.get(key)
            if previous is None:
                events.append(DriveEvent(DriveEventKind.APPEARED, drive))
                if drive.has_media:
                    events.append(DriveEvent(DriveEventKind.INSERTED, drive))
            elif drive.has_media and not previous.has_media:
                events.append(DriveEvent(DriveEventKind.INSERTED, drive))
            elif previous.has_media and not drive.has_media:
                # Named by where the disc was. On Windows that is the drive's
                # own letter; on a Mac the folder went with the disc.
                gone = drive if drive.mount else replace(drive, mount=previous.mount)
                events.append(DriveEvent(DriveEventKind.EJECTED, gone))
            elif (
                drive.has_media
                and previous.has_media
                and (drive.label, drive.mount) != (previous.label, previous.mount)
            ):
                # Swapped quickly enough that we never saw the empty tray.
                events.append(DriveEvent(DriveEventKind.EJECTED, previous))
                events.append(DriveEvent(DriveEventKind.INSERTED, drive))

        for key, drive in self._known.items():
            if key not in current:
                events.append(DriveEvent(DriveEventKind.REMOVED, drive))

        self._known = current
        self._started = True
        return events
