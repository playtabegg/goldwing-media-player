"""Find libvlc and import ``python-vlc`` against it.

The Player never assumes VLC is installed on the machine. It carries its own
copy, and this module is the only place that knows where to look:

1. ``vendor/vlc`` in the repo — what ``tools/fetch_vlc.py`` creates, and what
   a developer gets. Also the frozen build's ``_internal/vlc`` next to the EXE.
   On a Mac the folder is named for the processor it is built for,
   ``vendor/vlc-macos-arm64`` or ``vendor/vlc-macos-x86_64``. On Linux it is
   ``vendor/vlc-linux-x86_64``.
2. ``$WTI_PLAYER_VLC_HOME`` — an operator escape hatch, for a source
   checkout: a built app uses only the engine inside itself.
3. A system VLC (Program Files, then the ``VideoLAN/VLC`` registry key), so a
   machine that already has VLC works without the vendored copy. On a Mac that
   is ``/Applications/VLC.app``, which is always refused: see
   :func:`carries_descrambler`. Linux has no third place. The VLC a Linux
   system has opens locked discs with libraries from all over the system, so
   it is not looked at, and :func:`refuse_strangers` makes sure that nothing
   of it came along.

``python-vlc`` decides where to load the DLL from *at import time*, from the
process environment, so nothing may import ``vlc`` before :func:`load_vlc`
has run. Import this module instead of ``vlc`` anywhere in the app.
"""

from __future__ import annotations

import os
import platform
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from .. import repairs

#: Env var an operator can set to point at any VLC 3.x directory.
VLC_HOME_ENV = "WTI_PLAYER_VLC_HOME"

#: Files that must be present for a directory to count as a VLC runtime.
_REQUIRED = ("libvlc.dll", "libvlccore.dll", "plugins")

#: Plugins that mean a runtime carries a CSS descrambler. VideoLAN compiles
#: libdvdcss straight into these two — not as a separate DLL, so their mere
#: presence is the whole signal — and a runtime holding them is one this
#: program must not use, wherever it came from.
_FORBIDDEN_PLUGINS = ("libdvdread_plugin.dll", "libdvdnav_plugin.dll")

#: The same three facts about a Mac runtime. VideoLAN's Mac build keeps its
#: two libraries in ``lib`` and its plugins beside that folder, and the same
#: two DVD plugins have libdvdcss compiled into them.
_REQUIRED_MAC = ("lib/libvlc.dylib", "lib/libvlccore.dylib", "plugins")
_FORBIDDEN_PLUGINS_MAC = ("libdvdread_plugin.dylib", "libdvdnav_plugin.dylib")

#: On a Mac the descrambler could also be a library of its own, which libdvdread
#: looks for by name. One of those anywhere in a runtime is the same refusal.
_FORBIDDEN_LIBRARY_MAC = "libdvdcss"

#: And about a Linux one, which is Goldwing's own and has its plugins where
#: the core looks for them by itself.
_REQUIRED_LINUX = ("lib/libvlc.so.5", "lib/libvlccore.so.9", "lib/vlc/plugins")

#: On Linux a lock-opener is any library with one of these in its name: the
#: ones for DVDs, the ones for Blu-rays, and the ones for Japanese broadcasts.
#: The build and ``tools/fetch_vlc.py`` go by the same list.
LOCK_OPENERS_LINUX = ("dvdcss", "dvdread", "dvdnav", "aacs", "bdplus", "mmbd", "aribcam", "aribb25")

#: What the engine is made of. On Linux another VLC can lend these unasked.
_OF_AN_ENGINE = re.compile(r"/(libvlc[^/]*|[^/]*bluray[^/]*|vlc/plugins/.*_plugin\.so)$")
_A_LIBRARY = re.compile(r"\.so(\.[^/]*)?$")
#: From a line of ``/proc/self/maps``: what may be done with that piece, which is
#: the second of its five fields, and the name at the end.
_MAPPED = re.compile(r"^\S+ +(\S+) +(?:\S+ +){3}(\S.*)$", re.MULTILINE)

_loaded: ModuleType | None = None
_loaded_from: Path | None = None


def _on_linux() -> bool:
    return sys.platform.startswith("linux")


class RuntimeRefused(RuntimeError):
    """A VLC runtime was found and is not one we are willing to use."""


def _way_back(*, refused: bool = False) -> str:
    """How to get a working engine. A Mac app is replaced, not reinstalled."""
    if sys.platform == "darwin" and _frozen_root() is not None:
        return "Drag a fresh copy of Goldwing to your Applications folder: the engine is inside."
    if _on_linux() and _frozen_root() is not None:
        return "Download a fresh copy of Goldwing: the engine is inside."
    if refused and not _on_linux():
        return "Reinstalling Goldwing restores its own engine."
    return "In a source checkout, run:  python tools/fetch_vlc.py"


