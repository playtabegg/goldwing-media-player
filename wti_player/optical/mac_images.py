"""Disc images on a Mac: opened as the discs they are.

On Windows an image is looked at without being opened, and libvlc is handed
the file. On a Mac the system can put an image on the machine as a disc, for
nothing, so that is what happens: the image becomes a folder, and everything
that already works for a folder works for it. A DVD image gets its menu and
its chapters, a game's image shows its art and its files, and a locked Blu-ray
image is seen to be locked before anything tries to play it.

The image is opened read-only, never shown in Finder, and put away again when
the disc is left. Goldwing's own are kept in a folder of its own, one folder to
each running Goldwing, so one that was cut off can be tidied up by the next.
"""

from __future__ import annotations

import itertools
import logging
import os
import plistlib
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from .identify import DiscKind, DiscProfile, identify
from .image import ImageKind, is_image, peek_image

log = logging.getLogger(__name__)

HDIUTIL = "/usr/bin/hdiutil"
#: Opening takes well under a second. An image on a slow disk can take longer;
#: this is where it stops being slow and starts being stuck.
ATTACH_SECONDS = 60
#: How long to ask politely for an image to be let go of before insisting. The
#: engine may still be closing the film that was playing from it.
POLITE_TRIES = 10
#: The same for one a game was started from, with somebody waiting to see the disc.
LENT_TRIES = 4
#: Long, because stopping one half way leaves an image that is open and has no
#: folder, and that one can be neither opened nor put away. A busy Mac takes 20.
DETACH_SECONDS = 120
POLITE_PAUSE = 0.5

Run = Callable[..., "subprocess.CompletedProcess[bytes]"]


def default_base() -> Path:
    return Path.home() / "Library" / "Caches" / "We The Indies" / "Player" / "images"


@dataclass
class _Held:
    """One image this Goldwing has open."""

    #: The file it came from, by its real path.
    image: str
    #: The folder made to hold it.
    holder: Path
    #: Counts up, so an image inside another image is always the later one.
    number: int
    #: Every folder it has. An image can hold more than one volume, and the Mac
    #: lists them in any order.
    mounts: list[Path]
    #: The same folders, by their real paths.
    places: list[str]
    #: Which file that was: a new one can be saved under the same name.
    file: object = None
    #: How many reads have it open and have not yet been answered.
    reading: int = 1
    #: Something outside Goldwing may be using it: a game started from it, a
    #: file open in another program. Never taken away by force.
    lent: bool = False


#: One count for the whole program, so no two holders ever share a name.
_numbers = itertools.count(1)


