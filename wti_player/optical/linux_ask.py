"""Questions for a disc drive on Linux, and for the service that mounts its discs.

A drive has a device of its own, ``/dev/sr0``, and the person at the computer
may ask it things without being root. It says whether a disc is in, it hands
over an audio CD's table of contents and the names on it, and it opens. All of
that goes through ``ioctl``, and never waits for a disc: the device is opened
in the way that asks for none, because the other way pulls the tray in.

Mounting is not for a program to do. udisks does it for the person's desktop,
and does the same for Goldwing, through its own small program ``udisksctl``.
Nobody is asked for a password: udisks says yes or it says no.
"""

from __future__ import annotations

import ctypes
import errno
import logging
import os
import subprocess
import sys

log = logging.getLogger(__name__)

# From ``linux/cdrom.h`` and ``scsi/sg.h``.
_CDROM_EJECT = 0x5309
_CDROM_DRIVE_STATUS = 0x5326
_CDROM_LOCKDOOR = 0x5329
_CURRENT_SLOT = 0x7FFFFFFF
_SG_IO = 0x2285

#: What a drive says of itself.
NO_INFO, NO_DISC, TRAY_OPEN, NOT_READY, DISC_IN = range(5)

#: A worn disc can keep a drive thinking. Then it goes without the answer.
_PATIENCE_MS = 8000

#: udisks answers at once, or after the drive has spun up.
UDISKS_SECONDS = 45


class _Command(ctypes.Structure):
    """``struct sg_io_hdr``: one command to the drive, and where its answer goes."""

    _fields_ = [
        ("interface_id", ctypes.c_int),
        ("direction", ctypes.c_int),
        ("command_length", ctypes.c_ubyte),
        ("sense_size", ctypes.c_ubyte),
        ("pieces", ctypes.c_ushort),
        ("answer_size", ctypes.c_uint),
        ("answer", ctypes.c_void_p),
        ("command", ctypes.c_void_p),
        ("sense", ctypes.c_void_p),
        ("timeout", ctypes.c_uint),
        ("flags", ctypes.c_uint),
        ("pack_id", ctypes.c_int),
        ("user", ctypes.c_void_p),
        ("status", ctypes.c_ubyte),
        ("masked_status", ctypes.c_ubyte),
        ("message_status", ctypes.c_ubyte),
        ("sense_written", ctypes.c_ubyte),
        ("host_status", ctypes.c_ushort),
        ("driver_status", ctypes.c_ushort),
        ("not_sent", ctypes.c_int),
        ("duration", ctypes.c_uint),
        ("info", ctypes.c_uint),
    ]


_NO_ANSWER, _FROM_THE_DRIVE = -1, -3


def _open(device: str, how: int = 0) -> int:
    return os.open(device, how | os.O_NONBLOCK | os.O_CLOEXEC)


def status(device: str) -> int:
    """One of the five above. Raises ``OSError`` when the drive may not be asked."""
    import fcntl

    handle = _open(device)
    try:
        return fcntl.ioctl(handle, _CDROM_DRIVE_STATUS, _CURRENT_SLOT)
    finally:
        os.close(handle)


def open_the_tray(device: str, an_album: bool = False) -> None:
    """Raises ``OSError``, busy among others, when the disc does not come out.

    The system locks the drive's door behind every disc. The kernel unlocks it
    for a program that is alone with the drive, and says "busy" to one that is
    not. Only that question tells: the one that opens the drive does not look
    who else is there. So another program's disc stays in. But GNOME keeps a
    hand on every audio CD. For an album the drive's own commands are what is
    left: let the disc out, and open.
    """
    import fcntl

    handle = _open(device)
    try:
        try:
            fcntl.ioctl(handle, _CDROM_LOCKDOOR, 0)
        except OSError as error:
            if error.errno == errno.EBUSY:
                raise
            log.info("%s has no door to unlock: %s", device, error)
        # Not every no is an error here. It can be a number.
        if fcntl.ioctl(handle, _CDROM_EJECT, 0) == 0:
            return
        raise OSError(errno.EIO, "the drive said no", device)
    except OSError as error:
        if not an_album or error.errno not in (errno.EBUSY, errno.EIO):
            raise
    finally:
        os.close(handle)
    for command in ((0x1E, 0, 0, 0, 0, 0), (0x1B, 0, 0, 0, 2, 0)):
        _command(device, bytes(command), 0)