class LibVlcNotFound(RuntimeError):
    """No usable VLC runtime on this machine.

    Carries the list of places that were tried, because the answer the user
    needs ("run tools/fetch_vlc.py") depends on which of them was empty.
    """

    def __init__(self, searched: list[Path]) -> None:
        self.searched = searched
        listing = "\n  ".join(str(path) for path in searched) or "(nowhere)"
        super().__init__(
            "Goldwing could not find its video engine (libvlc).\n"
            f"Looked in:\n  {listing}\n" + _way_back()
        )


@dataclass(frozen=True)
class VlcRuntime:
    """A located VLC 3.x runtime directory."""

    home: Path

    @property
    def libvlc(self) -> Path:
        if sys.platform == "darwin":
            return self.home / "lib" / "libvlc.dylib"
        if _on_linux():
            return self.home / "lib" / "libvlc.so.5"
        return self.home / "libvlc.dll"

    @property
    def libvlccore(self) -> Path:
        if sys.platform == "darwin":
            return self.home / "lib" / "libvlccore.dylib"
        if _on_linux():
            return self.home / "lib" / "libvlccore.so.9"
        return self.home / "libvlccore.dll"

    @property
    def plugins(self) -> Path:
        if _on_linux():
            return self.home / "lib" / "vlc" / "plugins"
        return self.home / "plugins"


def _is_runtime(path: Path) -> bool:
    required = _REQUIRED_MAC if sys.platform == "darwin" else _REQUIRED
    if _on_linux():
        required = _REQUIRED_LINUX
    return all((path / name).exists() for name in required)


def carries_descrambler(home: Path) -> bool:
    """Does this runtime hold VideoLAN's DVD plugins?

    Those plugins have libdvdcss compiled into them, so a runtime with either
    of them is a runtime that can break CSS. Ours is built without them; a
    VLC somebody installed from videolan.org has both.
    """
    if sys.platform == "darwin":
        return _carries(home, _opens_locks_on_a_mac)
    if _on_linux():
        return _carries(home, opens_locks_on_linux)
    plugins = home / "plugins"
    if not plugins.is_dir():
        return False
    for name in _FORBIDDEN_PLUGINS:
        try:
            if any(plugins.rglob(name)):
                return True
        except OSError:
            continue
    return False


def _opens_locks_on_a_mac(name: str) -> bool:
    return name in _FORBIDDEN_PLUGINS_MAC or name.startswith(_FORBIDDEN_LIBRARY_MAC)


def opens_locks_on_linux(name: str) -> bool:
    """Is a file of this name, in small letters, one that opens locked discs?"""
    return any(opener in name for opener in LOCK_OPENERS_LINUX)


def _carries(home: Path, opens_locks: Callable[[str], bool]) -> bool:
    """The same question of a Mac or Linux runtime, asked of every file in it.

    Names are compared without regard to case, because a Mac's disk is. A folder
    that cannot be read is not one that can be vouched for, so that is a
    refusal too. Links are followed, as libvlc follows them.
    """
    unreadable: list[OSError] = []
    seen: set[str] = set()
    for folder, folders, files in os.walk(home, onerror=unreadable.append, followlinks=True):
        real = os.path.realpath(folder)
        if real in seen:
            folders.clear()
            continue
        seen.add(real)
        for name in files:
            if opens_locks(name.lower()):
                return True
    return bool(unreadable)


def mac_vendor_name(machine: str = "") -> str:
    """The vendored runtime's folder for one kind of Mac.

    One folder each, because the two are different files and a machine that
    builds both needs both. ``platform.machine`` answers for the running
    program, so an Intel Python under Rosetta gets the Intel runtime.
    """
    return "vlc-macos-" + (machine or platform.machine())


