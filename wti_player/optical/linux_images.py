"""Disc images on Linux: opened as the discs they are.

udisks puts an image on the computer for the person who asks, read-only, as
their file manager would: the file becomes a device, ``/dev/loop3``, and the
disc on it a folder. Then everything that works for a disc works for the image,
and a locked film is told before anything tries to play it. A desktop may mount
the device before Goldwing has asked, and that is as good. No window opens.

The device is asked for by a small helper, which then does nothing but wait for
Goldwing to let go of it. That happens when the disc is left, and it happens by
itself when Goldwing ends, however and whenever that ends. The helper then takes
the folder and the device away again. So nothing is left behind.

Keeping count of what is still wanted is the same as on Windows, and shared.
"""

from __future__ import annotations

import logging
import os
import re
import select
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import linux_ask
from .identify import DiscKind, DiscProfile, identify
from .image import ImageKind, is_image, peek_image
from .linux_drives import known_of, label_of, system_mounts
from .win_images import WinImages

log = logging.getLogger(__name__)

#: How a disc can be written. Both are often there, and the first keeps every
#: name as it was typed. Nothing else is mounted: a disc is one of these.
_KINDS = ("udf", "iso9660")

#: How long the system may take to see what is on a device. It takes no time.
_SEE_SECONDS = 1.0
_LOOK_EVERY = 0.1

#: Longer than letting go ever takes, unless something is using the disc.
_GONE_SECONDS = 20.0

#: ``$0`` is udisksctl and ``$1`` the image. The answer goes to Goldwing: how
#: udisksctl ended, the device's name, and what was said. ``use`` tells which
#: use of that name this is, because names are given out again. ``read`` comes
#: back when Goldwing has let go or has ended, and that may have been before
#: there was a device. The film may take a moment to be closed, and a game can
#: be running from the disc: that one is asked after now and then, and never
#: cut off.
_HOLD = """
trap '' HUP INT TERM PIPE
said=$("$0" loop-setup -r --no-partition-scan --no-user-interaction -f "$1" </dev/null 2>&1)
code=$?
name=${said##*/dev/}
name=${name%%[!a-z0-9]*}
use=$(cat "/sys/block/$name/diskseq" 2>/dev/null)
printf '%s\\n' "$code" "$name" "$said"
exec >/dev/null 2>&1
[ "$code" = 0 ] || exit
read -r nothing
n=0
while [ -e "/sys/block/$name/loop" ] && [ "$(cat "/sys/block/$name/diskseq" 2>/dev/null)" = "$use" ]; do
  "$0" unmount -b "/dev/$name" --no-user-interaction
  grep -q "^/dev/$name " /proc/self/mounts || "$0" loop-delete -b "/dev/$name" --no-user-interaction
  n=$((n + 1))
  if [ $n -lt 20 ]; then sleep 0.5; else sleep 15; fi
done
"""


