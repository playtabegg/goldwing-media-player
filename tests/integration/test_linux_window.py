"""Goldwing's own window on a real X11 screen, and a hand on the mouse.

The other tests give libvlc a window of theirs. This one starts a program with
the window a person gets, and moves the pointer the way a mouse does: through
the X server. It asks what no stand-in can answer, which of the two gets a
click over the film, Goldwing or libvlc. Both have to.

    sudo apt install xvfb xdotool
    xvfb-run -a python -m pytest tests/integration
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wti_player.ui import x11

ROOT = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.engine,
    pytest.mark.media,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="X11 is Linux's own"),
]

PROGRAM = """
import json, subprocess, sys, time
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from wti_player.ui import x11

app = QApplication([sys.argv[0], *x11.platform()])

from wti_player.engine.base import PlaybackState
from wti_player.engine.vlc_engine import VlcEngine
from wti_player.optical.drives import DriveWatcher, FakeScanner
from wti_player.ui.main_window import MainWindow
from wti_player.ui.prefs import MemoryPreferences

window = MainWindow(
    VlcEngine(hardware_decoding=False, extra_args=["--aout=dummy"]),
    watcher=DriveWatcher(FakeScanner([])),
    gamepad=SimpleNamespace(available=False, read=lambda: None),
    prefs=MemoryPreferences(),
    auto_play=False,
)
window.resize(1100, 700)
window.move(20, 20)
window.show()
engine, found = window.engine, {"platform": app.platformName()}

def until(done, seconds=30):
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    return bool(done())

def on_the_picture(x, y):
    # The sample menu is 1280 wide and 720 high, as large as it fits.
    video = window.video
    share = min(video.width() / 1280, video.height() / 720)
    place = video.mapToGlobal(QPoint(
        int((video.width() - 1280 * share) / 2 + x * share),
        int((video.height() - 720 * share) / 2 + y * share),
    ))
    return str(place.x()), str(place.y())

def hand(*does):
    subprocess.run(["xdotool", *map(str, does)], check=True)

menu, film = Path(sys.argv[1]), Path(sys.argv[2])
window.open_path(menu)
found["menu"] = until(lambda: engine.state is PlaybackState.PLAYING and bool(engine.titles()))
until(lambda: False, 3)
# The second button of the two, and the first is the one that is lit.
hand("mousemove", *on_the_picture(500, 520))
until(lambda: False, 1)
hand("click", 1)
found["film"] = until(lambda: engine.current_title == 1 and engine.duration_ms > 10_000, 15)
found["at"] = engine.position_ms
until(lambda: engine.position_ms >= 3_000, 2)
found["then"] = engine.position_ms

window.open_path(film)
until(lambda: engine.state is PlaybackState.PLAYING and window.profile.root == film)
until(lambda: engine.position_ms > 0)
hand("mousemove", *on_the_picture(640, 360))
hand("click", "--repeat", 2, "--delay", 60, 1)
found["full"] = until(window.isFullScreen, 5)
found["bar goes"] = until(window.transport.isHidden, 8)
hand("mousemove", *on_the_picture(400, 300))
found["bar comes"] = until(lambda: not window.transport.isHidden(), 3)
hand("key", "space")
found["paused"] = until(lambda: engine.state is PlaybackState.PAUSED, 5)
hand("click", "--repeat", 2, "--delay", 60, 1)
found["and back"] = until(lambda: not window.isFullScreen(), 5)
window.close()
print(json.dumps(found))
"""


@pytest.fixture(scope="module")
def screen() -> None:
    if not x11.answers():
        pytest.skip("needs an X11 screen, run: xvfb-run -a python -m pytest")
    if not shutil.which("xdotool"):
        pytest.skip("needs a hand on the mouse, run: sudo apt install xdotool")


@pytest.mark.parametrize("asked", ["", "wayland"])
def test_the_pointer_works_the_menu_and_the_window(screen, libvlc, menu_disc, feature_disc, asked) -> None:
    environment = {name: value for name, value in os.environ.items() if name != "QT_QPA_PLATFORM"}
    if asked:  # as a Wayland desktop may, of every program
        environment["QT_QPA_PLATFORM"] = asked
    done = subprocess.run(
        [sys.executable, "-c", PROGRAM, str(menu_disc), str(feature_disc)],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=180, check=False,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    found = json.loads(done.stdout.splitlines()[-1])
    at, then = found.pop("at"), found.pop("then")
    assert found == {
        "platform": "xcb", "menu": True, "film": True, "full": True, "bar goes": True,
        "bar comes": True, "paused": True, "and back": True,
    }
    assert then >= 3_000, f"chapter two is at four seconds, and the film was at {at}"