class MacImages:
    """The images this Goldwing has open.

    One stays open for as long as it is on the page, is being read, has been
    lent to another program, or has one of those lying on it. Anything else is
    put away.
    """

    def __init__(self, base: Path | None = None, run: Run = subprocess.run) -> None:
        self._base = base if base is not None else default_base()
        self._run = run
        self._lock = threading.Lock()
        #: One conversation with the system at a time, so an image is never
        #: being put away while the same one is being opened.
        self._system = threading.RLock()
        self._open: dict[Path, _Held] = {}
        #: On their way out, on a thread that a closing Goldwing will not wait for.
        self._leaving: dict[Path, _Held] = {}
        #: What the window is showing: where it is, and the file or folder it is.
        self._page: Path | None = None
        self._page_file = ""
        #: Folders an image is being opened into at this moment.
        self._opening: set[Path] = set()
        self._swept = False
        self.closed = False

    # -- opening -----------------------------------------------------------

    def open(self, image: Path) -> Path | None:
        """Put ``image`` on the machine and say where. ``None`` when it will not go.

        Takes up to a second or so, so never on the interface's thread. Whoever
        asks is reading it, until :meth:`put_away` or :meth:`keep_only`.
        """
        self._sweep_once()
        real = os.path.realpath(image)
        with self._system:
            self._keep_what_carries(real)
            root = self._opened(image)
            # Once more: what it lies on may have been let go of meanwhile. It
            # cannot have gone, because nothing goes while this is being done.
            if root is not None:
                self._keep_what_carries(real)
        if root is None:
            self._put_away_the_unused()
        return root

    def _opened(self, image: Path) -> Path | None:
        # Asked to open it first, and asked where it is only when the Mac says
        # no. The other way about, a new image saved over an old one that is
        # still open would be shown as the old one.
        root, refused = self._open_afresh(image)
        if refused:
            root, changed = self._already_open(image)
            if changed:
                # Written over in place while it was open. What is mounted is
                # neither the old disc nor the new one.
                root, _refused = self._open_afresh(image)
        return root

    def _open_afresh(self, image: Path) -> tuple[Path | None, bool]:
        """Where it is now, and whether it was the Mac that said no."""
        was = _which_file(image)
        holder = self._base / f"{os.getpid()}-{next(_numbers)}"
        with self._lock:
            if self.closed:
                return None, False
            try:
                # Made before it is written down: what close() leaves behind
                # watches the folder, and stops when there is none.
                holder.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                log.warning("could not make %s: %s", holder, error)
                return None, False
            self._opening.add(holder)
        mounts = self._attach(image, holder)
        # Everything that has to ask the disk, before the tables are locked.
        real, places = os.path.realpath(image), [os.path.realpath(mount) for mount in mounts or ()]
        root = _best(mounts) if mounts else None
        with self._lock:
            self._opening.discard(holder)
            if self.closed:
                # Goldwing closed meanwhile, and what close() left behind is
                # watching this folder.
                return None, False
            if mounts and root is not None:
                self._open[root] = _Held(real, holder, _number(holder), mounts, places, was)
                return root, False
        if mounts is None:
            # Given up on, and the Mac may still finish it. Then it goes again.
            _leave_behind(_WAIT_FOR, [str(holder)])
            return None, False
        _remove_empty(holder)
        return None, True

    def _already_open(self, image: Path) -> tuple[Path | None, bool]:
        """Where ``image`` is, when it is on this Mac already.

        The Mac refuses to open one image twice, and a person has no way to
        know why: they opened it in Finder, or it is the page they are on, or
        the film from it ended a moment ago and it is still being put away.

        The second answer is True when it was one of ours, and the file has
        changed since, and it has been put away to be opened again.
        """
        now = _which_file(image)
        found = self._mounts_of(image)
        theirs: list[Path] = []
        changed: list[tuple[Path, _Held]] = []
        with self._lock:
            ours = {**self._leaving, **self._open}
            for mounts in found:
                root = next((r for r, held in ours.items() if set(held.mounts) & set(mounts)), None)
                if root is None:
                    theirs = theirs or mounts
                elif ours[root].file == now:
                    ours[root].reading += 1
                    self._leaving.pop(root, None)
                    self._open[root] = ours[root]
                    return root, False
                elif _same_place(ours[root].file, now):
                    changed.append((root, ours[root]))
        if theirs:
            # Somebody else opened it. It is not ours to put away, so it is not
            # written down.
            return _best(theirs), False
        gone = False
        for root, held in changed:
            # By force, unless a game may be running from it. Then a few times,
            # because the Mac itself may be looking at it for a moment.
            if any(
                self._detach(root, force=not held.lent) or time.sleep(POLITE_PAUSE)
                for _ in range(LENT_TRIES)
            ):
                gone = True
                _remove_empty(held.holder)
                with self._lock:
                    self._open.pop(root, None)
                    self._leaving.pop(root, None)
        return None, gone

    def _keep_what_carries(self, real: str) -> None:
        """An image on an image that is on its way out: that one stays after all."""
        with self._lock:
            for mount in self._carrying([real], {**self._open, **self._leaving}):
                held = self._leaving.pop(mount, None)
                if held is not None:
                    self._open[mount] = held

    def _mounts_of(self, image: Path) -> list[list[Path]]:
        """Everywhere this Mac says it is. A file saved over an open one is listed twice."""
        try:
            answer = self._run(
                [HDIUTIL, "info", "-plist"], capture_output=True, timeout=ATTACH_SECONDS, check=False
            )
            opened = plistlib.loads(answer.stdout)["images"]
        except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException, KeyError,
                TypeError, ValueError):
            return []
        # The likely ones first: the same file can go by another name, but
        # asking about every image on the Mac may wake a disk that is asleep.
        names = {_plain(os.path.abspath(image)), _plain(os.path.realpath(image))}
        opened = sorted(opened, key=lambda one: _plain(str(one.get("image-path") or "")) not in names)
        found: list[list[Path]] = []
        for one in opened:
            path = str(one.get("image-path") or "")
            if found and _plain(path) not in names:
                break
            try:
                if os.path.samefile(path, image) and (mounts := _mounted(one)):
                    found.append(mounts)
            except OSError:
                continue
        return found

    def _attach(self, image: Path, holder: Path) -> list[Path] | None:
        """Its folders, none when the Mac refused, ``None`` when it never answered."""
        try:
            answer = self._run(
                [
                    HDIUTIL, "attach", os.path.abspath(image),
                    "-readonly", "-nobrowse", "-noautoopen", "-noverify", "-noautofsck",
                    # An image with a password is asked for it here, given
                    # nothing, and refused, where it would put up a window.
                    "-stdinpass",
                    "-plist", "-mountroot", str(holder),
                ],
                input=b"", capture_output=True, timeout=ATTACH_SECONDS, check=False,
            )
        except subprocess.TimeoutExpired:
            log.warning("gave up on opening %s", image)
            return None
        except (OSError, subprocess.SubprocessError) as error:
            log.warning("could not open %s: %s", image, error)
            return []
        return _mount_points(answer.stdout) if answer.returncode == 0 else []

    def identify(self, image: Path, label: str = "") -> DiscProfile:
        """What is in this image, read as the disc it is."""
        from .. import strings

        root = self.open(image)
        if root is not None:
            try:
                profile = identify(root, label=label or root.name)
            except Exception:
                self.put_away(root)
                raise
            if profile.kind is not DiscKind.EMPTY:
                return replace(profile, image=image)
            self.put_away(root)
        # Not a disc the Mac can open. What it says about itself is still worth
        # showing for a game or a disc of files. A film is not handed on: it
        # has not been looked at, and looking is how a locked one is told.
        peek = peek_image(image)
        if peek.kind in (ImageKind.BLU_RAY, ImageKind.DVD_VIDEO):
            return DiscProfile(
                kind=DiscKind.UNREADABLE,
                root=image,
                label=label or peek.label or image.stem,
                problem=strings.IMAGE_WOULD_NOT_OPEN,
                refuses=True,
            )
        return identify(image, label=label)

    # -- letting go --------------------------------------------------------

    def lend(self, path: Path) -> None:
        """Something outside Goldwing is using this one now."""
        real = os.path.realpath(path)
        with self._lock:
            for held in self._open.values():
                if real in held.places or _inside(real, held.places):
                    held.lent = True

    def put_away(self, root: Path) -> None:
        """One read of the image at ``root`` is over, and nobody wanted the answer."""
        with self._lock:
            held = self._open.get(root)
            if held is None:
                return
            held.reading = max(0, held.reading - 1)
        self._put_away_the_unused()

    def keep_only(self, root: Path | None, image: Path | None = None) -> None:
        """The window shows the disc at ``root`` now, which came from ``image``.

        Nothing else is kept but what is still being read or is out on loan. A
        folder that is not an image of ours is told by ``image`` alone.
        """
        real = os.path.realpath(image) if image is not None else ""
        with self._lock:
            self._page, self._page_file = root, real
            held = self._open.get(root) if root is not None else None
            if held is not None:
                # That read has been answered. The page holds it from here on.
                held.reading = max(0, held.reading - 1)
        self._put_away_the_unused()

    def _put_away_the_unused(self) -> None:
        with self._lock:
            kept = {
                mount for mount, held in self._open.items()
                if mount == self._page or held.reading or held.lent
            }
            on_them = [self._open[mount].image for mount in kept]
            kept |= self._carrying([*on_them, self._page_file], self._open)
            going = [(mount, held) for mount, held in self._open.items() if mount not in kept]
            for mount, held in going:
                del self._open[mount]
                self._leaving[mount] = held
        if going:
            self._start_putting_away(going)

    @staticmethod
    def _carrying(files: Iterable[str], among: dict[Path, _Held]) -> set[Path]:
        """The images these files are on, and the ones those are on in turn.

        A disc of files can hold a disc image. Opening that one leaves the page
        the first was on, but not the first: it is what the second is read from.
        """
        found: set[Path] = set()
        waiting = list(files)
        while waiting:
            file = waiting.pop()
            for mount, held in among.items():
                if mount not in found and _inside(file, held.places):
                    found.add(mount)
                    waiting.append(held.image)
        return found

    def _start_putting_away(self, going: list[tuple[Path, _Held]]) -> None:
        threading.Thread(
            target=self._put_all_away, args=(_inner_first(going),), name="goldwing-images", daemon=True
        ).start()

    def _put_all_away(self, going: list[tuple[Path, _Held]]) -> None:
        for mount, held in going:
            for attempt in range(POLITE_TRIES + 1):
                with self._system:
                    # Asked for again while it was on its way out.
                    if not self._is_leaving(mount, held):
                        break
                    if self._detach(mount, force=attempt == POLITE_TRIES):
                        break
                time.sleep(POLITE_PAUSE)
            if self._is_leaving(mount, held):
                _remove_empty(held.holder)
                with self._lock:
                    self._leaving.pop(mount, None)

    def _is_leaving(self, mount: Path, held: _Held) -> bool:
        with self._lock:
            return self._leaving.get(mount) is held

    def close(self) -> None:
        """Goldwing is closing. Hand what is open to something that outlives it.

        Nobody waits for this: the window is already gone, and a disc image
        being put away is not worth keeping a program around for.
        """
        with self._lock:
            self.closed = True
            every = {**self._leaving, **self._open}
            going = _inner_first(every.items())
            # A game running from one, and whatever that one is read from.
            lent = {mount for mount, held in every.items() if held.lent}
            lent |= self._carrying([every[mount].image for mount in lent], every)
            opening = list(self._opening)
            self._open.clear()
        if going:
            told = [
                word
                for mount, held in going
                for word in (str(mount), str(held.holder), "" if mount in lent else "force")
            ]
            _leave_behind(_PUT_AWAY, told)
        for holder in opening:
            _leave_behind(_WAIT_FOR, [str(holder)])

    def _detach(self, mount: Path, *, force: bool = False) -> bool:
        command = [HDIUTIL, "detach", str(mount)] + (["-force"] if force else [])
        with self._system:
            try:
                answer = self._run(command, capture_output=True, timeout=DETACH_SECONDS, check=False)
                return answer.returncode == 0
            except (OSError, subprocess.SubprocessError):
                return False

    def _sweep_once(self) -> None:
        """Put away what a Goldwing that never got to close left open."""
        with self._lock:
            if self._swept:
                return
            self._swept = True
        for holder in _children(self._base):
            owner = holder.name.partition("-")[0]
            if not owner.isdigit() or _alive(int(owner)):
                continue
            for mount in _children(holder):
                if os.path.ismount(mount):
                    self._detach(mount)
            _remove_empty(holder)