def linux_vendor_name(machine: str = "") -> str:
    """The same for Linux."""
    return "vlc-linux-" + (machine or platform.machine())


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _frozen_root() -> Path | None:
    """Where PyInstaller unpacked us, if we are frozen."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return None


def _registry_vlc() -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:  # pragma: no cover - Windows only
        return None
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(
                    hive, r"SOFTWARE\VideoLAN\VLC", 0, winreg.KEY_READ | view
                ) as key:
                    install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
            except OSError:
                continue
            if install_dir:
                return Path(install_dir)
    return None


def candidate_homes() -> list[Path]:
    """Every directory we would accept a VLC runtime from, best first."""
    candidates: list[Path] = []
    frozen = _frozen_root()
    if frozen is not None:
        candidates.append(frozen / "vlc")
        candidates.append(Path(sys.executable).parent / "vlc")
    vendored = mac_vendor_name() if sys.platform == "darwin" else "vlc"
    if _on_linux():
        vendored = linux_vendor_name()
    candidates.append(_repo_root() / "vendor" / vendored)

    override = os.environ.get(VLC_HOME_ENV)
    if override and not (frozen is not None and repairs.ON):
        candidates.insert(0, Path(override))

    if frozen is not None:
        # A built Player looks in exactly two places, both inside itself.
        # Everything below this line is for a source checkout.
        return _unique(candidates)

    if sys.platform == "win32":
        for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_name)
            if base:
                candidates.append(Path(base) / "VideoLAN" / "VLC")
        registry = _registry_vlc()
        if registry is not None:
            candidates.append(registry)
    elif sys.platform == "darwin":
        # Found so that it can be refused by name. VideoLAN's own app carries
        # both DVD plugins, and "we found one and will not use it" is a truer
        # thing to tell a developer than "we found nothing".
        candidates.append(Path("/Applications/VLC.app/Contents/MacOS"))

    return _unique(candidates)


def _unique(candidates: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    unique: list[Path] = []
    for candidate in candidates:
        resolved = candidate.expanduser()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def find_runtime() -> VlcRuntime:
    """Locate a VLC runtime we are willing to use, or raise.

    Two rules, and both are about the CSS ruling rather than about finding a
    library.

    **A built Player uses the runtime it shipped with, and nothing else.**
    The search below falls through to Program Files and the registry, which
    is a convenience for a source checkout. In a build it would mean that a
    damaged bundled runtime silently promotes the Player onto VideoLAN's own
    VLC — whose DVD plugins have libdvdcss compiled in. The product would
    then be shipping a lock-breaker, with nothing on screen to say so.

    **And any runtime carrying those plugins is refused**, wherever it came
    from. Belt as well as braces: the first rule depends on knowing we are
    frozen, and this one does not depend on anything.
    """
    searched = candidate_homes()
    refused: list[Path] = []
    for candidate in searched:
        if not _is_runtime(candidate):
            continue
        if carries_descrambler(candidate):
            refused.append(candidate)
            continue
        return VlcRuntime(candidate)

    if refused:
        listing = "\n  ".join(str(path) for path in refused)
        if _on_linux():
            raise RuntimeRefused(
                "Goldwing found a video engine it will not use.\n"
                f"  {listing}\n"
                "That engine carries a library that opens locked discs. Goldwing "
                "does not ship one and will not borrow one.\n" + _way_back(refused=True)
            )
        raise RuntimeRefused(
            "Goldwing found a video engine it will not use.\n"
            f"  {listing}\n"
            "That runtime carries VideoLAN's DVD plugins, which have a CSS "
            "descrambler compiled into them. Goldwing does not ship one and "
            "will not borrow one.\n" + _way_back(refused=True)
        )
    raise LibVlcNotFound(searched)


def load_vlc() -> ModuleType:
    """Import ``python-vlc`` bound to our runtime. Idempotent."""
    global _loaded, _loaded_from
    if _loaded is not None:
        return _loaded

    runtime = find_runtime()
    # python-vlc reads both of these during its own import.
    os.environ["PYTHON_VLC_LIB_PATH"] = str(runtime.libvlc)
    os.environ["PYTHON_VLC_MODULE_PATH"] = str(runtime.plugins)
    # libvlc.dll resolves libvlccore.dll from the DLL search path, which on
    # Python 3.8+ no longer includes PATH.
    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        os.add_dll_directory(str(runtime.home))
    if sys.platform == "darwin":
        _prepare_mac(runtime)
    if _on_linux():
        _prepare_linux(runtime)
        _keep_memory_together()

    import vlc

    _loaded = vlc
    _loaded_from = runtime.home
    return vlc


def _prepare_mac(runtime: VlcRuntime) -> None:
    """What a Mac needs before ``vlc`` is imported.

    libvlc asks for its core by a relative name that only VideoLAN's own app
    resolves, so the core is loaded first, by path.

    ``VLC_PLUGIN_PATH`` is set, not suggested. libvlc loads plugins from every
    folder that variable names, on top of its own, and ``python-vlc`` leaves
    alone a value it finds there. One left over from another program would
    bring that program's DVD plugins, descrambler and all, into a runtime this
    module has just finished checking for them.
    """
    import ctypes

    os.environ["VLC_PLUGIN_PATH"] = str(runtime.plugins)
    ctypes.CDLL(str(runtime.libvlccore))


def _prepare_linux(runtime: VlcRuntime) -> None:
    """What Linux needs before ``vlc`` is imported.

    libvlc asks for its core by name, and the system's own VLC has one of the
    same name. The core finds its plugins beside itself, so with the system's
    core come the system's plugins, and with those the libraries that open
    locked discs. So ours is loaded first, by path: from then on the name is
    taken.

    ``VLC_PLUGIN_PATH`` is empty and not our folder. The core looks beside
    itself anyway, and would list every plugin twice. The other three are
    settings for a VLC, and for libraries that open Blu-rays.
    """
    import ctypes

    os.environ["VLC_PLUGIN_PATH"] = ""
    for name in ("VLC_DATA_PATH", "LIBAACS_PATH", "LIBBDPLUS_PATH"):
        os.environ.pop(name, None)
    ctypes.CDLL(str(runtime.libvlccore))
    ctypes.CDLL(str(runtime.libvlc))
    refuse_strangers(runtime.home)


def _keep_memory_together() -> None:
    """Have libvlc's threads share two stores of memory.

    Linux gives nearly every new thread a store of its own, up to eight for each
    core, and a store keeps what was once in it. libvlc starts a dozen threads
    for a film, so each disc took ten megabytes more, past a gigabyte after
    eighty. With two stores it settles at half of that or less.
    """
    import ctypes

    most_stores = -8  # M_ARENA_MAX
    set_it = getattr(ctypes.CDLL(None), "mallopt", None)
    if set_it is not None:
        set_it(most_stores, 2)


def strangers(home: Path, maps: Path = Path("/proc/self/maps")) -> list[str]:
    """Libraries in this process that it must not have, by their paths.

    Any lock-opener, and any piece of a VLC that is not from ``home``. Linux
    itself is asked, because names and folders say what should have been
    loaded, and this says what was. A lock-opener counts by any name that has
    its own in it, as long as it is there to be run and not only to be read.
    """
    # A line break in a name is written like this there, and nothing else is changed.
    inside = (os.path.realpath(home) + os.sep).replace("\n", "\\012")
    found: set[str] = set()
    # A library is there four times or more.
    for rights, name in set(_MAPPED.findall(maps.read_text(encoding="utf-8", errors="surrogateescape"))):
        path = name.removesuffix(" (deleted)")  # a file gone since
        a_library = _A_LIBRARY.search(path)
        borrowed = a_library and _OF_AN_ENGINE.search(path) and not path.startswith(inside)
        opener = opens_locks_on_linux(os.path.basename(path).lower())
        if borrowed or (opener and (a_library or "x" in rights)):
            found.add(path)
    return sorted(found)


def refuse_strangers(home: Path | None = None) -> None:
    """Raise when another VLC, or a lock-opener, has come into this process.

    Does nothing but on Linux, where a program can be given libraries it never
    asked for: through ``LD_LIBRARY_PATH``, or by a library that looks for
    another. It takes a few milliseconds, so it is asked again for each disc.
    """
    home = home or _loaded_from
    if not _on_linux() or home is None:
        return
    try:
        found = strangers(home)
    except OSError as error:
        raise RuntimeRefused(
            "Goldwing could not see which libraries it was started with, so it "
            f"will not play anything.\n  {error}"
        ) from error
    if found:
        listing = "\n  ".join(found)
        raise RuntimeRefused(
            "Something on this computer put a library into Goldwing that does not "
            f"belong to Goldwing:\n  {listing}\n"
            "Goldwing plays with its own video engine only, and never with a library "
            "that opens locked discs. If you set LD_LIBRARY_PATH or LD_PRELOAD, "
            "start Goldwing without them."
        )


def loaded_from() -> Path | None:
    """The runtime :func:`load_vlc` bound to, or ``None`` if it has not run."""
    return _loaded_from


def has_plugin(name: str) -> bool:
    """Is a VLC plugin present in the runtime we are bound to?

    The Player builds without the DVD plugins while we have no CSS-free ones,
    so it has to be able to say "this build cannot do DVDs" rather than open a
    disc and fail in a way nobody can read.

    ``name`` is the Windows file name; a Mac or Linux runtime is asked for its
    own spelling of the same plugin.
    """
    if sys.platform == "darwin" and name.endswith(".dll"):
        name = name.removesuffix(".dll") + ".dylib"
    if _on_linux() and name.endswith(".dll"):
        name = name.removesuffix(".dll") + ".so"
    try:
        runtime = find_runtime()
    except LibVlcNotFound:
        return False
    return any(runtime.plugins.rglob(name))


def libvlc_version() -> str:
    """e.g. ``3.0.24 Vetinari``. Loads the runtime if needed."""
    vlc = load_vlc()
    raw = vlc.libvlc_get_version()
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
