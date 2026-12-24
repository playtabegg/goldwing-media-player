"""The finished AppImage, started the way a person starts it.

These want the AppImage, in ``dist/linux`` or where GOLDWING_APPIMAGE says, and
an X11 screen:

    sudo apt install xvfb xdotool strace
    xvfb-run -a python -m pytest tests/integration/test_linux_package.py
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tools import build_linux, linux_parts
from wti_player.version import APP_NAME

ROOT = Path(__file__).resolve().parents[2]
IMAGE = Path(os.environ.get("GOLDWING_APPIMAGE") or ROOT / "dist" / "linux" / linux_parts.APPIMAGE)
SYSTEM = Path("/usr/lib/x86_64-linux-gnu")
#: Where an open AppImage lies, as a pattern. It goes by TMPDIR like everybody.
MOUNTED = re.escape(tempfile.gettempdir()) + r"/\.mount_\w+"

pytestmark = [
    pytest.mark.engine,
    pytest.mark.media,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="an AppImage is a program for Linux"),
    pytest.mark.skipif(not IMAGE.is_file(), reason="no AppImage. Run: sudo tools/linux/build_app.sh WORK DOWNLOADS"),
    pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs an X11 screen, run it with xvfb-run"),
    pytest.mark.skipif(not shutil.which("xdotool"), reason="needs xdotool, run: sudo apt install xdotool"),
]


class Said(ctypes.Structure):
    """A message from one X11 program to another, as Xlib writes it."""

    _fields_ = (
        ("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
        ("room", ctypes.c_long * 12),
    )


def close(window: int) -> None:
    """What a desktop does when somebody presses the cross. Nothing else here can: Xvfb has no desktop."""
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int)
    x.XSendEvent.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p)
    x.XCloseDisplay.argtypes = (ctypes.c_void_p,)
    display = x.XOpenDisplay(None)
    message = Said(type=33, window=window, message_type=x.XInternAtom(display, b"WM_PROTOCOLS", 0), format=32)
    message.data[0] = x.XInternAtom(display, b"WM_DELETE_WINDOW", 0)
    x.XSendEvent(display, window, 0, 0, ctypes.byref(message))
    x.XCloseDisplay(display)


class Goldwing:
    """One start of the AppImage, in a home of its own."""

    def __init__(self, home: Path, *said: str, before: tuple[str, ...] = (), start: Path = IMAGE, **settings: str) -> None:
        home.mkdir(exist_ok=True)
        self.before = self.windows()
        # The other tests draw nowhere. This is a person's start.
        given = {name: value for name, value in os.environ.items() if not name.startswith(("QT_", "PYTEST_"))}
        self.process = subprocess.Popen(
            [*before, str(start.resolve()), *said], env={**given, "HOME": str(home), **settings},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.window = 0

    @staticmethod
    def windows() -> set[int]:
        found = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", APP_NAME.split()[0]],
                               capture_output=True, text=True, check=False).stdout
        return {int(number) for number in found.split()}

    def show(self) -> int:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and self.process.poll() is None:
            new = self.windows() - self.before
            if new:
                self.window = min(new)
                return self.window
            time.sleep(0.1)
        raise AssertionError(f"no window, and the program says {self.process.poll()}")

    def ours(self) -> list[Path]:
        """Every process of this start, by its folder in /proc."""
        group = str(os.getpgid(self.process.pid))
        return [folder for folder in Path("/proc").glob("[0-9]*") if self._group(folder) == group]

    @staticmethod
    def _group(folder: Path) -> str:
        try:
            return (folder / "stat").read_text().rpartition(")")[2].split()[2]
        except (OSError, IndexError):
            return ""

    def loaded(self) -> set[str]:
        """Every library that is in it."""
        found: set[str] = set()
        for folder in self.ours():
            try:
                found.update(re.findall(r"(/\S+\.so[.\d]*)$", (folder / "maps").read_text(), re.MULTILINE))
            except OSError:
                continue
        return found

    def close(self) -> int:
        close(self.window)
        return self.process.wait(30)


@pytest.fixture(scope="module", autouse=True)
def one_that_stays() -> Iterator[None]:
    """On a desktop there is always a program on the screen, and here it is this one.

    Xvfb begins anew whenever the last one leaves, and refuses whoever comes at that
    moment. Goldwing then says, and rightly, that there is no X11.
    """
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XCloseDisplay.argtypes = (ctypes.c_void_p,)
    stays = x.XOpenDisplay(None)
    assert stays, "no screen"
    yield
    x.XCloseDisplay(stays)


@pytest.fixture
def start(tmp_path) -> Iterator[object]:
    started: list[Goldwing] = []

    def begin(*said: str, **how) -> Goldwing:
        started.append(Goldwing(tmp_path / "home", *said, **how))
        return started[-1]

    yield begin
    for one in started:
        if one.process.poll() is None:
            for folder in one.ours():
                os.kill(int(folder.name), 9)
            one.process.wait(10)


@pytest.fixture(scope="module")
def unpacked(tmp_path_factory) -> Path:
    where = tmp_path_factory.mktemp("unpacked")
    subprocess.run([str(IMAGE.resolve()), "--appimage-extract"], cwd=where, check=True, stdout=subprocess.DEVNULL)
    return where / "squashfs-root"


def opened_images() -> set[str]:
    """The folders of the AppImages that are open. One that was killed leaves its folder there for good."""
    return set(re.findall(rf" ({MOUNTED}) ", Path("/proc/mounts").read_text()))


def disc(generated_dir: Path, name: str) -> str:
    if not (generated_dir / name).exists():
        pytest.skip("run: python tools/make_fixtures.py")
    return str(generated_dir / name)


@pytest.mark.parametrize("name", ["", "bd_feature", "bd_menu", "dvd_menu_disc", "game_disc"])
def test_it_opens_and_closes_and_leaves_nothing_behind(start, generated_dir, name) -> None:
    before = opened_images()
    goldwing = start(*([disc(generated_dir, name)] if name else []))
    goldwing.show()
    assert opened_images() - before, "this looks in the wrong place"
    time.sleep(2)
    assert goldwing.close() == 0
    # The runtime takes its folder away once nobody is in it.
    deadline = time.monotonic() + 10
    while opened_images() - before and time.monotonic() < deadline:
        time.sleep(0.2)
    assert opened_images() <= before


def test_it_opens_where_there_is_no_fuse(start) -> None:
    goldwing = start("--appimage-extract-and-run")
    goldwing.show()
    assert goldwing.close() == 0


def test_the_window_has_the_name_the_desktop_entry_gives(start) -> None:
    window = start().show()
    said = subprocess.run(["xprop", "-id", str(window), "WM_CLASS"], capture_output=True, text=True, check=True).stdout
    [named] = re.findall(r"^StartupWMClass=(.*)$", build_linux.desktop_entry(), re.MULTILINE)
    assert said.strip().endswith(f'"{named}"')


def test_the_desktops_lists_call_it_goldwing(start, generated_dir) -> None:
    """The list of programs that run, and the one of programs that make a sound."""
    goldwing = start(disc(generated_dir, "bd_feature"))
    goldwing.show()
    names = {(folder / "comm").read_text().strip() for folder in goldwing.ours()}
    assert "Goldwing" in names and "AppRun" not in names, names
    if not shutil.which("pactl") or subprocess.run(["pactl", "info"], capture_output=True, check=False).returncode:
        pytest.skip("needs a sound server and pactl for the rest, run: sudo apt install pulseaudio-utils")
    deadline, said = time.monotonic() + 15, ""
    while "Goldwing" not in said and time.monotonic() < deadline:
        time.sleep(0.5)
        said = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, check=True).stdout
    assert f'application.name = "{APP_NAME}"' in said
    assert f'application.icon_name = "{build_linux.DESKTOP_FILE}"' in said
    assert "VLC" not in said.replace("libVLC", ""), said


def test_nothing_of_the_engine_is_looked_for_twice(start, unpacked, tmp_path) -> None:
    """The list of plugins fits, so a start opens the few it needs and not all."""
    if not shutil.which("strace"):
        pytest.skip("needs strace, run: sudo apt install strace")
    trace = tmp_path / "trace"
    # Unpacked, because the AppImage's own way to open itself does not work under strace.
    goldwing = start(before=("strace", "-f", "-qq", "-e", "trace=open,openat", "-o", str(trace)), start=unpacked / "AppRun")
    goldwing.show()
    time.sleep(2)
    assert goldwing.close() == 0
    lines = [line for line in trace.read_text(errors="replace").splitlines() if "ENOENT" not in line]
    opened = {found for line in lines for found in re.findall(r"lib\w+_plugin\.so", line)}
    assert any("plugins.dat" in line for line in lines)
    # A disc in this computer's drive is opened at once, and brings a few more.
    assert len(opened) < 212 // 3, sorted(opened)


def test_another_vlc_on_this_computer_lends_it_nothing(start, generated_dir, tmp_path) -> None:
    if not (SYSTEM / "vlc/plugins/access/libdvdread_plugin.so").is_file():
        pytest.skip("needs the distribution's full VLC, run: sudo apt install vlc")
    goldwing = start(
        disc(generated_dir, "bd_feature"),
        LD_LIBRARY_PATH=f"{SYSTEM / 'vlc'}:{SYSTEM}", VLC_PLUGIN_PATH=str(SYSTEM / "vlc" / "plugins"),
        LIBAACS_PATH="libaacs", LIBBDPLUS_PATH="libbdplus",
    )
    goldwing.show()
    time.sleep(4)
    libraries = goldwing.loaded()
    engine = {path for path in libraries if re.search(r"libvlc|_plugin\.so|bluray", path)}
    assert any("libavcodec_plugin" in path for path in engine), "no film was playing"
    assert all(re.match(rf"{MOUNTED}/usr/lib/goldwing/_internal/vlc/", path) for path in engine)
    assert not [path for path in libraries if re.search("dvdcss|dvdread|dvdnav|aacs|bdplus|mmbd", path, re.IGNORECASE)]
    assert goldwing.close() == 0


def test_what_is_opened_from_it_gets_the_persons_own_settings(start, tmp_path) -> None:
    """Help > Open the licences. A stand-in for xdg-open writes down what it was given."""
    given = tmp_path / "given"
    tools = tmp_path / "bin"
    tools.mkdir()
    stand_in = tools / "xdg-open"
    stand_in.write_text(f'#!/bin/sh\n{{ echo "asked: $1"; /usr/bin/env; }} > "{given}.part"\nmv "{given}.part" "{given}"\n')
    stand_in.chmod(0o755)
    goldwing = start(PATH=f"{tools}:{os.environ['PATH']}", LD_LIBRARY_PATH="/opt/theirs", A_PERSONS_OWN="yes")
    window = str(goldwing.show())
    time.sleep(1)
    subprocess.run(["xdotool", "windowfocus", "--sync", window, "key", "alt+h"], check=True)
    time.sleep(0.5)
    # Up from the first line is the last one, about Goldwing. The licences are above it.
    subprocess.run(["xdotool", "key", "--delay", "200", "Up", "Up", "Return"], check=True)
    deadline = time.monotonic() + 15
    while not given.is_file() and time.monotonic() < deadline:
        time.sleep(0.2)
    asked, *lines = given.read_text().splitlines()
    assert re.search(r"/\.mount_\w+/usr/lib/goldwing/_internal/licences$", asked)
    settings = dict(line.partition("=")[::2] for line in lines)
    assert settings["LD_LIBRARY_PATH"] == "/opt/theirs" and settings["A_PERSONS_OWN"] == "yes"
    assert settings["PATH"] == f"{tools}:{os.environ['PATH']}"
    assert not {"APPDIR", "APPIMAGE", "ARGV0", "OWD", "LD_LIBRARY_PATH_ORIG", "VLC_PLUGIN_PATH", "PYTHON_VLC_LIB_PATH",
                "PYTHON_VLC_MODULE_PATH"} & settings.keys()
    assert not [name for name, value in settings.items() if ".mount_" in value or name.startswith(("_PYI", "QT_"))]
    assert goldwing.close() == 0