def _command(device: str, command: bytes, size: int) -> bytes:
    """The drive's answer to one command of its own language. Raises ``OSError``."""
    import fcntl

    words = (ctypes.c_ubyte * len(command))(*command)
    answer, sense = ctypes.create_string_buffer(size), ctypes.create_string_buffer(32)
    asked = _Command(
        interface_id=ord("S"),
        direction=_FROM_THE_DRIVE if size else _NO_ANSWER,
        command_length=len(command),
        sense_size=len(sense),
        answer_size=size,
        answer=ctypes.cast(answer, ctypes.c_void_p),
        command=ctypes.cast(words, ctypes.c_void_p),
        sense=ctypes.cast(sense, ctypes.c_void_p),
        timeout=_PATIENCE_MS,
    )
    # A command that moves something is for those who may write to the drive.
    handle = _open(device, os.O_RDONLY if size else os.O_RDWR)
    try:
        fcntl.ioctl(handle, _SG_IO, asked)
    finally:
        os.close(handle)
    if asked.status or asked.host_status or asked.driver_status & 0x07:
        raise OSError(errno.EIO, "the drive said no", device)
    return answer.raw[: size - max(0, asked.not_sent)]


def _whole(device: str, command: bytearray, size_at: int) -> bytes:
    """An answer that begins with its own length: four bytes of it, then all of it."""
    command[size_at : size_at + 2] = (4).to_bytes(2, "big")
    size = 2 + int.from_bytes(_command(device, bytes(command), 4)[:2], "big")
    command[size_at : size_at + 2] = size.to_bytes(2, "big")
    return _command(device, bytes(command), size) if size > 4 else b""


#: What to read of a table of contents: the tracks, the sessions, the names.
TRACKS, SESSIONS, CD_TEXT = 0, 1, 5


def table_of_contents(device: str, part: int) -> bytes:
    """``READ TOC/PMA/ATIP``, from MMC-3. Empty when the disc has no such part."""
    return _whole(device, bytearray((0x43, 0, part, 0, 0, 0, 0, 0, 0, 0)), size_at=7)


def says_css(device: str) -> bool:
    """Does the DVD in the drive say that its films are locked?

    That is one byte in the clear, which every DVD has. Nothing is opened by it.
    """
    try:
        answer = _whole(device, bytearray((0xAD, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0)), size_at=8)
    except OSError:
        return False
    return len(answer) > 4 and answer[4] == 1


# -- udisks --------------------------------------------------------------------


class NoUdisks(Exception):
    """There is no udisks on this computer."""


class NotAllowed(Exception):
    """udisks will not do this for this person."""


class WouldNot(Exception):
    """udisks tried, and it did not work."""


def plain_environment() -> dict[str, str]:
    """The environment for a program of the system's own.

    A packed Goldwing looks for libraries in itself first, and a program it
    starts would do the same and find the wrong ones.
    """
    here = dict(os.environ, LC_ALL="C")
    if getattr(sys, "frozen", False):
        before = here.pop("LD_LIBRARY_PATH_ORIG", "")
        here.pop("LD_LIBRARY_PATH", None)
        if before:
            here["LD_LIBRARY_PATH"] = before
    return here


def what_went_wrong(code: int, said: str) -> Exception:
    """One of the three above, for a ``udisksctl`` that ended with ``code``."""
    log.info("udisksctl ended with %s: %s", code, said.strip())
    if "NotAuthorized" in said:
        return NotAllowed(said)
    # Where the service is missing the program can fall over instead of saying
    # so. A shell gives that as a number above 128, and Python as one below 0.
    # 127 is a shell's word for a program that is not there.
    if code < 0 or code >= 127 or "Error connecting to the udisks daemon" in said:
        return NoUdisks(said)
    return WouldNot(said)


def udisks(*words: str) -> str:
    """What udisks says to this, or one of the three above."""
    try:
        answer = subprocess.run(
            ["udisksctl", *words, "--no-user-interaction"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=UDISKS_SECONDS, check=False,
            env=plain_environment(), cwd="/",
        )
    except FileNotFoundError as error:
        raise NoUdisks from error
    except (OSError, subprocess.SubprocessError) as error:
        raise WouldNot(str(error)) from error
    if answer.returncode == 0:
        return answer.stdout.decode("utf-8", "replace")
    raise what_went_wrong(answer.returncode, answer.stderr.decode("utf-8", "replace"))


__all__ = [
    "CD_TEXT",
    "DISC_IN",
    "NOT_READY",
    "NO_DISC",
    "NO_INFO",
    "SESSIONS",
    "TRACKS",
    "TRAY_OPEN",
    "NoUdisks",
    "NotAllowed",
    "WouldNot",
    "open_the_tray",
    "plain_environment",
    "says_css",
    "status",
    "table_of_contents",
    "udisks",
    "what_went_wrong",
]
