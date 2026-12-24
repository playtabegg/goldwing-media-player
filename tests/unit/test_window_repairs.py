"""One window, and everything that passes through it: opening, stopping, going Home, menus, albums, quitting.

These drive the window the way a person does and look at what is on screen
and what the engine was told. The repairs are on for every test here, on both
systems, and the last class turns them off to show the old way is untouched.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox, QWidget

from wti_player import repairs, strings
from wti_player.dvd.navigator import RESUME, Action
from wti_player.engine.base import EngineTitle, PlaybackState
from wti_player.engine.fake import FakeDisc, FakeEngine, simple_disc
from wti_player.inputs.actions import PlayerAction
from wti_player.optical.drives import DriveWatcher, FakeScanner, OpticalDrive
from wti_player.optical.identify import DiscKind, DiscProfile, identify
from wti_player.optical.reader import ImmediateReader
from wti_player.ui.main_window import CHROME_IDLE_MS, TICK_MS, MainWindow
from wti_player.ui.prefs import MemoryPreferences, QtPreferences
from wti_player.ui.transport import Mode

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac does this off the interface's thread")
not_on_windows = pytest.mark.skipif(sys.platform == "win32", reason="Windows does this on the interface's thread")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _repairs_on(monkeypatch):
    monkeypatch.setattr(repairs, "ON", True)


class DiscEngine(FakeEngine):
    """As deaf as libvlc: a title asked for while nothing plays is not heard,
    and a disc that is started starts from its own beginning, which is its menu."""

    def select_title(self, number: int) -> None:
        if self._state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
            super().select_title(number)

    def play(self) -> None:
        if self._state is PlaybackState.STOPPED:
            self._title = 0
        super().play()


class SlowReader(ImmediateReader):
    """Holds a read until it is let go, the way a drive does."""

    def __init__(self) -> None:
        super().__init__()
        self.slow = False
        self.waiting = None

    def read(self, path, label, done) -> None:
        if not self.slow:
            super().read(path, label, done)
            return
        self.cancelled = False
        self.waiting = lambda: done(identify(path, label=label))

    def cancel(self) -> None:
        super().cancel()
        self.waiting = None

    def finish(self) -> None:
        waiting, self.waiting = self.waiting, None
        if waiting is not None:
            waiting()


def make(engine=None, *, scanner=None, watcher=None, reader=None, prefs=None, auto_play=True) -> MainWindow:
    return MainWindow(
        engine or DiscEngine(simple_disc()),
        watcher=watcher or DriveWatcher(scanner or FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=reader or SlowReader(),
        prefs=prefs or MemoryPreferences(),
        auto_play=auto_play,
    )


@pytest.fixture
def window(qapp):
    made = make()
    yield made
    made.close()


@pytest.fixture
def menu_dvd(generated_dir) -> Path:
    path = generated_dir / "dvd_menu_disc"
    if not (path / "VIDEO_TS" / "VTS_01_0.VOB").is_file():
        pytest.skip("run: python tools/make_fixtures.py")
    return path


@pytest.fixture
def album(tmp_path) -> Path:
    disc = tmp_path / "cd"
    disc.mkdir()
    for number in (1, 2, 3):
        (disc / f"Track{number:02d}.cda").write_bytes(b"\0" * 44)
    return disc


def pump(qapp) -> None:
    for _ in range(6):
        qapp.processEvents()


def play_menu_items(window) -> list:
    menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Play")
    return [action for action in menu.actions() if not action.isSeparator()]


# -- leaving a film ------------------------------------------------------------


class TestAFilmNobodyCanSee:
    def test_a_disc_of_files_stops_the_film_before_it(self, window, feature_disc, data_disc, qapp) -> None:
        window.open_path(feature_disc)
        pump(qapp)
        assert window.engine.state is PlaybackState.PLAYING
        window.open_path(data_disc)
        assert window.stack.currentWidget() is window.browser
        assert window.engine.state is PlaybackState.STOPPED

    def test_so_does_a_game(self, window, feature_disc, game_disc) -> None:
        window.open_path(feature_disc)
        window._pending_seek_ms = 90_000
        window.open_path(game_disc)
        assert window.stack.currentWidget() is window.game
        assert window.engine.state is PlaybackState.STOPPED
        assert window._pending_seek_ms == 0

    @pytest.mark.parametrize("page", ["home", "files", "game"])
    def test_nothing_starts_it_again_from_there(
        self, window, feature_disc, data_disc, game_disc, qapp, page
    ) -> None:
        window.open_path(feature_disc)
        pump(qapp)
        if page == "home":
            window.show_welcome()
        else:
            window.open_path(data_disc if page == "files" else game_disc)
        opened, moved = len(window.engine.opened), len(window.engine.navigations)
        for action in (
            PlayerAction.PLAY_PAUSE, PlayerAction.SKIP_FORWARD, PlayerAction.SKIP_BACK,
            PlayerAction.NEXT_CHAPTER, PlayerAction.PREVIOUS_CHAPTER, PlayerAction.STOP,
            PlayerAction.TOP_MENU, PlayerAction.ACTIVATE,
        ):
            window.do(action)
        window.play_main_feature()
        pump(qapp)
        assert window.engine.state is PlaybackState.STOPPED
        assert (len(window.engine.opened), len(window.engine.navigations)) == (opened, moved)
        assert window.transport.isHidden()

    def test_the_play_menu_is_only_for_a_disc_that_plays(self, window, feature_disc, data_disc, album) -> None:
        def offered() -> set[bool]:
            return {action.isEnabled() for action in play_menu_items(window)}

        assert offered() == {False}
        window.open_path(feature_disc)
        assert offered() == {True}
        window.open_path(data_disc)
        assert offered() == {False}
        window.open_path(album)
        assert offered() == {True}
        window.show_welcome()
        assert offered() == {False}

    @on_a_mac
    def test_the_play_key_on_the_keyboard_does_not_either(self, window, feature_disc, qapp) -> None:
        window.open_path(feature_disc)
        window.show_welcome()
        window._mac._on_key("play")
        window._mac._on_key("toggle")
        assert window.engine.state is PlaybackState.STOPPED

    def test_the_last_word_about_a_film_that_was_left_changes_nothing(
        self, window, feature_disc, data_disc, qapp
    ) -> None:
        window.open_path(feature_disc)
        pump(qapp)
        window.engine.finish()  # heard of only after the next disc is up
        window.open_path(data_disc)
        window.report("Read me.")
        pump(qapp)
        assert window.banner.message() == "Read me."
        assert window.top_bar.panel_button.isHidden()


# -- albums --------------------------------------------------------------------


class TestAnAlbum:
    @pytest.fixture
    def playing(self, qapp, album):
        made = make(FakeEngine(FakeDisc()))
        made.open_path(album)
        pump(qapp)
        yield made
        made.close()

    def test_the_skip_buttons_are_still_there_once_a_track_plays(self, playing, qapp) -> None:
        assert playing.engine.state is PlaybackState.PLAYING
        playing._known_duration_ms = -1
        playing._on_tick()  # the length arriving late asks for the marks again
        assert not playing.transport._previous.isHidden()
        assert not playing.transport._next.isHidden()

    def test_a_film_after_it_has_its_own_marks(self, playing, feature_disc, qapp) -> None:
        playing.engine.disc = simple_disc()
        playing.engine.disc.chapters[0] = []
        playing.open_path(feature_disc)
        pump(qapp)
        assert playing.transport._next.isHidden()

    def _run_out(self, window, qapp) -> None:
        for _ in window.profile.titles:
            window.engine.finish()
            pump(qapp)

    def test_its_end_is_said_in_words_for_an_album(self, playing, qapp) -> None:
        self._run_out(playing, qapp)
        said = playing.banner.message()
        assert "album" in said
        assert "panel" not in said and "watch" not in said
        assert playing.top_bar.panel_button.isHidden()

    def test_and_play_starts_it_from_the_first_track(self, playing, qapp) -> None:
        self._run_out(playing, qapp)
        assert playing._track == 2
        playing.do(PlayerAction.PLAY_PAUSE)
        assert playing._track == 0
        assert playing.engine.state is PlaybackState.PLAYING

    def test_play_after_stop_is_still_the_same_track(self, playing, qapp) -> None:
        playing.do(PlayerAction.NEXT_CHAPTER)
        pump(qapp)
        playing.do(PlayerAction.STOP)
        playing.do(PlayerAction.PLAY_PAUSE)
        assert playing._track == 1

    def test_a_film_opened_after_the_end_is_a_film(self, playing, feature_disc, qapp) -> None:
        self._run_out(playing, qapp)
        playing.open_path(feature_disc)
        pump(qapp)
        playing.do(PlayerAction.STOP)
        opened = len(playing.engine.opened)
        playing.do(PlayerAction.PLAY_PAUSE)
        assert len(playing.engine.opened) == opened
        assert playing.engine.state is PlaybackState.PLAYING


# -- a Blu-ray's titles ----------------------------------------------------------


class TestATitleChosenAfterStop:
    def test_it_is_that_title_and_not_the_menu(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.play_title(1)
        pump(qapp)
        window.do(PlayerAction.STOP)
        window.play_title(1)
        pump(qapp)
        assert window.engine.current_title == 1

    def test_so_does_the_main_feature(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.do(PlayerAction.STOP)
        window.play_main_feature()
        pump(qapp)
        assert window.engine.current_title == 1

    def test_play_after_stop_plays_the_title_the_list_marks(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.play_title(1)
        pump(qapp)
        window.do(PlayerAction.STOP)
        window.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert window.engine.current_title == window._chosen_title == 1

    def test_it_is_forgotten_with_the_disc_and_by_stop(self, window, menu_disc, feature_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.do(PlayerAction.STOP)
        window.play_title(1)  # and before the disc has answered:
        window.open_path(feature_disc)
        pump(qapp)
        assert window.engine.current_title == 0
        window.do(PlayerAction.STOP)
        window.play_title(1)
        window.do(PlayerAction.STOP)
        assert window._pending_title is None


# -- a DVD's menu ----------------------------------------------------------------


class TestADvdMenu:
    @pytest.fixture
    def at_the_menu(self, window, menu_dvd, qapp):
        # One file and no titles of its own, which is all libvlc sees of a DVD.
        window.engine.disc = FakeDisc(titles=[EngineTitle(0, "The files", 6_000_000)])
        window.open_path(menu_dvd)
        pump(qapp)
        window.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert window._dvd_menu is not None
        return window

    def test_the_main_feature_is_not_played_underneath_it(self, at_the_menu, qapp) -> None:
        play_menu_items(at_the_menu)[0].trigger()
        pump(qapp)
        assert at_the_menu._dvd_menu is None
        assert at_the_menu.stack.currentWidget() is at_the_menu.player_page
        assert at_the_menu.transport.mode is Mode.PLAYBACK
        assert at_the_menu.engine.state is PlaybackState.PLAYING
        assert at_the_menu.engine.opened[-1].options[0].endswith("VTS_01_1.VOB")

    @pytest.mark.parametrize("way", ["button", "menu item", "key"])
    def test_stop_takes_it_down_whichever_stop_it_is(self, at_the_menu, qapp, way) -> None:
        if way == "button":
            at_the_menu.transport.stop.emit()
        elif way == "menu item":
            play_menu_items(at_the_menu)[2].trigger()
        else:
            at_the_menu.do(PlayerAction.STOP)
        pump(qapp)
        assert at_the_menu._dvd_menu is None
        assert at_the_menu.stack.currentWidget() is at_the_menu.player_page
        assert at_the_menu.engine.state is PlaybackState.STOPPED

    def test_play_after_that_brings_the_menu_back_with_its_buttons(self, at_the_menu, qapp) -> None:
        at_the_menu.transport.stop.emit()
        pump(qapp)
        at_the_menu.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert at_the_menu._dvd_menu is not None
        assert at_the_menu.stack.currentWidget() is at_the_menu.menu_surface

    def test_and_nothing_of_the_page_before_is_left_where_the_picture_was(self, window, menu_dvd, qapp) -> None:
        bright = QWidget()
        bright.setStyleSheet("background: rgb(250, 10, 10)")
        bright.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        window.open_path(menu_dvd)
        window.show()
        window.stack.addWidget(bright)
        window.stack.setCurrentWidget(bright)
        pump(qapp)
        window.stack.setCurrentWidget(window.player_page)
        window.do(PlayerAction.STOP)
        pump(qapp)
        middle = window.video.mapTo(window, window.video.rect().center())
        seen = window.screen().grabWindow(window.winId()).toImage()
        colour = seen.pixelColor(int(middle.x() * seen.width() / window.width()),
                                 int(middle.y() * seen.height() / window.height()))
        assert colour.red() < 60
        if sys.platform != "darwin":
            assert colour.getRgb()[:3] == (0, 0, 0)

    def test_a_menu_called_at_the_very_start_goes_back_to_the_start(self, window, menu_dvd, qapp) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        for place, sought in ((300, 0), (1000, 0), (4000, 4000)):
            window.engine._position = place
            window.do(PlayerAction.TOP_MENU)
            window.leave_dvd_menu()
            assert window._pending_seek_ms == sought
            pump(qapp)

    def test_early_in_a_title_that_begins_part_way_in_is_that_titles_start(
        self, window, menu_dvd, qapp, monkeypatch
    ) -> None:
        from wti_player.ui import main_window

        read = main_window.ifo.read

        def moved(root):
            disc = read(root)
            return dataclasses.replace(
                disc,
                titles=tuple(
                    # Not plain, so it is played the way it lies in the files.
                    dataclasses.replace(title, start_ms=600_000, sectors=(), places=())
                    for title in disc.titles
                ),
            )

        monkeypatch.setattr(main_window.ifo, "read", moved)
        window.engine.disc = FakeDisc(titles=[EngineTitle(0, "The files", 6_000_000)])
        window.open_path(menu_dvd)
        pump(qapp)
        window.engine._position = 600_300
        window.do(PlayerAction.TOP_MENU)
        window.leave_dvd_menu()
        assert window._pending_seek_ms == 600_000
        pump(qapp)
        assert window.engine.position_ms == 600_000
        # And Play after Stop is this title, and not whatever its files begin with.
        window.do(PlayerAction.STOP)
        window.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert window.engine.position_ms == 600_000

    def test_a_menu_still_being_read_does_not_come_up_after_stop(self, window, menu_dvd, qapp) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        later: list = []
        window.reader.run = lambda _label, work, done: later.append(lambda: done(work()))
        window.do(PlayerAction.TOP_MENU)
        assert window.transport.mode is Mode.READING
        window.do(PlayerAction.STOP)
        assert window.transport.mode is Mode.PLAYBACK
        later[0]()
        assert window._dvd_menu is None


# -- full screen ------------------------------------------------------------------


class TestFullScreen:
    @pytest.fixture
    def filled(self, window, feature_disc, qapp):
        window.show()
        window.open_path(feature_disc)
        pump(qapp)
        window.toggle_fullscreen()
        pump(qapp)
        assert window.isFullScreen()
        return window

    def test_the_bar_goes_away_again_after_a_long_pause(self, filled, qapp) -> None:
        filled.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        filled._chrome_timer.stop()
        filled._hide_chrome()  # three seconds into the pause, which does nothing
        assert not filled.transport.isHidden()
        filled.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert filled._chrome_timer.isActive()
        assert filled._chrome_timer.interval() == CHROME_IDLE_MS
        filled._chrome_timer.timeout.emit()
        assert filled.transport.isHidden()

    def test_a_bar_already_away_is_not_brought_back_by_a_pause(self, filled, qapp) -> None:
        filled._hide_chrome()
        filled.do(PlayerAction.PLAY_PAUSE)
        filled.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert filled.transport.isHidden()

    def test_the_panel_the_end_brought_up_goes_when_the_film_plays_again(self, filled, qapp) -> None:
        assert filled.panel.isHidden()
        filled.engine.finish()
        pump(qapp)
        assert not filled.panel.isHidden()
        filled.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert filled.panel.isHidden()
        assert filled._chrome_timer.isActive()
        filled.toggle_fullscreen()
        pump(qapp)
        assert not filled.panel.isHidden()

    def test_a_panel_somebody_asked_for_stays(self, filled, qapp) -> None:
        filled.do(PlayerAction.TOGGLE_PANEL)
        filled.do(PlayerAction.PLAY_PAUSE)
        filled.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert not filled.panel.isHidden()


# -- a disc with a lock on it, and one that breaks off -------------------------------


class Says(ImmediateReader):
    """Answers every disc with the profile it was given for it."""

    def __init__(self, **profiles) -> None:
        super().__init__()
        self.profiles = profiles

    def read(self, path, label, done) -> None:
        done(self.profiles.get(path.name) or identify(path, label=label))


def locked(root: Path, protection: str) -> DiscProfile:
    kind = DiscKind.DVD_VIDEO if protection == "css" else DiscKind.BLU_RAY
    return DiscProfile(kind=kind, root=root, protection=protection, refuses=True, problem="Locked.")


class TestALockedDisc:
    @pytest.fixture
    def boxes(self, monkeypatch):
        """Every message shown, what happens while each is up, and which button ends it."""
        made = SimpleNamespace(shown=[], meanwhile=lambda: None, press="")

        def exec_(box) -> int:
            made.shown.append((box.text(), box.informativeText()))
            box._pressed = next((b for b in box.buttons() if b.text() == made.press), None)
            made.meanwhile()
            return 0

        monkeypatch.setattr(QMessageBox, "exec", exec_)
        monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box._pressed)
        return made

    def test_a_scrambled_dvd_is_refused_in_words(self, qapp, tmp_path, boxes) -> None:
        window = make(reader=Says(film=locked(tmp_path / "film", "css")))
        try:
            window.open_path(tmp_path / "film")
            assert boxes.shown == [(f"<b>{strings.PROTECTED_DVD_TITLE}</b>", strings.PROTECTED_DVD)]
            assert window.stack.currentWidget() is window.welcome
            assert window.engine.opened == []
            assert window.banner.isHidden()
        finally:
            window.close()

    @pytest.mark.parametrize("protection", ["aacs", "css"])
    def test_a_disc_opened_behind_the_message_plays_on(
        self, qapp, tmp_path, boxes, feature_disc, protection
    ) -> None:
        window = make(reader=Says(film=locked(tmp_path / "film", protection)))
        boxes.meanwhile = lambda: (window.open_path(feature_disc), pump(qapp))
        try:
            window.open_path(tmp_path / "film")
            pump(qapp)
            assert window.stack.currentWidget() is window.player_page
            assert window.engine.state is PlaybackState.PLAYING
        finally:
            window.close()

    def test_so_it_does_when_the_engine_was_the_one_to_find_the_lock(
        self, window, dvd_disc, feature_disc, qapp, boxes
    ) -> None:
        window.engine.disc = FakeDisc(open_error="No.")

        def another() -> None:
            window.engine.disc = simple_disc()
            window.open_path(feature_disc)

        boxes.meanwhile = another
        window.open_path(dvd_disc)
        pump(qapp)
        assert boxes.shown == [(f"<b>{strings.PROTECTED_DVD_TITLE}</b>", strings.PROTECTED_DVD)]
        assert window.profile is not None and window.profile.root == feature_disc
        assert window.engine.state is PlaybackState.PLAYING

    def _in_a_drive(self, boxes, meanwhile=lambda _scanner, _window: None):
        root = Path("E:\\")
        scanner = FakeScanner([OpticalDrive(mount="E:\\", has_media=True, label="FILM")])
        reader = Says()
        reader.read = lambda path, _label, done: done(locked(path, "aacs"))
        window = make(scanner=scanner, reader=reader, auto_play=False)
        boxes.press = strings.EJECT
        boxes.meanwhile = lambda: meanwhile(scanner, window)
        window.open_path(root)
        return scanner, window

    def test_eject_still_lets_that_disc_out(self, qapp, boxes) -> None:
        scanner, window = self._in_a_drive(boxes)
        try:
            assert scanner.scan()[0].has_media is False
            assert window.banner.message() == strings.EJECTED
            assert window.stack.currentWidget() is window.welcome
        finally:
            window.close()

    def test_and_leaves_the_next_one_alone(self, qapp, boxes) -> None:
        def swapped(scanner, window) -> None:
            scanner.insert("E:\\", label="ANOTHER")
            window.poll_drives()

        scanner, window = self._in_a_drive(boxes, swapped)
        try:
            assert scanner.scan()[0].has_media is True
        finally:
            window.close()


class TestADvdThatBreaksOff:
    """libvlc says "ended" for the end of a film and for a sector nobody can read."""

    @pytest.fixture
    def long_film(self, window, menu_dvd, qapp):
        window.open_path(menu_dvd)
        pump(qapp)
        window._dvd_title = dataclasses.replace(window._dvd_title, duration_ms=5_400_000, start_ms=600_000)
        return window

    def _ends_at(self, window, qapp, played_ms: int) -> None:
        window.engine._position = window._dvd_title.start_ms + played_ms
        window.engine._set_state(PlaybackState.ENDED)
        pump(qapp)

    def test_long_before_its_end_the_disc_could_not_be_read(self, long_film, qapp) -> None:
        self._ends_at(long_film, qapp, 40_000)
        assert long_film.banner.message() == strings.CANNOT_READ_DISC
        assert long_film._dvd_menu is None
        assert long_film.stack.currentWidget() is long_film.player_page

    def test_at_its_end_the_menu_comes_back(self, long_film, qapp) -> None:
        self._ends_at(long_film, qapp, 5_300_000)
        assert long_film._dvd_menu is not None

    def test_a_disc_whose_clock_starts_again_half_way_is_not_blamed(self, long_film, qapp) -> None:
        for _ in range(3_000_000 // TICK_MS):
            long_film._watched_ms += TICK_MS
        self._ends_at(long_film, qapp, 40_000)
        assert long_film._dvd_menu is not None

    def test_the_time_it_has_run_is_counted_while_it_runs(self, long_film) -> None:
        long_film._watched_ms = 0
        long_film._on_tick()
        long_film.engine.pause()
        long_film._on_tick()
        assert long_film._watched_ms == TICK_MS

    def test_a_short_title_may_end_when_it_likes(self, long_film, qapp) -> None:
        long_film._dvd_title = dataclasses.replace(long_film._dvd_title, duration_ms=60_000)
        self._ends_at(long_film, qapp, 1_000)
        assert long_film._dvd_menu is not None

    def test_the_menu_running_out_is_not_a_disc_that_broke_off(self, long_film, qapp) -> None:
        long_film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        said: list[str] = []
        long_film.report = lambda message, **_kw: said.append(message)
        long_film.engine._set_state(PlaybackState.ENDED)
        pump(qapp)
        assert strings.CANNOT_READ_DISC not in said
        assert long_film._dvd_menu is not None


class TestABluRayThatRunsOut:
    @pytest.fixture
    def ends(self, window, menu_disc, qapp):
        window.open_path(menu_disc)
        pump(qapp)
        window.play_title(1)
        pump(qapp)

        def ends(*, at: int, of: int, watched: int = 0) -> str:
            window._known_duration_ms, window._watched_ms = of, watched
            window.engine._position = at
            window.engine._set_state(PlaybackState.ENDED)
            pump(qapp)
            return window.banner.message()

        return ends

    @pytest.mark.parametrize("at", [7_200_000, 7_196_000, 7_150_000])
    def test_near_enough_to_its_end_it_has_ended(self, ends, at) -> None:
        assert ends(at=at, of=7_200_000) == strings.TITLE_ENDED

    @pytest.mark.parametrize("at", [40_000, 5_400_000])
    def test_well_before_it_the_disc_could_not_be_read(self, ends, at) -> None:
        assert ends(at=at, of=7_200_000, watched=7_200_000) == strings.CANNOT_READ_DISC

    def test_a_clock_that_never_moved_is_not_believed(self, ends) -> None:
        assert ends(at=0, of=7_200_000, watched=7_190_000) == strings.TITLE_ENDED

    def test_a_short_title_may_end_when_it_likes(self, ends) -> None:
        assert ends(at=1000, of=60_000) == strings.TITLE_ENDED

    def test_what_was_watched_before_does_not_count(self, window, ends) -> None:
        window._watched_ms = 7_200_000
        window.play_title(1)
        assert window._watched_ms == 0

    def test_nor_does_what_was_watched_on_the_last_disc(self, window, ends, feature_disc, qapp) -> None:
        window._watched_ms = 7_200_000
        window.open_path(feature_disc)
        pump(qapp)
        assert window.profile.root == feature_disc
        assert ends(at=0, of=7_200_000, watched=window._watched_ms) == strings.CANNOT_READ_DISC


# -- changing one's mind --------------------------------------------------------------


class TestGoingBackToTheFilm:
    def test_the_other_disc_does_not_open_after_all(self, window, menu_disc, feature_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.play_title(1)
        window.reader.slow = True
        window.open_path(feature_disc)
        assert window.transport.mode is Mode.READING
        window.open_path(menu_disc)
        window.reader.finish()
        pump(qapp)
        assert window.profile.root == menu_disc
        assert window.engine.state is PlaybackState.PLAYING
        assert window.transport.mode is Mode.PLAYBACK
        assert window._chosen_title == 1, "the film still knows which title it is"

    @pytest.mark.parametrize("inside", ["BDMV", None])
    def test_the_folder_inside_the_disc_is_the_same_disc(self, window, menu_disc, qapp, inside) -> None:
        picked = menu_disc / inside if inside else menu_disc
        window.open_path(picked)
        pump(qapp)
        opened = len(window.engine.opened)
        window.open_path(picked)
        pump(qapp)
        assert len(window.engine.opened) == opened, "the film goes on where it is"

    def test_a_dvds_menu_still_knows_which_film_to_go_back_to(self, window, menu_dvd, feature_disc, qapp) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        window.reader.slow = True
        window.open_path(feature_disc)
        window.open_path(menu_dvd)
        window.do(PlayerAction.TOP_MENU)
        window.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert window.engine.state is PlaybackState.PLAYING

    def test_a_disc_nobody_took_back_still_opens(self, window, menu_disc, feature_disc, qapp) -> None:
        window.open_path(menu_disc)
        window.reader.slow = True
        window.open_path(feature_disc)
        window.reader.finish()
        assert window.profile.root == feature_disc
        assert window._chosen_title is None


# -- what the last disc may not leave behind ------------------------------------------------


class TestTheNextDiscWhileItIsRead:
    def test_a_menu_that_came_up_meanwhile_goes_with_its_disc(
        self, window, menu_dvd, feature_disc, qapp
    ) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        assert window.show_dvd_menu()
        pump(qapp)
        assert window._dvd_menu is not None
        # As it stood when the reading began, with the menu up over it.
        window.reader.slow = True
        up = window._dvd_menu
        window.open_path(feature_disc)
        window._dvd_menu = up
        window.reader.finish()
        pump(qapp)
        assert window.profile.root == feature_disc
        assert window._dvd_menu is None
        assert window.stack.currentWidget() is window.player_page
        window.do(PlayerAction.TOP_MENU)
        assert window.engine.state is PlaybackState.PLAYING

    @pytest.mark.parametrize("how", ["the film ends", "the menu key"])
    def test_none_comes_up_while_another_disc_is_read(self, window, menu_dvd, feature_disc, qapp, how) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        window.play_title(window.profile.main_feature)
        pump(qapp)
        window.reader.slow = True
        window.open_path(feature_disc)
        if how == "the film ends":
            window.engine.finish()
        else:
            window.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert window._dvd_menu is None
        assert window.transport.mode is Mode.READING, "the bar still says that a disc is being read"
        window.reader.finish()
        pump(qapp)
        assert window.profile.root == feature_disc
        assert window._dvd_menu is None
        assert window.engine.state is PlaybackState.PLAYING
        assert window.transport.mode is not Mode.READING

    def test_taking_the_last_disc_out_does_not_throw_the_next_one_away(
        self, window, menu_disc, feature_disc, qapp
    ) -> None:
        drive = OpticalDrive(mount=str(menu_disc), description="Drive", has_media=True, label="FILM")
        window._apply_drive_scan([drive])
        window.open_path(menu_disc)
        pump(qapp)
        window.reader.slow = True
        window.open_path(feature_disc)
        window._apply_drive_scan([dataclasses.replace(drive, has_media=False, label="")])
        assert window.engine.state is PlaybackState.STOPPED
        assert window.transport.mode is Mode.READING
        window.reader.finish()
        pump(qapp)
        assert window.profile.root == feature_disc
        assert window.engine.state is PlaybackState.PLAYING

    def test_taking_out_the_disc_that_is_being_read_does(self, window, menu_disc, qapp) -> None:
        drive = OpticalDrive(mount=str(menu_disc), description="Drive", has_media=True, label="FILM")
        window._apply_drive_scan([drive])
        window.open_path(menu_disc)
        pump(qapp)
        window.stop()
        window.reader.slow = True
        window.open_path(menu_disc)
        window._apply_drive_scan([dataclasses.replace(drive, has_media=False, label="")])
        assert window.stack.currentWidget() is window.welcome


class TestADvdWithNothingToPlay:
    @pytest.fixture
    def hollow(self, menu_dvd, tmp_path) -> Path:
        """A copy that stopped early: the tables are there and the film is not."""
        copy = tmp_path / "hollow"
        shutil.copytree(menu_dvd, copy)
        for vob in copy.rglob("VTS_*_[1-9].VOB"):
            vob.unlink()
        return copy

    def test_the_last_film_does_not_play_on_under_its_name(self, window, feature_disc, hollow, qapp) -> None:
        window.open_path(feature_disc)
        pump(qapp)
        window.open_path(hollow)
        pump(qapp)
        assert window.profile.root == hollow
        assert not window.engine.state.is_active
        # Nor does Play start it, which is the last thing the engine had.
        opened = len(window.engine.opened)
        window.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert not window.engine.state.is_active
        assert len(window.engine.opened) == opened

    def test_a_title_that_will_not_start_is_not_the_one_the_list_marks(
        self, window, menu_dvd, qapp, monkeypatch
    ) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        film = window.profile.main_feature
        window.play_title(film)
        pump(qapp)
        assert not window.play_title(99)
        assert not window.engine.state.is_active
        assert window._chosen_title == film
        assert window.titles._playing == film
        window.do(PlayerAction.PLAY_PAUSE)
        assert window.engine.state is PlaybackState.PLAYING


class TestAfterTheEndOfADvd:
    @pytest.fixture
    def film(self, window, menu_dvd, qapp):
        window.open_path(menu_dvd)
        pump(qapp)
        window.play_title(window.profile.main_feature)
        pump(qapp)
        return window

    def test_a_menu_that_goes_round_is_not_the_end_of_the_film(self, film, qapp) -> None:
        film.engine._position = 5000
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert film._dvd_menu is not None
        for _ in range(2):
            film.engine.finish()
            pump(qapp)
        assert film._dvd_menu is not None
        film.leave_dvd_menu()
        assert film.engine.state is PlaybackState.PLAYING
        assert film._pending_seek_ms == 5000 or film.engine.position_ms == 5000

    def test_a_menu_that_goes_round_keeps_the_button_that_was_lit(self, film, qapp, monkeypatch) -> None:
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        session = film._dvd_menu
        film.do(PlayerAction.DOWN)
        lit = session.menu.navigator.selected
        opened = len(film.engine.opened)
        said: list[str] = []
        monkeypatch.setattr(film, "report", lambda message, **_kw: said.append(message))
        session._began -= 10
        film.engine.finish()
        pump(qapp)
        assert film._dvd_menu is session
        assert session.menu.navigator.selected == lit != 1
        assert film.engine.opened[opened:] == [film.engine.opened[opened - 1]], "the same video again"
        assert film.engine.state is PlaybackState.PLAYING
        assert said == []

    def test_a_menu_that_is_one_picture_is_left_on_the_screen(self, film, qapp) -> None:
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        opened = len(film.engine.opened)
        film.engine.finish()
        pump(qapp)
        assert len(film.engine.opened) == opened, "not started over and over"
        assert film.stack.currentWidget() is film.menu_surface

    def test_a_button_that_means_go_on_plays_the_film_from_its_start(self, film, qapp) -> None:
        film._watched_ms = film.engine._position = film.engine.duration_ms
        film.engine.finish()
        pump(qapp)
        assert film._film_over and film._dvd_menu is not None
        film._carry_out(Action(kind=RESUME))
        pump(qapp)
        assert film._dvd_menu is None and not film._film_over
        assert film.engine.state is PlaybackState.PLAYING
        assert film.engine.position_ms == film._dvd_title.start_ms

    @pytest.mark.parametrize("press", [PlayerAction.PLAY_PAUSE, PlayerAction.TOP_MENU])
    def test_a_menu_that_goes_on_by_itself_does_not_start_the_film_for_ever(self, film, qapp, press) -> None:
        run = film.reader.run

        def read(name, work, done):
            # The button is pressed already when the menu arrives.
            asks = Action(kind=RESUME)
            return run(name, lambda: dataclasses.replace(work(), entry_action=asks), done)

        film.reader.run = read
        opened = len(film.engine.opened)
        film._watched_ms = film.engine._position = film.engine.duration_ms
        film.engine.finish()
        pump(qapp)
        assert len(film.engine.opened) <= opened + 1, "the menu, and not the film"
        assert film._dvd_menu is None
        assert not film.engine.state.is_active

        # Whoever then presses something sees the film, once for each press.
        for _ in range(2):
            film.do(press)
            pump(qapp)
            assert film._dvd_menu is None and not film._film_over
            assert film.engine.state is PlaybackState.PLAYING
            assert film.engine.position_ms == film._dvd_title.start_ms
            film._watched_ms = film.engine._position = film.engine.duration_ms
            film.engine.finish()
            pump(qapp)
            assert film._dvd_menu is None
            assert not film.engine.state.is_active

    @pytest.mark.parametrize("begun", [False, True])
    def test_menu_pressed_twice_does_not_lose_the_place(self, film, qapp, monkeypatch, begun) -> None:
        film.engine._position = 5000
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        # Back to the film, which has not begun yet when Menu is pressed again.
        monkeypatch.setattr(film.engine, "play", lambda: None)
        film.do(PlayerAction.TOP_MENU)
        film.engine._position = 0
        assert film._pending_seek_ms == 5000
        sought: list[int] = []
        monkeypatch.setattr(film.engine, "seek", sought.append)
        if begun:
            film.engine._set_state(PlaybackState.PLAYING)
            pump(qapp)
            assert sought == [5000]
            film.engine._position = 5000
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        film.engine._set_state(PlaybackState.PLAYING)
        pump(qapp)
        assert film._dvd_menu is not None
        assert film._resume_ms == 5000
        assert sought == ([5000] if begun else []), "the menu's own video is not sent to the film's place"
        assert film._pending_seek_ms == 0
        film.leave_dvd_menu()
        assert film._pending_seek_ms == 5000

    @pytest.mark.parametrize("stopped_first", [False, True])
    def test_a_film_started_again_can_be_gone_back_to(self, film, qapp, stopped_first) -> None:
        # Play while the menu is still being read, which takes a drive seconds.
        run, film.reader.run = film.reader.run, lambda *_args: None
        film._watched_ms = film.engine._position = film.engine.duration_ms
        film.engine.finish()
        pump(qapp)
        assert film._film_over and film._dvd_menu is None
        if stopped_first:
            film.do(PlayerAction.STOP)
        film.do(PlayerAction.PLAY_PAUSE)
        assert film.engine.state is PlaybackState.PLAYING
        film.reader.run = run
        film.engine._position = 5000
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        film.leave_dvd_menu()
        assert film.engine.state is PlaybackState.PLAYING

    def test_leaving_the_menu_does_not_play_the_last_moment_again(self, window, menu_dvd, qapp) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        window.play_title(window.profile.main_feature)
        pump(qapp)
        window._watched_ms = window.engine.duration_ms
        window.engine._position = window.engine.duration_ms - 100
        window.engine.finish()
        pump(qapp)
        assert window._dvd_menu is not None
        opened = len(window.engine.opened)
        window.leave_dvd_menu()
        pump(qapp)
        assert window._dvd_menu is None
        assert not window.engine.state.is_active
        assert len(window.engine.opened) == opened
        # Play brings the menu back, and a film started from there is a film again.
        window.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert window._dvd_menu is not None
        window.play_title(window.profile.main_feature)
        assert not window._film_over


class TestABluRayThatHasNotAnsweredYet:
    """The files number a disc's titles one way and the engine another."""

    @pytest.fixture
    def opening(self, window, menu_disc, qapp, monkeypatch):
        window.open_path(menu_disc)
        window.engine._state = PlaybackState.OPENING
        window._engines_list = False
        names = window.engine.titles()
        answers: list[list[EngineTitle]] = [[]]
        monkeypatch.setattr(window.engine, "titles", lambda: list(answers[0]))
        monkeypatch.setattr(
            window.engine, "main_feature_title", lambda: 2 if answers[0] else None, raising=False
        )
        chosen: list[int] = []
        monkeypatch.setattr(window.engine, "select_title", chosen.append)

        def plays() -> None:
            answers[0] = names
            window.engine._set_state(PlaybackState.PLAYING)
            pump(qapp)

        return SimpleNamespace(chosen=chosen, plays=plays, names=names)

    @pytest.fixture
    def longer(self, window, opening):
        """The engine lists a title more than the files do, and the disc does not say which plays what."""
        window.profile = dataclasses.replace(window.profile, plays=())
        opening.names.append(EngineTitle(3, "Title 3", 1000))
        return opening

    @pytest.fixture
    def twins(self, window):
        """Two titles in the files and two in the engine, whose longest it does not know yet."""
        first = window.profile.titles[0]
        extra = dataclasses.replace(first, number=1, is_menu=False)
        film = dataclasses.replace(first, number=2, is_menu=False)
        window.profile = dataclasses.replace(window.profile, titles=(extra, film), main_feature=2)
        return [
            EngineTitle(0, "Top Menu", 0, is_menu=True),
            EngineTitle(4, "Title 4", 0),
            EngineTitle(5, "Title 5", 0),
        ]

    @pytest.mark.parametrize(("asked", "played"), [(1, 4), (2, 5), (None, 5)])
    def test_a_disc_with_an_extra_before_its_film_plays_the_row_that_was_pressed(
        self, window, opening, twins, monkeypatch, qapp, asked, played
    ) -> None:
        names: list[EngineTitle] = []
        monkeypatch.setattr(window.engine, "titles", lambda: names)
        monkeypatch.setattr(window.engine, "main_feature_title", lambda: 4 if names else None)
        if asked is None:
            window.play_main_feature()
        else:
            window.play_title(asked)
        names[:] = twins
        window.engine._set_state(PlaybackState.PLAYING)
        pump(qapp)
        assert opening.chosen == [played]
        assert window._chosen_title == played

    @pytest.fixture
    def shuffled(self, window, opening, monkeypatch):
        """Three titles that play the files' third, first and second list, as a disc may."""
        first = window.profile.titles[0]
        rows = tuple(dataclasses.replace(first, number=n, is_menu=False) for n in range(3))
        window.profile = dataclasses.replace(
            window.profile, titles=rows, main_feature=2, plays=(2, 0, 1)
        )
        opening.names[:] = [
            EngineTitle(0, "Top Menu", 0, is_menu=True),
            *(EngineTitle(n, f"Title {n}", 0) for n in (1, 2, 3)),
        ]
        # Which is the longest the engine only learns by playing them.
        monkeypatch.setattr(window.engine, "main_feature_title", lambda: 3 if window.engine.titles() else None)
        return opening

    def test_what_was_watched_of_its_menu_is_not_of_the_film(self, window, opening) -> None:
        window.play_title(1)
        window._watched_ms = 60_000
        opening.plays()
        assert opening.chosen == [1]
        assert window._watched_ms < 60_000

    @pytest.fixture
    def logo_first(self, window, opening, monkeypatch):
        """One title that plays a logo and then the film, and a First Play that is marked as a film."""
        first = window.profile.titles[0]
        rows = tuple(dataclasses.replace(first, number=n, is_menu=False) for n in range(2))
        window.profile = dataclasses.replace(window.profile, titles=rows, main_feature=1, plays=(None,))
        opening.names[:] = [
            EngineTitle(0, "Top Menu", 0, is_menu=True),
            EngineTitle(1, "Title 1", 0),
            EngineTitle(2, "First Play", 5_000),
        ]
        # The only title whose length the engine knows, because it has just played.
        monkeypatch.setattr(window.engine, "main_feature_title", lambda: 2 if window.engine.titles() else None)
        return opening

    @pytest.mark.parametrize("known", [0, 130_000])
    def test_first_play_is_not_the_main_film(self, window, logo_first, monkeypatch, known) -> None:
        logo_first.names[1] = EngineTitle(1, "Title 1", known)
        marked: list[int | None] = []
        monkeypatch.setattr(window.titles, "show_engine_titles", lambda _titles, feature: marked.append(feature))
        window.play_main_feature()
        logo_first.plays()
        assert logo_first.chosen == [1]
        window.play_main_feature()
        assert logo_first.chosen[-1] == 1
        assert set(marked) == {1}

    @pytest.mark.parametrize(("plays", "played"), [((None, 1), 2), ((None, None), 3)])
    def test_a_disc_with_nothing_marked_to_watch_still_plays(self, window, logo_first, plays, played) -> None:
        window.profile = dataclasses.replace(window.profile, plays=plays)
        logo_first.names[1:] = [
            EngineTitle(1, "Title 1", 0, is_interactive=True),
            EngineTitle(2, "Title 2", 0, is_interactive=True),
            EngineTitle(3, "First Play", 5_000),
        ]
        window.engine.main_feature_title = lambda: 3 if window.engine.titles() else None
        window.play_main_feature()
        logo_first.plays()
        assert logo_first.chosen == [played]

    @pytest.mark.parametrize(("asked", "played"), [(0, 2), (1, 3), (2, 1), (None, 1)])
    def test_the_disc_itself_says_which_title_plays_which_row(self, window, shuffled, asked, played) -> None:
        if asked is None:
            window.play_main_feature()
        else:
            window.play_title(asked)
        shuffled.plays()
        assert shuffled.chosen == [played]
        assert window._chosen_title == played

    def test_the_list_marks_the_disc_s_own_main_film(self, window, shuffled, monkeypatch) -> None:
        marked: list[int | None] = []
        monkeypatch.setattr(window.titles, "show_engine_titles", lambda _titles, feature: marked.append(feature))
        shuffled.plays()
        assert marked and set(marked) == {1}
        window.play_main_feature()
        assert shuffled.chosen[-1] == 1

    def test_the_list_keeps_the_lengths_the_files_gave_it(self, window, shuffled, monkeypatch) -> None:
        rows = tuple(
            dataclasses.replace(title, duration_ms=(title.number + 1) * 60_000, chapters=title.number)
            for title in window.profile.titles
        )
        window.profile = dataclasses.replace(window.profile, titles=rows)
        shown: list[list[EngineTitle]] = []
        monkeypatch.setattr(window.titles, "show_engine_titles", lambda titles, _feature: shown.append(titles))
        shuffled.names[3] = EngineTitle(3, "Title 3", 95_000, chapters=7)
        shuffled.plays()
        # Title 3 has played, so the engine knows better than the files.
        assert [(t.number, t.duration_ms, t.chapters) for t in shown[-1]] == [
            (0, 0, 0), (1, 180_000, 2), (2, 60_000, 0), (3, 95_000, 7),
        ]

    @pytest.mark.parametrize(
        ("plays", "lengths"),
        [
            ((1, 1, 0), [120_000, 120_000, 60_000]),  # The film, the film with a commentary, an extra.
            ((None, None, None), [0, 0, 0]),  # Worked out as it runs: nobody knows yet.
            ((2, None, 7), [180_000, 0, 0]),
            ((), [0, 0, 0]),
        ],
    )
    def test_a_length_comes_from_what_the_title_says_it_plays(
        self, window, shuffled, plays, lengths
    ) -> None:
        rows = tuple(
            # A film with a pop-up menu looks like a menu to the files.
            dataclasses.replace(title, duration_ms=(title.number + 1) * 60_000, is_menu=title.number == 2)
            for title in window.profile.titles
        )
        window.profile = dataclasses.replace(window.profile, titles=rows, plays=plays)
        shuffled.plays()
        shown = window._with_their_lengths(window.engine.titles())
        assert [title.duration_ms for title in shown] == [0, *lengths]

    def test_a_row_no_title_plays_is_not_swapped_for_another(self, window, shuffled) -> None:
        window.profile = dataclasses.replace(window.profile, plays=(2, 0, 0))
        window.play_title(1)
        shuffled.plays()
        assert shuffled.chosen == []

    def test_an_engine_with_no_menu_counts_the_files(self, window, shuffled) -> None:
        # Then its list is not the disc's own, and what that says is no help.
        shuffled.names[:] = [EngineTitle(n, f"Title {n}", 0) for n in (0, 1, 2)]
        window.play_title(1)
        shuffled.plays()
        assert shuffled.chosen == [1]

    def test_the_last_row_pressed_is_the_one_that_plays(self, window, opening) -> None:
        window.play_main_feature()
        window._engines_list = True
        window.play_title(1)
        opening.plays()
        assert opening.chosen[-1] == 1
        assert window._chosen_title == 1

    def test_the_feature_is_the_engines_feature(self, window, longer) -> None:
        feature = window.profile.main_feature
        assert feature is not None and feature != 2, "the two numbers must differ for this to say anything"
        window.play_title(feature)
        assert longer.chosen == []
        longer.plays()
        assert longer.chosen == [2]
        assert window._chosen_title == 2

    def test_so_it_is_from_the_play_menu(self, window, longer) -> None:
        window.play_main_feature()
        longer.plays()
        assert longer.chosen == [2]

    def test_a_title_with_no_match_leaves_the_disc_to_start_as_it_likes(self, window, opening) -> None:
        window.play_title(99)
        opening.plays()
        assert opening.chosen == []

    def test_stop_forgets_it(self, window, opening) -> None:
        window.play_main_feature()
        window.stop()
        opening.plays()
        assert opening.chosen == []