#: One image after another, the ones inside others first.
_PUT_AWAY = """
while [ $# -ge 3 ]; do
  for i in 1 2 3 4 5 6; do "$0" detach "$1" >/dev/null 2>&1 && break; sleep 0.5; done
  [ -n "$3" ] && [ -d "$1" ] && "$0" detach -force "$1" >/dev/null 2>&1
  rmdir "$2" 2>/dev/null
  shift 3
done
"""

#: An image that was still being opened when Goldwing closed.
_WAIT_FOR = """
n=0
while [ $n -lt 120 ] && [ -d "$1" ]; do
  for mount in "$1"/*; do
    [ -d "$mount" ] && "$0" detach "$mount" >/dev/null 2>&1 && rmdir "$1" 2>/dev/null
  done
  sleep 0.5
  n=$((n + 1))
done
rmdir "$1" 2>/dev/null
"""


def _leave_behind(script: str, words: list[str]) -> None:
    """Start something small that goes on after Goldwing has gone."""
    try:
        subprocess.Popen(
            ["/bin/sh", "-c", script, HDIUTIL, *words],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, cwd="/",
        )
    except OSError as error:
        log.warning("could not put the open images away: %s", error)


def _inner_first(going: Iterable[tuple[Path, _Held]]) -> list[tuple[Path, _Held]]:
    return sorted(going, key=lambda one: one[1].number, reverse=True)


