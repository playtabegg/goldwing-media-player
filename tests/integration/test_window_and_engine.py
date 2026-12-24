"""The real window with the real engine, going from one thing to the next.

Opening, stopping, going Home, menus, albums and full screen all pass through
the same few methods, and libvlc answers in its own time from its own
threads. A fake engine cannot show what one of them does to the next.
"""

from __future__ import annotations

import dataclasses
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QMessageBox

from tests.rest import rest
from tools.make_fixtures import PAGE_COLOURS
from wti_player import repairs, strings
from wti_player.engine.base import PlaybackState
from wti_player.inputs.actions import PlayerAction
from wti_player.optical import reader as disc_reader
from wti_player.optical.drives import DriveWatcher, FakeScanner
from wti_player.optical.identify import DiscKind, DiscProfile
from wti_player.ui.main_window import MainWindow
from wti_player.ui.prefs import MemoryPreferences
from wti_player.ui.transport import Mode

pytestmark = [pytest.mark.engine, pytest.mark.media]


class Sitting:
    """A person at the window."""

    def __init__(self, app, window: MainWindow) -> None:
        self.app, self.window, self.engine = app, window, window.engine
        self.heard: list[PlaybackState] = []
        window.engine.add_listener(lambda event: self.heard.append(event.state))

    def wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            rest(0.02)

    def until(self, done, seconds: float = 25.0) -> None:
        deadline = time.monotonic() + seconds
        while not done():
            assert time.monotonic() < deadline, (
                f"waited too long: {self.engine.state} at {self.engine.position_ms}, "
                f"{self.window.transport.mode}, {self.window.banner.message()!r}"
            )
            self.wait(0.05)

    def running(self) -> bool:
        return self.engine.state is PlaybackState.PLAYING and self.engine.position_ms > 0

    def open(self, path: Path) -> None:
        self.window.open_path(path)
        self.until(lambda: self.window.profile is not None and self.window.profile.root == path)

    @property
    def page(self):
        return self.window.stack.currentWidget()