class _Udisks:
    """The questions, asked of udisks itself."""

    def __init__(self) -> None:
        #: Why the last one asked for on this thread did not open.
        self._why = threading.local()

    @property
    def why(self) -> type[Exception] | None:
        return getattr(self._why, "said", None)

    def attach(self, image: Path) -> tuple[Any, str] | None:
        """The helper that will let it go, and the name of its device. Or None."""
        self._why.said = None
        name = ""
        helper = subprocess.Popen(
            ["/bin/sh", "-c", _HOLD, "udisksctl", str(image)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, cwd="/", env=linux_ask.plain_environment(),
        )
        try:
            name = self._name_from(helper)
            self._mount(name)
        except (linux_ask.NoUdisks, linux_ask.NotAllowed, linux_ask.WouldNot) as error:
            if not name or self.volume_in(name) is None:
                self._why.said = type(error)
                self.let_go(helper)
                return None
        return helper, name

    @staticmethod
    def _name_from(helper: Any) -> str:
        """The device the helper was given, ``loop3``."""
        with helper.stdout as answer:
            if not select.select([answer], [], [], linux_ask.UDISKS_SECONDS)[0]:
                raise linux_ask.WouldNot("no answer")
            code, name, said = (*answer.read().decode("utf-8", "replace").split("\n", 2), "", "", "")[:3]
        if code != "0":
            raise linux_ask.what_went_wrong(int(code or 1), said)
        if not re.fullmatch(r"loop\d+", name):
            raise linux_ask.WouldNot(said)
        return name

    @staticmethod
    def _mount(name: str) -> None:
        until = time.monotonic() + _SEE_SECONDS
        while not known_of(name).get("ID_FS_USAGE"):
            if time.monotonic() > until:
                raise linux_ask.WouldNot("no disc in that image")
            time.sleep(_LOOK_EVERY)
        for kind in _KINDS:
            try:
                linux_ask.udisks("mount", "-b", f"/dev/{name}", "-t", kind)
                return
            except linux_ask.WouldNot:
                if kind == _KINDS[-1]:
                    raise

    def let_go(self, helper: Any) -> None:
        helper.stdin.close()
        try:
            helper.wait(_GONE_SECONDS)
        except subprocess.TimeoutExpired:
            log.info("something is still using a disc image")

    def volume_in(self, name: str) -> Path | None:
        return next((Path(mount.folder) for mount in system_mounts() if mount.name == name), None)

    def label(self, root: Path) -> str:
        return next((label_of(mount.name) for mount in system_mounts() if mount.folder == str(root)), "")


class LinuxImages(WinImages):
    """Opens images for the reader, and lets them go for the window."""

    def __init__(self, system: Any = None, **more: Any) -> None:
        self._system = system if system is not None else _Udisks()
        super().__init__(self._system, **more)

    def _which(self, real: str) -> str:
        """A disc built again under the same name is another disc."""
        try:
            told = os.stat(real)
        except OSError:
            return real
        return f"{real}\0{told.st_dev}:{told.st_ino}:{told.st_size}:{told.st_mtime_ns}"

    def _when_ready(self, drive: str) -> Path | None:
        return self._system.volume_in(drive)

    def identify(self, image: Path, label: str = "") -> DiscProfile:
        """What is in this image, read as the disc it is."""
        root = self.open(image)
        if root is not None:
            try:
                profile = identify(root, label=label or self._system.label(root) or image.stem)
            except Exception:
                self.put_away(root)
                raise
            if profile.kind is not DiscKind.EMPTY:
                return replace(profile, image=image)
            self.put_away(root)
        peek = peek_image(image)
        if peek.kind not in (ImageKind.BLU_RAY, ImageKind.DVD_VIDEO):
            return identify(image, label=label)
        # A film nobody has looked into. The engine gets it only when it is a
        # Blu-ray whose own table names no lock.
        profile = self._not_opened(image, label or peek.label or image.stem, peek.kind)
        return replace(profile, problem=self._why_not()) if profile.problem else profile

    def _why_not(self) -> str:
        from .. import strings

        return {
            linux_ask.NoUdisks: strings.LINUX_NO_UDISKS,
            linux_ask.NotAllowed: strings.LINUX_NO_IMAGES_FOR_YOU,
        }.get(self._system.why, strings.IMAGE_DID_NOT_OPEN)


_shared: LinuxImages | None = None


def shared() -> LinuxImages:
    """The one the Player uses. The reader opens images; the window lets them go."""
    global _shared
    if _shared is None:
        _shared = LinuxImages()
    return _shared


def identify_anything(path: Path, label: str = "") -> DiscProfile:
    """:func:`identify`, with an image opened first."""
    if not sys.platform.startswith("linux"):
        return identify(path, label=label)
    try:
        if not is_image(path):
            return identify(path, label=label)
        with path.open("rb"):
            pass
    except PermissionError:
        from .. import strings

        return DiscProfile(
            kind=DiscKind.UNREADABLE, root=path, label=label or path.stem, problem=strings.LINUX_NOT_ALLOWED,
        )
    except OSError:
        pass  # A failing disk, or a file that has just gone: said further on.
    return shared().identify(path, label)


__all__ = ["LinuxImages", "identify_anything", "shared"]