def _mounted(told: object) -> list[Path]:
    """The folders in one of hdiutil's answers about an image."""
    try:
        entities = told["system-entities"]  # type: ignore[index]
        return [Path(entity["mount-point"]) for entity in entities if entity.get("mount-point")]
    except (KeyError, TypeError, AttributeError):
        return []


def _mount_points(plist: bytes) -> list[Path]:
    try:
        return _mounted(plistlib.loads(plist))
    except (plistlib.InvalidFileException, ValueError):
        return []


def _best(mounts: list[Path]) -> Path:
    """An image can hold more than one volume. The one with a disc on it."""
    for name in ("BDMV", "VIDEO_TS", "autorun.inf", ".wti_meta.json"):
        for mount in mounts:
            try:
                if (mount / name).exists():
                    return mount
            except OSError:
                # A disc whose top folder will not be read. Reading the disc
                # says so in words; not knowing here must not lose track of it.
                continue
    return mounts[0]


def _plain(path: str) -> str:
    """A file's name, however its accents and its capitals were typed."""
    return unicodedata.normalize("NFC", os.path.basename(path)).casefold()


def _which_file(image: Path) -> object:
    try:
        told = os.stat(image)
    except OSError:
        return None
    return told.st_dev, told.st_ino, told.st_size, told.st_mtime_ns


