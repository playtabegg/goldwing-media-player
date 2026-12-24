"""Disc images on Windows: opened by Windows, as a disc in a drive is.

A Blu-ray's image is played by the engine from the file, as it always was. But
nobody had looked into it for a lock, and libbluray goes looking on the
computer for a library that opens one. And a DVD's image did not play at all:
that takes the DVD plugins, which are not in Goldwing because they open locks.

Windows puts an image on the computer as a disc, for anybody and at once. So
that is what happens, with no drive letter, so nothing pops up and no other
program sees a new drive. A DVD is then the disc it is, with its menu and its
chapters, and a locked film is told before anything tries to play it.

What is opened belongs to a handle. Windows closes the image with the handle,
and the handle with the program, however that ends. So nothing is left behind.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .identify import DiscKind, DiscProfile, identify
from .image import ImageKind, is_image, names_a_lock, peek_image

log = logging.getLogger(__name__)

#: How long Windows may take to have the disc's folders ready. It takes a tenth
#: of a second, and longer for a file that has to come over a network.
READY_SECONDS = 15.0
_LOOK_EVERY = 0.05

#: ``OpenVirtualDisk`` and ``AttachVirtualDisk``, for an ISO.
_ISO_DEVICE = 1
_MICROSOFT = bytes.fromhex("EC984AECA0F9E947901F71415A66345B")
_MAY_READ = 0x000D0000
_READ_ONLY_AND_NO_LETTER = 0x1 | 0x2


class _StorageType(ctypes.Structure):
    _fields_ = [("device", ctypes.c_uint32), ("vendor", ctypes.c_ubyte * 16)]


class _Windows:
    """The four questions, asked of Windows itself."""

    def __init__(self) -> None:
        self._disk = ctypes.WinDLL("virtdisk")
        self._kernel = ctypes.WinDLL("kernel32")
        handle, text, number = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32
        self._disk.OpenVirtualDisk.argtypes = [
            ctypes.POINTER(_StorageType), text, number, number, ctypes.c_void_p, ctypes.POINTER(handle),
        ]
        self._disk.AttachVirtualDisk.argtypes = [
            handle, ctypes.c_void_p, number, number, ctypes.c_void_p, ctypes.c_void_p,
        ]
        self._disk.GetVirtualDiskPhysicalPath.argtypes = [
            handle, ctypes.POINTER(number), ctypes.c_wchar_p,
        ]
        self._kernel.CloseHandle.argtypes = [handle]
        self._kernel.FindFirstVolumeW.restype = handle
        self._kernel.FindFirstVolumeW.argtypes = [ctypes.c_wchar_p, number]
        self._kernel.FindNextVolumeW.argtypes = [handle, ctypes.c_wchar_p, number]
        self._kernel.FindVolumeClose.argtypes = [handle]
        self._kernel.QueryDosDeviceW.argtypes = [text, ctypes.c_wchar_p, number]

    def attach(self, image: Path) -> tuple[Any, str] | None:
        """A handle and the name of the drive it is in now, or None."""
        kind = _StorageType(_ISO_DEVICE, (ctypes.c_ubyte * 16)(*_MICROSOFT))
        handle = ctypes.c_void_p()
        said = self._disk.OpenVirtualDisk(
            ctypes.byref(kind), str(image), _MAY_READ, 0, None, ctypes.byref(handle)
        )
        if said != 0:
            log.info("Windows would not open %s: %s", image, said)
            return None
        # An image somebody else has open gets a second drive, and theirs stays.
        attached = self._disk.AttachVirtualDisk(handle, None, _READ_ONLY_AND_NO_LETTER, 0, None, None)
        size, name = ctypes.c_uint32(520), ctypes.create_unicode_buffer(260)
        if self._disk.GetVirtualDiskPhysicalPath(handle, ctypes.byref(size), name) != 0:
            log.info("Windows would not put %s in a drive: %s", image, attached)
            self._kernel.CloseHandle(handle)
            return None
        return handle, name.value.rpartition("\\")[2]

    def let_go(self, handle: Any) -> None:
        self._kernel.CloseHandle(handle)

    def volume_in(self, drive: str) -> Path | None:
        """The disc in ``drive``, by the name a folder without a letter has."""
        wanted = f"\\Device\\{drive}".casefold()
        for volume in self._volumes():
            device = ctypes.create_unicode_buffer(300)
            # Without the ``\\?\`` before it and the ``\`` after.
            self._kernel.QueryDosDeviceW(volume[4:-1], device, 300)
            if device.value.casefold() == wanted:
                return Path(volume)
        return None

    def _volumes(self) -> Iterator[str]:
        name = ctypes.create_unicode_buffer(300)
        search = self._kernel.FindFirstVolumeW(name, 300)
        if search in (None, ctypes.c_void_p(-1).value):
            return
        try:
            yield name.value
            while self._kernel.FindNextVolumeW(search, name, 300):
                yield name.value
        finally:
            self._kernel.FindVolumeClose(search)


@dataclass
class _Held:
    """One image this Goldwing has open."""

    image: str
    handle: Any
    #: Reads of it that nobody has had the answer of yet.
    reading: int = 1


def _aside(work: Callable[[], None]) -> None:
    """Closing an image can take Windows a second, and nobody waits for it."""
    threading.Thread(target=work, name="goldwing-image", daemon=True).start()


class WinImages:
    """Opens images for the reader, and lets them go for the window.

    The window asks from the thread that paints it. So nothing here waits for
    Windows while it holds the lock.
    """

    def __init__(
        self,
        windows: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        aside: Callable[[Callable[[], None]], None] = _aside,
    ) -> None:
        self._windows = windows
        self._clock, self._sleep, self._aside = clock, sleep, aside
        self._lock = threading.Lock()
        self._open: dict[Path, _Held] = {}
        #: What the window shows: a disc of ours, or a folder or a file on one.
        self._page: tuple[Path, ...] = ()
        self.closed = False

    def open(self, image: Path) -> Path | None:
        """The disc in ``image`` as a folder, or None when Windows cannot."""
        real = os.path.realpath(image)
        which = self._which(real)
        with self._lock:
            for root, held in self._open.items():
                if held.image == which:
                    held.reading += 1
                    return root
        if self.closed:
            return None
        try:
            if self._windows is None:
                self._windows = _Windows()
            answer = self._windows.attach(Path(real))
        except (OSError, AttributeError) as error:
            log.info("could not open %s: %s", image, error)
            return None
        if answer is None:
            return None
        handle, drive = answer
        root = self._when_ready(drive)
        with self._lock:
            # Goldwing may have been closed meanwhile. Then nobody would let it go.
            if root is not None and not self.closed:
                self._open[root] = _Held(which, handle)
                return root
        self._windows.let_go(handle)
        return None

    def _which(self, real: str) -> str:
        """What makes two images the same one: here, the file's name."""
        return real

    def _when_ready(self, drive: str) -> Path | None:
        until = self._clock() + READY_SECONDS
        while self._clock() < until and not self.closed:
            root = self._windows.volume_in(drive)
            try:
                if root is not None and next(root.iterdir(), None) is not None:
                    return root
            except OSError:
                pass  # The drive is there before the disc in it is.
            self._sleep(_LOOK_EVERY)
        return None

    def identify(self, image: Path, label: str = "") -> DiscProfile:
        """What is in this image. A film is looked at as the disc it is."""
        peek = peek_image(image)
        if peek.kind not in (ImageKind.BLU_RAY, ImageKind.DVD_VIDEO):
            return identify(image, label=label)
        name = label or peek.label or image.stem
        root = self.open(image)
        if root is None:
            return self._not_opened(image, name, peek.kind)
        try:
            profile = replace(identify(root, label=name), image=image)
        except Exception:
            self.put_away(root)
            raise
        if profile.kind is DiscKind.BLU_RAY and not (profile.protection or profile.refuses):
            # Looked at, and nothing is wrong. The engine plays the file itself.
            self.put_away(root)
            return identify(image, label=label)
        return profile

    @staticmethod
    def _not_opened(image: Path, name: str, kind: ImageKind) -> DiscProfile:
        """A film Windows will not open as a disc. It may still say that it is locked."""
        from .. import strings

        if kind is ImageKind.BLU_RAY:
            locked = names_a_lock(image)
            if locked is False:
                return identify(image, label=name)  # As before: the engine reads the file.
            protection = "aacs" if locked else ""
        else:
            protection = "css" if identify(image, label=name).protection else ""
        by_name = image.suffix.lower() != ".iso"
        return DiscProfile(
            kind=DiscKind.UNREADABLE if not protection
            else DiscKind.BLU_RAY if protection == "aacs" else DiscKind.DVD_VIDEO,
            root=image,
            label=name,
            protection=protection,
            problem="" if protection else strings.IMAGE_NEEDS_ISO if by_name else strings.IMAGE_DID_NOT_OPEN,
            refuses=True,
        )

    def put_away(self, root: Path) -> None:
        """One read of the image at ``root`` is over, and nobody wanted the answer."""
        with self._lock:
            held = self._open.get(root)
            if held is not None:
                held.reading = max(0, held.reading - 1)
        self._let_go_of_the_unused()

    def keep_only(self, root: Path | None, image: Path | None = None) -> None:
        """The window shows the disc at ``root`` now, which was opened as ``image``.

        Kept are that one, what it lies on, and what is still being read.
        """
        with self._lock:
            self._page = tuple(path for path in (root, image) if path is not None)
            held = self._open.get(root) if root is not None else None
            if held is not None:
                held.reading = max(0, held.reading - 1)
        self._let_go_of_the_unused()

    def close(self) -> None:
        self.closed = True
        with self._lock:
            self._page = ()
            for held in self._open.values():
                held.reading = 0
        self._let_go_of_the_unused()

    def _let_go_of_the_unused(self) -> None:
        with self._lock:
            going = [
                root for root, held in self._open.items()
                if held.reading == 0 and not any(page.is_relative_to(root) for page in self._page)
            ]
            handles = [self._open.pop(root).handle for root in going]
        for handle in handles:
            self._aside(lambda handle=handle: self._windows.let_go(handle))


def inside_one(path: Path) -> bool:
    """Is this on an image Windows opened for us?

    Goldwing and libvlc can read there. Windows starts no program from a place
    without a drive letter, and opens no file from one either.
    """
    return str(path).startswith("\\\\?\\Volume{")


_shared: WinImages | None = None


def shared() -> WinImages:
    """The one the Player uses. The reader opens images; the window lets them go."""
    global _shared
    if _shared is None:
        _shared = WinImages()
    return _shared


def identify_anything(path: Path, label: str = "") -> DiscProfile:
    """:func:`identify`, with the image of a film opened first."""
    if sys.platform == "win32" and is_image(path):
        return shared().identify(path, label)
    return identify(path, label=label)


__all__ = ["WinImages", "identify_anything", "inside_one", "shared"]
