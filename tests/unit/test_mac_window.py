"""The window as a Mac's window: menus, full screen, the play keys, a controller, Finder.

Apple's frameworks are stood in for by small fakes, so what is tried here is
what Goldwing says to them and does with the answer. The few tests that ask
the real ones need a Mac and say so.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent

from wti_player import app as player_app
from wti_player import strings
from wti_player.engine.base import EngineEvent, PlaybackState, Track
from wti_player.engine.fake import FakeEngine, simple_disc
from wti_player.inputs import gamepad as pad
from wti_player.inputs.actions import PlayerAction
from wti_player.inputs.mac_gamepad import MacPads
from wti_player.optical.drives import DriveWatcher, FakeScanner
from wti_player.optical.reader import ImmediateReader
from wti_player.ui import mac
from wti_player.ui.main_window import MainWindow, licences_folder
from wti_player.ui.prefs import MemoryPreferences
from wti_player.ui.transport import Mode, TransportBar

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="the window as a Mac runs it")


@pytest.fixture
def window(qapp):
    made = MainWindow(
        FakeEngine(simple_disc()),
        watcher=DriveWatcher(FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=ImmediateReader(),
        auto_play=False,
    )
    yield made
    made.close()


def an_audio_cd(folder: Path) -> Path:
    """An audio CD the way a Mac shows one: a folder of sound files."""
    disc = folder / "Audio CD"
    disc.mkdir()
    for number in (1, 2):
        (disc / f"{number} Track {number}.aiff").write_bytes(b"\0" * 4096)
    (disc / ".TOC.plist").write_bytes(b"")
    return disc


# -- the play keys ------------------------------------------------------------


class FakeCommand:
    def __init__(self) -> None:
        self.handler = None

    def addTargetWithHandler_(self, handler):
        self.handler = handler
        return self

    def removeTarget_(self, _target) -> None:
        self.handler = None


class FakeMediaPlayer:
    """As much of MediaPlayer as Goldwing speaks to."""

    MPMediaItemPropertyTitle = "title"
    MPMediaItemPropertyArtist = "artist"
    MPMediaItemPropertyPlaybackDuration = "length"
    MPNowPlayingInfoPropertyElapsedPlaybackTime = "at"
    MPNowPlayingInfoPropertyPlaybackRate = "rate"

    def __init__(self) -> None:
        self.commands = {
            name: FakeCommand()
            for name in (
                "togglePlayPause", "play", "pause", "stop", "nextTrack", "previousTrack",
                "changePlaybackPosition",
            )
        }
        centre = SimpleNamespace(
            **{f"{name}Command": (lambda command=command: command) for name, command in self.commands.items()}
        )
        self.MPRemoteCommandCenter = SimpleNamespace(sharedCommandCenter=lambda: centre)
        self.info: object = "never told"
        self.state = 0
        self.told = 0
        self.MPNowPlayingInfoCenter = SimpleNamespace(defaultCenter=lambda: self)

    def setNowPlayingInfo_(self, info) -> None:
        self.info = info
        self.told += 1

    def setPlaybackState_(self, state) -> None:
        self.state = state

    def press(self, name: str, **event) -> None:
        assert self.commands[name].handler(SimpleNamespace(**event)) == 0


@pytest.fixture
def media(monkeypatch) -> FakeMediaPlayer:
    fake = FakeMediaPlayer()
    monkeypatch.setitem(sys.modules, "MediaPlayer", fake)
    return fake


@on_a_mac
class TestThePlayKeys:
    def test_nothing_is_said_until_something_plays(self, window, media) -> None:
        window._on_tick()
        assert media.info == "never told"
        assert media.commands["play"].handler is None

    def test_playing_pausing_and_stopping_are_told_once_each(
        self, window, media, feature_disc
    ) -> None:
        window.open_path(feature_disc)
        window.engine.play()
        window._on_tick()
        assert media.info["title"] == window.profile.display_name
        assert (media.info["rate"], media.state) == (1.0, 1)
        window.engine.pause()
        window._on_tick()
        window._on_tick()
        assert (media.info["rate"], media.state) == (0.0, 2)
        assert media.told == 2
        window.stop()
        window._on_tick()
        # Taken back, so the keys go to whichever program had them before.
        assert (media.info, media.state) == (None, 3)

    def test_each_key_does_what_it_says(self, window, media, feature_disc, monkeypatch) -> None:
        window.open_path(feature_disc)
        window.engine.play()
        window._on_tick()
        done: list[PlayerAction] = []
        monkeypatch.setattr(window, "do", done.append)
        media.press("play")  # already playing
        assert done == []
        media.press("pause")
        media.press("togglePlayPause")
        media.press("nextTrack")
        media.press("previousTrack")
        media.press("stop")
        assert done == [
            PlayerAction.PLAY_PAUSE, PlayerAction.PLAY_PAUSE, PlayerAction.NEXT_CHAPTER,
            PlayerAction.PREVIOUS_CHAPTER, PlayerAction.STOP,
        ]

    def test_dragging_the_position_in_control_center_seeks(self, window, media, feature_disc) -> None:
        window.open_path(feature_disc)
        window.engine.select_title(1)
        window.engine.play()
        window._on_tick()
        media.press("changePlaybackPosition", positionTime=lambda: 4.5)
        assert window.engine.position_ms == 4500
        window._on_tick()
        assert media.info["at"] == pytest.approx(4.5, abs=0.5)

    def test_a_checkout_without_the_framework_still_plays(
        self, window, feature_disc, monkeypatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "MediaPlayer", None)
        window.open_path(feature_disc)
        window.engine.play()
        window._on_tick()
        assert window.engine.state is PlaybackState.PLAYING


# -- staying awake --------------------------------------------------------------


@on_a_mac
class TestStayingAwake:
    def test_the_mac_itself_agrees(self) -> None:
        def held() -> bool:
            said = subprocess.run(
                ["/usr/bin/pmset", "-g", "assertions"], capture_output=True, text=True, check=True
            ).stdout
            return any(
                f"pid {mac.ctypes.CDLL(None).getpid()}(" in line and mac.Awake.SCREEN in line
                for line in said.splitlines()
            )

        awake = mac.Awake()
        assert not held()
        awake.hold(mac.Awake.SCREEN)
        assert held()
        awake.hold("")
        assert not held()

    def test_a_film_keeps_the_screen_and_a_pause_lets_it_go(self, window, feature_disc) -> None:
        window.open_path(feature_disc)
        window.engine.play()
        window._on_tick()
        assert window._mac.awake.holding == mac.Awake.SCREEN
        window.engine.pause()
        window._on_tick()
        assert window._mac.awake.holding == ""

    def test_a_menu_going_round_lets_the_screen_sleep(self, window, feature_disc) -> None:
        window.open_path(feature_disc)
        window.engine.play()
        window._dvd_menu = SimpleNamespace(stop=lambda: None)
        window._mac.tick(0)
        assert window._mac.awake.holding == ""
        window._dvd_menu = None
        window._mac.tick(250)
        assert window._mac.awake.holding == mac.Awake.SCREEN

    def test_closing_the_window_lets_it_go(self, window, feature_disc) -> None:
        window.open_path(feature_disc)
        window.engine.play()
        window._on_tick()
        window.close()
        assert window._mac.awake.holding == ""


# -- full screen ----------------------------------------------------------------


@on_a_mac
class TestFullScreen:
    def test_the_green_button_gives_the_film_the_screen(self, window, feature_disc, qapp) -> None:
        window.show()
        window.open_path(feature_disc)
        # Not through toggle_fullscreen: the button on the window does not ask.
        window.showFullScreen()
        qapp.processEvents()
        assert window.top_bar.isHidden()
        assert window.panel.isHidden()
        assert window._chrome_timer.isActive()
        window.showNormal()
        qapp.processEvents()
        assert not window.top_bar.isHidden()
        assert not window.panel.isHidden()

    def test_the_menu_bar_is_never_hidden(self, window, feature_disc, qapp) -> None:
        window.show()
        window.open_path(feature_disc)
        window.toggle_fullscreen()
        qapp.processEvents()
        assert window.isFullScreen()
        assert not window.menuBar().isHidden()

    def test_going_home_in_full_screen_brings_the_bars_back(self, window, feature_disc, qapp) -> None:
        window.show()
        window.open_path(feature_disc)
        window.showFullScreen()
        qapp.processEvents()
        window.show_welcome()
        assert not window.top_bar.isHidden()
        window.open_path(feature_disc)
        assert window.top_bar.isHidden()

    def test_a_panel_put_away_stays_away(self, window, feature_disc, qapp) -> None:
        window.show()
        window.open_path(feature_disc)
        window.toggle_panel()
        window.showFullScreen()
        qapp.processEvents()
        window.showNormal()
        qapp.processEvents()
        assert window.panel.isHidden()

    def test_moving_the_pointer_brings_the_controls_back(
        self, window, feature_disc, qapp, monkeypatch
    ) -> None:
        window.show()
        window.open_path(feature_disc)
        window.engine.play()
        window.showFullScreen()
        qapp.processEvents()
        window._hide_chrome()
        assert window.transport.isHidden()
        inside = window.frameGeometry().center()
        monkeypatch.setattr(mac, "QCursor", SimpleNamespace(pos=lambda: inside))
        window._on_tick()
        assert not window.transport.isHidden()

    def test_the_pointer_on_another_screen_does_not(self, window, feature_disc, qapp, monkeypatch) -> None:
        window.show()
        window.open_path(feature_disc)
        window.engine.play()
        window.showFullScreen()
        qapp.processEvents()
        window._hide_chrome()
        outside = window.frameGeometry().bottomRight() * 2
        monkeypatch.setattr(mac, "QCursor", SimpleNamespace(pos=lambda: outside))
        window._on_tick()
        assert window.transport.isHidden()

    def test_an_album_keeps_its_pointer_and_its_bar(self, window, tmp_path, qapp) -> None:
        window.show()
        window.open_path(an_audio_cd(tmp_path))
        window.engine.play()
        window.showFullScreen()
        qapp.processEvents()
        window.pointer_moved()
        window._hide_chrome()
        assert not window.transport.isHidden()
        assert not window.top_bar.isHidden()

    def test_a_disc_that_is_not_a_film_gets_its_bars_back(
        self, window, feature_disc, game_disc, data_disc, tmp_path, qapp
    ) -> None:
        window.show()
        for other in (game_disc, data_disc, an_audio_cd(tmp_path)):
            window.open_path(feature_disc)
            window.showFullScreen()
            qapp.processEvents()
            assert window.top_bar.isHidden()
            window.open_path(other)
            assert not window.top_bar.isHidden(), other

    def test_a_window_that_was_zoomed_opens_again(self, qapp, monkeypatch) -> None:
        went_wrong: list[object] = []
        monkeypatch.setattr(sys, "excepthook", lambda _kind, error, _where: went_wrong.append(error))
        prefs = MemoryPreferences()
        for _ in range(2):
            made = MainWindow(
                FakeEngine(simple_disc()), watcher=DriveWatcher(FakeScanner([])),
                gamepad=SimpleNamespace(available=False, read=lambda: None),
                reader=ImmediateReader(), auto_play=False, prefs=prefs,
            )
            made.show()
            made.showMaximized()
            qapp.processEvents()
            made.close()
        assert went_wrong == []


# -- the mouse over the film ----------------------------------------------------


class FilmView:
    def __init__(self) -> None:
        self.moves = 0

    def mouseMoved_(self, _event) -> None:
        self.moves += 1


@on_a_mac
class TestTheMouseOverTheFilm:
    @pytest.fixture
    def clicks(self, qapp):
        pytest.importorskip("AppKit", reason="needs pyobjc-framework-Cocoa")
        self.wanted, self.film, self.doubles = True, FilmView(), []
        made = mac.FilmClicks(None, lambda: self.wanted)
        made._film_under = lambda _event: self.film
        made.double_clicked.connect(lambda: self.doubles.append(1))
        yield made
        made.close()

    @staticmethod
    def event(kind: int, count: int = 0) -> SimpleNamespace:
        return SimpleNamespace(type=lambda: kind, clickCount=lambda: count)

    def test_the_menu_hears_the_pointer_arrive_before_it_hears_the_click(self, clicks) -> None:
        moved, pressed = self.event(5), self.event(1, 1)
        assert clicks._see(moved) is moved
        assert self.film.moves == 1
        assert clicks._see(pressed) is pressed
        assert self.film.moves == 2
        assert self.doubles == []

    def test_the_second_click_of_a_pair_fills_the_screen(self, clicks) -> None:
        assert clicks._see(self.event(1, 2)) is None
        assert self.doubles == [1]

    def test_in_a_menu_the_second_click_is_the_menus(self, clicks) -> None:
        self.wanted = False
        pressed = self.event(1, 2)
        assert clicks._see(pressed) is pressed
        assert self.doubles == []

    def test_anywhere_else_in_the_window_is_left_alone(self, clicks) -> None:
        self.film = None
        pressed = self.event(1, 2)
        assert clicks._see(pressed) is pressed
        assert self.doubles == []


# -- keys and menus -------------------------------------------------------------


def press(window, key: Qt.Key, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
    window.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, modifiers))


@on_a_mac
def test_command_s_does_not_stop_the_film(window, feature_disc) -> None:
    window.open_path(feature_disc)
    window.engine.play()
    press(window, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert window.engine.state is PlaybackState.PLAYING
    press(window, Qt.Key.Key_S)
    assert window.engine.state is PlaybackState.STOPPED


@on_a_mac
def test_quit_and_about_are_where_a_mac_keeps_them(window) -> None:
    from PyQt6.QtGui import QAction

    roles = {
        action.text(): action.menuRole()
        for menu in window.menuBar().actions()
        for action in menu.menu().actions()
        if action.text() and not action.isCheckable() and action.menu() is None
    }
    assert roles["E&xit"] is QAction.MenuRole.QuitRole
    assert roles[strings.ABOUT_TITLE] is QAction.MenuRole.AboutRole
    moved = {text for text, role in roles.items() if role is not QAction.MenuRole.NoRole}
    assert moved == {"E&xit", strings.ABOUT_TITLE}


def test_return_opens_the_chosen_row_on_a_mac(qapp, monkeypatch) -> None:
    from PyQt6.QtWidgets import QApplication, QListWidget

    from wti_player.ui import views

    monkeypatch.setattr(views, "sys", SimpleNamespace(platform="darwin"))
    rows = QListWidget()
    rows.addItems(["one", "two"])
    views.return_opens(rows)
    opened: list[str] = []
    rows.itemActivated.connect(lambda item: opened.append(item.text()))
    event = lambda: QKeyEvent(  # noqa: E731
        QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier
    )
    QApplication.sendEvent(rows, event())
    assert opened == []
    rows.setCurrentRow(1)
    QApplication.sendEvent(rows, event())
    assert opened == ["two"]


def test_the_licences_are_where_the_menu_looks() -> None:
    folder = licences_folder()
    assert folder is not None
    assert (folder / "GPL-3.0.txt").is_file()


# -- which track is on ----------------------------------------------------------


def test_the_audio_box_names_the_track_that_is_playing(qapp) -> None:
    bar = TransportBar()
    audio = [Track(-1, "Off"), Track(1, "English"), Track(2, "Commentary")]
    subtitles = [Track(-1, "Off"), Track(3, "English")]
    bar.set_tracks(audio, subtitles, playing=(2, -1))
    assert bar._audio.currentText() == "Commentary"
    assert bar._subtitles.currentText() == "Subtitles off"
    bar.set_tracks(audio, subtitles)
    assert bar._audio.currentText() == "Audio off"


def test_tracks_the_engine_learns_of_late_are_offered(window, feature_disc) -> None:
    late: list[Track] = []
    window.engine.audio_tracks = lambda: list(late)
    window.engine.tracks_in_use = lambda: (2, -1) if late else (-1, -1)
    window.open_path(feature_disc)
    window.engine.play()
    window._on_tick()
    assert window.transport._audio.count() == 0
    late += [Track(-1, "Off"), Track(1, "English"), Track(2, "French")]
    for _ in range(4):
        window._on_tick()
    assert window.transport._audio.currentText() == "French"


def test_only_a_dvds_own_menu_puts_the_track_boxes_away(window, feature_disc, monkeypatch) -> None:
    window.open_path(feature_disc)
    window.engine.audio_tracks = lambda: [Track(-1, "Off"), Track(1, "English")]
    # A film started from a Blu-ray's menu: the engine goes on saying "menu".
    monkeypatch.setattr(type(window), "in_menu", property(lambda _self: True))
    window._show_tracks()
    assert window.transport.mode is Mode.PLAYBACK
    assert not window.transport._audio.isHidden()
    # And after a pause, which is when the engine says so again.
    window._on_engine_event(EngineEvent(state=PlaybackState.PLAYING))
    assert not window.transport._audio.isHidden()
    window._dvd_menu = SimpleNamespace(stop=lambda: None)
    window.transport.set_mode(Mode.MENU)
    window._show_tracks()
    assert window.transport._audio.isHidden()
    window._on_engine_event(EngineEvent(state=PlaybackState.PLAYING))
    assert window.transport._audio.isHidden()
    # A button that led to a menu nobody can read: the old one is still up.
    window._menu_generation = 1
    window._menu_read(None, 1)
    assert window.transport.mode is Mode.MENU
    assert window.transport._audio.isHidden()
    window._dvd_menu = None


@on_a_mac
def test_nothing_from_the_engine_is_acted_on_while_closing(window, feature_disc) -> None:
    window.open_path(feature_disc)
    window._closing = True
    window.engine.audio_tracks = lambda: pytest.fail("the engine is being let go of")
    window._on_engine_event(EngineEvent(state=PlaybackState.PLAYING))


# -- a controller ---------------------------------------------------------------


class FakeButton:
    def __init__(self, down: bool = False) -> None:
        self.down = down

    def isPressed(self) -> bool:
        return self.down


def a_controller(*, down: tuple[str, ...] = (), x: float = 0.0, y: float = 0.0, options: bool = True):
    def button(name: str):
        return lambda: FakeButton(name in down)

    cross = SimpleNamespace(**{name: button(name) for name in ("up", "down", "left", "right")})
    stick = SimpleNamespace(
        xAxis=lambda: SimpleNamespace(value=lambda: x), yAxis=lambda: SimpleNamespace(value=lambda: y)
    )
    names = ("buttonA", "buttonB", "buttonX", "buttonY", "leftShoulder", "rightShoulder", "buttonMenu")
    parts = {name: button(name) for name in names}
    parts["buttonOptions"] = button("buttonOptions") if options else lambda: None
    found = SimpleNamespace(dpad=lambda: cross, leftThumbstick=lambda: stick, **parts)
    return SimpleNamespace(extendedGamepad=lambda: found)


def pads(*controllers) -> MacPads:
    return MacPads(SimpleNamespace(GCController=SimpleNamespace(controllers=lambda: list(controllers))))


class TestAController:
    @pytest.mark.parametrize(
        ("name", "action"),
        [
            ("up", PlayerAction.UP),
            ("right", PlayerAction.RIGHT),
            ("buttonA", PlayerAction.ACTIVATE),
            ("buttonB", PlayerAction.TOP_MENU),
            ("buttonY", PlayerAction.FULLSCREEN),
            ("buttonMenu", PlayerAction.PLAY_PAUSE),
            ("buttonOptions", PlayerAction.STOP),
            ("rightShoulder", PlayerAction.NEXT_CHAPTER),
        ],
    )
    def test_each_button_means_what_it_means_on_windows(self, name: str, action) -> None:
        state = pads(a_controller(down=(name,))).read()
        assert state is not None
        assert pad.XInputReader().poll(state, 0) == [action]

    def test_the_stick_moves_a_menu(self) -> None:
        state = pads(a_controller(y=1.0)).read()
        assert pad.XInputReader().poll(state, 0) == [PlayerAction.UP]
        assert pad.XInputReader().poll(pads(a_controller(x=0.1)).read(), 0) == []

    def test_none_connected_and_one_with_no_options_button(self) -> None:
        assert pads().read() is None
        assert pads(a_controller(options=False)).read() == pad.PadState()

    @on_a_mac
    def test_apples_own_controller_reads_the_same(self) -> None:
        kit = pytest.importorskip("GameController", reason="needs pyobjc-framework-GameController")
        made = kit.GCController.controllerWithExtendedGamepad()
        if made is None:
            pytest.skip("this macOS makes no stand-in controller")
        found = made.extendedGamepad()
        found.buttonA().setValue_(1.0)
        found.leftThumbstick().setValueForXAxis_yAxis_(0.0, -1.0)
        state = MacPads(
            SimpleNamespace(GCController=SimpleNamespace(controllers=lambda: [made]))
        ).read()
        assert state is not None
        fired = pad.XInputReader().poll(state, 0)
        assert set(fired) == {PlayerAction.ACTIVATE, PlayerAction.DOWN}


# -- Finder, and the log ---------------------------------------------------------


class FileOpen(QEvent):
    """What Finder sends. Qt will not let anybody else make a real one."""

    def __init__(self, path: Path) -> None:
        super().__init__(QEvent.Type.FileOpen)
        self._path = str(path)

    def file(self) -> str:
        return self._path


def test_a_disc_opened_from_finder_waits_for_the_window(qapp, tmp_path: Path) -> None:
    opened = mac.OpenedFiles(qapp)
    try:
        assert opened.eventFilter(qapp, FileOpen(tmp_path / "film.iso"))
        got: list[Path] = []
        opened.give_to(got.append)
        assert got == [tmp_path / "film.iso"]
        qapp.sendEvent(qapp, FileOpen(tmp_path))
        assert got[-1] == tmp_path
        assert not opened.eventFilter(qapp, QEvent(QEvent.Type.User))
    finally:
        qapp.removeEventFilter(opened)


def test_the_log_is_where_each_machine_keeps_logs(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert player_app.log_path() == tmp_path / "WeTheIndies" / "Player" / "player.log"
    monkeypatch.delenv("LOCALAPPDATA")
    monkeypatch.setattr(player_app, "sys", SimpleNamespace(platform="darwin"))
    assert player_app.log_path() == Path.home() / "Library/Logs/WeTheIndies/Player/player.log"