def _same_place(one: object, other: object) -> bool:
    """The same file on the disk, whatever has been written into it since."""
    return isinstance(one, tuple) and isinstance(other, tuple) and one[:2] == other[:2]


def _inside(real: str, places: Iterable[str]) -> bool:
    """Is it in one of those? By real paths: ``/tmp`` is ``/private/tmp`` to a Mac.

    Worked out beforehand, because this is asked with the tables locked, and
    the window must never wait there for a disk to answer.
    """
    return any(real.startswith(place + os.sep) for place in places)


def _number(holder: Path) -> int:
    return int(holder.name.rpartition("-")[2])


def _children(folder: Path) -> Iterable[Path]:
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def _remove_empty(holder: Path) -> None:
    """Take away a folder of ours, and only if nothing is in it."""
    for child in _children(holder):
        if not os.path.ismount(child):
            try:
                child.rmdir()
            except OSError:
                pass
    try:
        holder.rmdir()
    except OSError:
        pass


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


_shared: MacImages | None = None


def shared() -> MacImages:
    """The one the Player uses. The reader opens images; the window lets them go.

    Once closed it stays closed: a slow read that gets here after the window
    has gone must not open an image nobody will put away.
    """
    global _shared
    if _shared is None:
        _shared = MacImages()
    return _shared


def identify_anything(path: Path, label: str = "") -> DiscProfile:
    """:func:`identify`, with an image opened first."""
    if is_image(path):
        return shared().identify(path, label)
    return identify(path, label=label)


__all__ = ["MacImages", "identify_anything", "shared"]