class TestABluRayThatGoesFromItsMenuToItsFilm:
    def test_the_bar_goes_with_it(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.stop()
        window.play_title(0)
        pump(qapp)
        assert window.transport.mode is Mode.MENU
        window.engine._title = 1  # By itself: no event says so.
        for _ in range(1000 // TICK_MS):
            window._on_tick()
        assert window.transport.mode is Mode.PLAYBACK

    def test_a_film_the_engine_calls_the_menu_keeps_its_timeline(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.play_title(1)
        pump(qapp)
        assert window.transport.mode is Mode.PLAYBACK
        window.engine._title = 0  # The menu came up, and the film was chosen from it.
        for _ in range(3000 // TICK_MS):
            window._on_tick()
        assert window.transport.mode is Mode.PLAYBACK


class TestTheRunningClock:
    def test_its_digits_stay_where_they_are(self, qapp) -> None:
        from wti_player.ui import theme
        from wti_player.ui.transport import ClockLabel

        assert theme.load_fonts().complete
        clock = ClockLabel("")
        places = []
        for text in ("1:11:11", "4:44:44", "0:00:08"):
            clock.setText(text)
            places.append(clock._places())
        assert places[0] == places[1] == places[2]
        assert places[0][0] > places[0][1], "the colon needs less room"
        assert clock.sizeHint().width() < 60

    def test_they_stay_on_the_screen_too(self, qapp) -> None:
        # The oldest Qt a Mac build has cannot ask the typeface for this.
        from wti_player.ui import theme
        from wti_player.ui.transport import ClockLabel

        assert theme.load_fonts().complete
        seen = []
        for text in ("1:11:18", "4:44:48"):
            clock = ClockLabel(text)
            clock.resize(clock.sizeHint())
            picture = clock.grab().toImage()
            # Whole dots only: one more has the edge of the digit before it.
            wide = int(clock._places()[-1] * picture.devicePixelRatio())
            seen.append(picture.copy(picture.width() - wide, 0, wide, picture.height()))
        assert seen[0] == seen[1]

    def test_it_is_still_words_to_somebody_who_listens(self, window) -> None:
        window.transport.set_position(65_000, 600_000)
        assert window.transport._elapsed.text() == "1:05"
        assert window.transport._remaining.text() == "-8:55"


class TestSmallThings:
    def test_a_disc_whose_name_is_one_long_word_keeps_its_running_times_in_sight(
        self, window, menu_dvd, tmp_path, qapp
    ) -> None:
        disc = tmp_path / "LIGHTHOUSE_KEEPERS_CHRONICLE_OF_THE_NORTH_D1"
        shutil.copytree(menu_dvd, disc)
        window.resize(1280, 760)
        window.show()
        window.open_path(disc)
        pump(qapp)
        rows, panel = window.titles._list, window.titles
        right = rows.mapTo(panel, rows.rect().topRight()).x()
        assert right <= panel.width()

    def test_esc_closes_the_message_about_a_locked_disc(self, window, monkeypatch) -> None:
        monkeypatch.setattr(QMessageBox, "exec", lambda _box: 0)
        window.explain("A lock", "The reason.", offer_eject=True)
        box = window._last_explain
        assert box.escapeButton() is box.button(QMessageBox.StandardButton.Ok)

    def test_an_album_has_no_disc_menu_to_offer(self, window, menu_disc, album, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.open_path(album)
        pump(qapp)
        assert not window.transport._menu.isEnabled()

    def test_the_full_screen_button_is_called_what_it_does(self, window) -> None:
        for on, name in ((True, strings.LEAVE_FULL_SCREEN), (False, strings.FULL_SCREEN)):
            window.transport.set_fullscreen(on)
            assert window.transport._full.accessibleName() == name


# -- the drive ---------------------------------------------------------------------------


class TestADiscThatWasThereFirst:
    MOUNT = "/Volumes/ALBUM"

    def _drive(self, **what) -> OpticalDrive:
        return OpticalDrive(**{"mount": "", "device": "drive-1", **what})

    def _window(self, monkeypatch, first: OpticalDrive):
        """A window whose first look at the drives has not come back yet."""
        scanner = FakeScanner([first])
        monkeypatch.setattr(MainWindow, "poll_drives", lambda _self: None)
        window = make(scanner=scanner)
        monkeypatch.undo()
        monkeypatch.setattr(repairs, "ON", True)
        return scanner, window

    def test_it_does_not_push_in_front_of_the_film_goldwing_was_opened_with(
        self, qapp, monkeypatch, feature_disc
    ) -> None:
        _scanner, window = self._window(monkeypatch, self._drive(mount=self.MOUNT, has_media=True, label="ALBUM"))
        try:
            window.open_path(feature_disc)
            window.poll_drives()
            assert window.profile.root == feature_disc
            assert [drive.label for drive in window.watcher.drives] == ["ALBUM"]
        finally:
            window.close()

    def test_nor_when_it_took_a_few_looks_to_be_ready(self, qapp, monkeypatch, feature_disc) -> None:
        scanner, window = self._window(monkeypatch, self._drive(settling=True))
        try:
            window.open_path(feature_disc)
            window.poll_drives()
            window.poll_drives()
            scanner._drives = [self._drive(mount=self.MOUNT, has_media=True)]
            window.poll_drives()
            assert window.profile.root == feature_disc
        finally:
            window.close()

    def test_with_nothing_else_asked_for_it_plays(self, qapp, monkeypatch) -> None:
        opened: list[Path] = []
        _scanner, window = self._window(monkeypatch, self._drive(mount=self.MOUNT, has_media=True))
        try:
            monkeypatch.setattr(window, "open_path", lambda path, **_kw: opened.append(path))
            window.poll_drives()
            assert opened == [Path(self.MOUNT)]
        finally:
            window.close()

    def test_a_disc_put_in_later_still_opens(self, qapp, monkeypatch, feature_disc) -> None:
        scanner, window = self._window(monkeypatch, OpticalDrive(mount="E:\\", has_media=True, label="OLD"))
        opened: list[Path] = []
        try:
            window.open_path(feature_disc)
            window.poll_drives()
            monkeypatch.setattr(window, "open_path", lambda path, **_kw: opened.append(path))
            scanner.eject("E:\\")
            window.poll_drives()
            scanner.insert("E:\\", label="NEW")
            window.poll_drives()
            assert opened == [Path("E:\\")]
        finally:
            window.close()


# -- the volume ----------------------------------------------------------------------------


@pytest.mark.parametrize("made", [MemoryPreferences, QtPreferences])
def test_unmute_after_quitting_muted_is_as_loud_as_before(qapp, made) -> None:
    prefs = made()
    first = make(prefs=prefs)
    first._set_volume(20)
    first.toggle_mute()
    first.close()
    second = make(prefs=prefs)
    try:
        assert second.engine.volume == 0
        second.toggle_mute()
        assert second.engine.volume == 20
    finally:
        second.close()


# -- quitting ----------------------------------------------------------------------------------

#: A whole program: a window, a drive that takes its time, and somebody who
#: quits in the middle. What matters is how the process ends.
QUITTING = """
import sys, time
from types import SimpleNamespace
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
from wti_player import repairs
repairs.ON = True
from wti_player.engine.fake import FakeEngine, simple_disc
from wti_player.optical.drives import DriveWatcher, FakeScanner, OpticalDrive
from wti_player.optical.identify import DiscKind, DiscProfile
from wti_player.optical.reader import ImmediateReader
from wti_player.ui.main_window import MainWindow
from wti_player.ui.prefs import MemoryPreferences

SLOW, TAKES = sys.argv[1], float(sys.argv[2])

class Drive(DriveWatcher):
    slow = True
    def scan(self):
        if SLOW == "scan":
            time.sleep(TAKES)
        return [OpticalDrive(mount="/Volumes/FILM", has_media=True, label="FILM")]
    def eject(self, mount):
        print("asked", flush=True)
        time.sleep(TAKES)
        return True

def main():
    application = QApplication(sys.argv[:1])
    window = MainWindow(
        FakeEngine(simple_disc()), watcher=Drive(FakeScanner([])), auto_play=False,
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=ImmediateReader(), prefs=MemoryPreferences(),
    )
    window.show()
    def leave():
        print("leaving", time.time(), flush=True)
        window.close()
    def eject():
        window.watcher.apply(window.watcher.scan())
        window.profile = DiscProfile(kind=DiscKind.DVD_VIDEO, root=window.watcher.drives[0].root)
        window.eject()
    if SLOW == "eject":
        QTimer.singleShot(200, eject)
    QTimer.singleShot(500, leave)
    return application.exec()

sys.exit(main())
"""


class TestQuittingInTheMiddle:
    @pytest.mark.parametrize("takes", ["1.5", "60"])
    @pytest.mark.parametrize("slow", ["scan", pytest.param("eject", marks=not_on_windows)])
    def test_a_slow_drive_neither_crashes_it_nor_holds_it_up(self, tmp_path, slow, takes) -> None:
        script = tmp_path / "quitting.py"
        script.write_text(textwrap.dedent(QUITTING), encoding="utf-8")
        ended = subprocess.run(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
             f"sys.argv = ['quitting', {slow!r}, {takes!r}]; exec(open({str(script)!r}).read())"],
            capture_output=True, text=True, timeout=50, check=False,
        )
        assert ended.returncode == 0, ended.stderr
        assert "Error" not in ended.stderr and "Traceback" not in ended.stderr
        assert "leaving" in ended.stdout
        assert ("asked" in ended.stdout) == (slow == "eject")
        left_at = float(ended.stdout.split("leaving", 1)[1].split()[0])
        assert time.time() - left_at < 20

    @not_on_windows
    def test_a_copy_cut_short_leaves_nothing_behind(self, qapp, window, tmp_path, monkeypatch) -> None:
        from wti_player.optical import mac_game

        begun = threading.Event()
        cleaned = threading.Event()

        def slow_copy(_archive, _folder, stop):
            begun.set()
            while not stop():
                time.sleep(0.01)
            time.sleep(0.2)
            cleaned.set()
            raise mac_game.CopyStopped("stopped")

        monkeypatch.setattr(mac_game, "copy_off_the_disc", slow_copy)
        monkeypatch.setattr(window, "_on_mac_game_copied", lambda _target: pytest.fail("the window has gone"))
        window._copy_mac_game(tmp_path / "game.zip")
        assert begun.wait(5)
        window.close()
        assert cleaned.is_set()
        pump(qapp)


# -- with the repairs off --------------------------------------------------------------------------


class TestTheOldWay:
    """What 1.0.3 did, for as long as Windows is still to be tried with the repairs on."""

    @pytest.fixture(autouse=True)
    def _off(self, monkeypatch, _repairs_on):
        monkeypatch.setattr(repairs, "ON", False)

    @pytest.fixture
    def window(self, qapp, _off):
        made = make()
        yield made
        made.close()

    def test_opening_files_leaves_the_film_and_play_starts_it_from_home(
        self, window, feature_disc, data_disc
    ) -> None:
        window.open_path(feature_disc)
        window.open_path(data_disc)
        assert window.engine.state is PlaybackState.PLAYING
        window.show_welcome()
        window.do(PlayerAction.PLAY_PAUSE)
        assert window.engine.state is PlaybackState.PLAYING
        assert all(action.isEnabled() for action in play_menu_items(window))

    def test_an_album(self, qapp, album) -> None:
        window = make(FakeEngine(FakeDisc()))
        try:
            window.open_path(album)
            pump(qapp)
            assert window.transport._next.isHidden()
            for _ in range(3):
                window.engine.finish()
                pump(qapp)
            assert window.banner.message() == strings.TITLE_ENDED
            window.do(PlayerAction.PLAY_PAUSE)
            assert window._track == 2
        finally:
            window.close()

    def test_a_title_after_stop(self, window, menu_disc, qapp) -> None:
        window.open_path(menu_disc)
        pump(qapp)
        window.do(PlayerAction.STOP)
        window.play_title(1)
        pump(qapp)
        assert window.engine.current_title == 0

    def test_a_dvds_menu(self, window, menu_dvd, qapp) -> None:
        window.open_path(menu_dvd)
        pump(qapp)
        window.engine._position = 300
        window.do(PlayerAction.TOP_MENU)
        window.leave_dvd_menu()
        assert window._pending_seek_ms == 300
        window.do(PlayerAction.TOP_MENU)
        window.transport.stop.emit()
        assert window._dvd_menu is not None
        window.play_main_feature()
        assert window._dvd_menu is not None

    def test_a_dvd_that_breaks_off(self, window, dvd_disc, qapp) -> None:
        window.open_path(dvd_disc)
        pump(qapp)
        window._dvd_title = dataclasses.replace(window._dvd_title, duration_ms=5_400_000)
        window.engine._set_state(PlaybackState.ENDED)
        pump(qapp)
        assert window.banner.message() == strings.TITLE_ENDED

    def test_full_screen(self, window, feature_disc, qapp) -> None:
        window.show()
        window.open_path(feature_disc)
        pump(qapp)
        window.toggle_fullscreen()
        pump(qapp)
        window.engine.finish()
        pump(qapp)
        window._chrome_timer.stop()
        window.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        assert not window.panel.isHidden()
        assert not window._chrome_timer.isActive()

    def test_going_back_to_the_film(self, window, menu_disc, feature_disc) -> None:
        window.open_path(menu_disc)
        window.reader.slow = True
        window.open_path(feature_disc)
        assert window._chosen_title is None and not window._playing_started
        window.open_path(menu_disc)
        window.reader.finish()
        assert window.profile.root == feature_disc

    def test_a_locked_disc_goes_home_after_the_message(self, qapp, tmp_path, monkeypatch) -> None:
        window = make(reader=Says(film=locked(tmp_path / "film", "aacs")))
        pages: list = []
        monkeypatch.setattr(window, "explain", lambda *_a, offer_eject: pages.append((window.profile, offer_eject)))
        try:
            window.open_path(tmp_path / "film")
            assert pages[0][0] is not None and pages[0][1] is True
            assert window.stack.currentWidget() is window.welcome
        finally:
            window.close()

    def test_the_volume(self, qapp) -> None:
        prefs = MemoryPreferences()
        prefs.set_volume(0)
        prefs.set_volume_before_mute(20)
        window = make(prefs=prefs)
        window.toggle_mute()
        assert window.engine.volume == 100
        window.close()
        assert prefs.volume_before_mute() == 20

    def test_a_disc_that_was_there_first_opens(self, qapp, monkeypatch, feature_disc) -> None:
        scanner = FakeScanner([])
        window = make(scanner=scanner)
        try:
            window._there_at_start = {"E:\\"}
            window.open_path(feature_disc)
            opened: list[Path] = []
            monkeypatch.setattr(window, "open_path", lambda path, **_kw: opened.append(path))
            scanner.add(OpticalDrive(mount="E:\\", has_media=True))
            window.poll_drives()
            assert opened == [Path("E:\\")]
        finally:
            window.close()

    def test_a_scan_is_still_one_of_qts_own_jobs(self, qapp, monkeypatch) -> None:
        from PyQt6.QtCore import QThreadPool

        window = make()
        try:
            monkeypatch.setattr(DriveWatcher, "slow", True)
            monkeypatch.setattr(window._errands, "run", lambda *_a, **_kw: pytest.fail("not on this road"))
            window.poll_drives()
            QThreadPool.globalInstance().waitForDone(5000)
            pump(qapp)
            assert window._scanning_drives is False
        finally:
            window.close()