@pytest.fixture
def sitting(qapp, libvlc, hidden_surface, monkeypatch):
    from wti_player.engine.vlc_engine import VlcEngine

    monkeypatch.setattr(repairs, "ON", True)
    window = MainWindow(
        VlcEngine(hardware_decoding=False, extra_args=["--aout=dummy"]),
        watcher=DriveWatcher(FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        prefs=MemoryPreferences(),
        auto_play=False,
    )
    monkeypatch.setattr(window.video, "native_handle", lambda: hidden_surface)
    window.show()
    yield Sitting(qapp, window)
    window.close()


@pytest.fixture
def menu_dvd(generated_dir) -> Path:
    path = generated_dir / "dvd_menu_disc"
    if not (path / "VIDEO_TS" / "VTS_01_0.VOB").is_file():
        pytest.skip("run: python tools/make_fixtures.py")
    return path


@pytest.fixture
def album(tmp_path) -> Path:
    """The files of an album: three tracks of three seconds each."""
    root = tmp_path / "album"
    root.mkdir()
    (root / "album.cue").write_text('FILE "01.wav" WAVE\n  TRACK 01 AUDIO\n', encoding="utf-8")
    for number in (1, 2, 3):
        with wave.open(str(root / f"{number:02d}.wav"), "wb") as track:
            track.setnchannels(2)
            track.setsampwidth(2)
            track.setframerate(44100)
            track.writeframes(b"\0" * 4 * 132300)
    return root


def test_a_menu_called_in_the_first_moments_does_not_end_the_film(sitting, menu_dvd) -> None:
    sitting.open(menu_dvd)
    sitting.until(sitting.running)
    for place in (100, 200, 300, 200):
        sitting.window.do(PlayerAction.TOP_MENU)
        sitting.until(lambda: sitting.window._dvd_menu is not None and sitting.running())
        sitting.window._resume_ms = place
        sitting.heard.clear()
        sitting.window.leave_dvd_menu()
        sitting.until(sitting.running)
        sitting.wait(2.0)
        assert PlaybackState.ENDED not in sitting.heard
        assert sitting.window._dvd_menu is None


def test_through_the_pages_of_a_dvds_menu(sitting, pages_dvd) -> None:
    """Each page has a color of its own behind it, so what is on the screen can be told.

    A menu after a film used to be black, and every page used to be the first.
    """
    window = sitting.window

    def shown() -> str:
        """The page whose color is up in the corner, or nothing for black."""
        surface = window.menu_surface
        left, top, width, _height = surface._video_rect()
        colour = surface.grab().toImage().pixelColor(left + width - 20, top + 20)
        seen = (colour.red(), colour.green(), colour.blue())
        if sum(seen) < 60:
            return "nothing"

        def off(name: str) -> int:
            wanted = bytes.fromhex(PAGE_COLOURS[name][0][2:])
            return sum(abs(one - other) for one, other in zip(seen, wanted, strict=True))

        return min(PAGE_COLOURS, key=off)

    def arrives(name: str, lit: int) -> None:
        sitting.until(lambda: window._dvd_menu is not None and shown() == name)
        sitting.until(lambda: window.menu_surface.navigator is window._dvd_menu.menu.navigator)
        assert window._dvd_menu.menu.navigator.selected == lit

    def choose(button: int) -> None:
        while (now := window._dvd_menu.menu.navigator.selected) != button:
            window.do(PlayerAction.DOWN if now < button else PlayerAction.UP)
        window.do(PlayerAction.ACTIVATE)

    sitting.open(pages_dvd)
    sitting.until(sitting.running)
    window.do(PlayerAction.TOP_MENU)
    arrives("root", 1)
    choose(2)
    arrives("chapters", 1)
    choose(4)
    arrives("root", 2)
    choose(3)
    arrives("on", 2)
    choose(1)
    arrives("off", 1)
    choose(3)
    arrives("root", 3)

    # The film, to its end, and its menu again.
    choose(1)
    sitting.until(lambda: window._dvd_menu is None and sitting.running())
    arrives("root", 1)

    # Both clips in a row, and the menu.
    choose(4)
    sitting.until(lambda: window._dvd_menu is None and window._dvd_title.number == 2)
    sitting.until(lambda: window._dvd_title.number == 3 and sitting.running())
    arrives("root", 4)

    # A scene, and buttons over a picture that goes round.
    choose(5)
    sitting.until(lambda: shown() == "scene")
    assert not window._dvd_menu.menu.navigator.active
    arrives("clips", 1)
    window.do(PlayerAction.DOWN)
    sitting.wait(2.5)
    arrives("clips", 2)


def test_a_long_sitting(sitting, menu_disc, data_disc, dvd_disc, game_disc, menu_dvd, album, tmp_path, monkeypatch) -> None:
    window, engine = sitting.window, sitting.engine

    # A Blu-ray. Its film, whichever way it is started again.
    sitting.open(menu_disc)
    sitting.until(lambda: engine.state is PlaybackState.PLAYING and bool(engine.titles()))
    feature = engine.main_feature_title()
    window.play_title(feature)
    sitting.until(lambda: engine.current_title == feature and sitting.running())
    for again in (
        lambda: window.play_title(feature),
        window.play_main_feature,
        lambda: window.do(PlayerAction.PLAY_PAUSE),
    ):
        window.transport.stop.emit()
        sitting.wait(0.5)
        assert engine.state is PlaybackState.STOPPED
        again()
        sitting.until(lambda: engine.current_title == feature and sitting.running())

    # Files. The film is not left running behind them, and Play is not for them.
    sitting.open(data_disc)
    assert sitting.page is window.browser
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.wait(1.0)
    assert engine.state is PlaybackState.STOPPED

    # An album, to its end and round again.
    sitting.open(album)
    sitting.until(sitting.running)
    assert not window.transport._next.isHidden()
    window.do(PlayerAction.NEXT_CHAPTER)
    sitting.until(lambda: window._album_over)
    assert window.banner.message() == strings.ALBUM_ENDED
    assert window.top_bar.panel_button.isHidden()
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(lambda: window._track == 0 and sitting.running())
    assert not window.transport._next.isHidden()

    # A DVD: its menu, Stop there, Play, and its film out of the Play menu.
    sitting.open(menu_dvd)
    sitting.until(sitting.running)
    window.do(PlayerAction.TOP_MENU)
    sitting.until(lambda: window._dvd_menu is not None and sitting.running())
    window.transport.stop.emit()
    sitting.wait(0.5)
    assert (sitting.page, engine.state) == (window.player_page, PlaybackState.STOPPED)
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(lambda: window._dvd_menu is not None and sitting.running())
    assert sitting.page is window.menu_surface
    window.play_main_feature()
    sitting.until(lambda: sitting.running() and engine.duration_ms > 9000)
    assert (sitting.page, window.transport.mode) == (window.player_page, Mode.PLAYBACK)

    # The wrong disc, and back to the film before the disc has been read.
    window.open_path(dvd_disc)
    window.open_path(menu_dvd)
    sitting.wait(2.0)
    assert window.profile.root == menu_dvd
    assert sitting.running()

    # Full screen: a long pause, the end, and once more.
    sitting.open(dvd_disc)
    sitting.until(sitting.running)
    window.toggle_fullscreen()
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(lambda: engine.state is PlaybackState.PAUSED)
    sitting.wait(3.3)
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(lambda: window.transport.isHidden(), 10)
    engine.seek(8500)
    sitting.until(lambda: not window.panel.isHidden())
    assert window.banner.message() == strings.TITLE_ENDED
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(sitting.running)
    assert window.panel.isHidden()

    # The same film, on a disc that says it is ten minutes long.
    window._dvd_title = dataclasses.replace(window._dvd_title, duration_ms=600_000)
    engine.seek(8500)
    sitting.until(lambda: window.banner.message() == strings.CANNOT_READ_DISC and not window.banner.isHidden())
    window.toggle_fullscreen()

    # A game. Then a locked disc, with another one opened behind the message.
    window.do(PlayerAction.PLAY_PAUSE)
    sitting.until(sitting.running)
    sitting.open(game_disc)
    assert sitting.page is window.game
    sitting.wait(0.5)
    assert engine.state is PlaybackState.STOPPED

    real = disc_reader.identify_here
    monkeypatch.setattr(
        disc_reader, "identify_here",
        lambda path, label="": DiscProfile(
            kind=DiscKind.DVD_VIDEO, root=path, protection="css", refuses=True
        ) if path.name == "locked" else real(path, label),
    )
    said: list[str] = []

    def exec_(box) -> int:
        said.append(box.informativeText())
        sitting.open(menu_disc)
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    window.open_path(tmp_path / "locked")
    sitting.until(lambda: bool(said))
    assert said == [strings.PROTECTED_DVD]
    sitting.until(lambda: engine.state is PlaybackState.PLAYING)
    assert sitting.page is window.player_page

    # Home, where no key starts any of it again.
    window.show_welcome()
    window.do(PlayerAction.PLAY_PAUSE)
    window.play_main_feature()
    sitting.wait(1.0)
    assert (sitting.page, engine.state) == (window.welcome, PlaybackState.STOPPED)
    assert window.transport.isHidden()
    assert PlaybackState.ERROR not in sitting.heard

    # And quitting with a film on.
    sitting.open(dvd_disc)
    sitting.until(sitting.running)
