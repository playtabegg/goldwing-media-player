"""The window for somebody who does not use the pointer, or has a small screen.

VoiceOver and the Tab key have to find every control on Home and under a film,
Space and Return have to press the one the keyboard is on, and no page may
need more room than a small MacBook has.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QPushButton,
    QStackedWidget,
    QWidget,
)

from wti_player import repairs, shelf, strings
from wti_player.engine.base import MediaTarget, Track
from wti_player.engine.fake import FakeEngine, simple_disc
from wti_player.inputs.actions import PlayerAction
from wti_player.optical.drives import DriveWatcher, FakeScanner, OpticalDrive
from wti_player.optical.identify import DiscKind, DiscProfile
from wti_player.optical.reader import ImmediateReader
from wti_player.ui import theme, transport, views
from wti_player.ui.main_window import MainWindow
from wti_player.ui.prefs import MemoryPreferences
from wti_player.ui.reach import KeysPress

ROOT = Path(__file__).resolve().parents[2]

#: What a control stands on is settled when the program starts, so these cannot be turned on from a test.
repaired = pytest.mark.skipif(not repairs.ON, reason="the repairs are off")

FULL = OpticalDrive(mount="/Volumes/FILM", description="Slim Drive", has_media=True, label="FILM")
EMPTY = OpticalDrive(mount="/dev/disk9", description="Other Drive")


def a_copy(title: str, kind: str = "film") -> shelf.ShelfEntry:
    return shelf.ShelfEntry(root=Path("/copies") / title, kind=kind, title=title, author="Someone")


@pytest.fixture
def window(qapp):
    before = qapp.styleSheet()
    theme.load_fonts()
    qapp.setStyleSheet(theme.STYLESHEET)
    made = MainWindow(
        FakeEngine(simple_disc()),
        watcher=DriveWatcher(FakeScanner([FULL, EMPTY])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=ImmediateReader(),
        auto_play=False,
        prefs=MemoryPreferences(),
    )
    made._tick.stop()
    made._drive_timer.stop()
    made.show()
    made.activateWindow()
    QApplication.processEvents()
    yield made
    made.close()
    # Now, and not whenever Python gets to it: a window that goes while the
    # style below is being handed round takes the program with it.
    made.deleteLater()
    QApplication.sendPostedEvents(made, QEvent.Type.DeferredDelete)
    qapp.setStyleSheet(before)


def settle() -> None:
    for _ in range(4):
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def tab_round(window: MainWindow, steps: int) -> list[QWidget | None]:
    seen = []
    for _ in range(steps):
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Tab)
        seen.append(QApplication.focusWidget())
    return seen


# -- every place the keyboard can stand ------------------------------------------


@repaired
@pytest.mark.parametrize("disc", ["", "bd_feature", "dvd_menu_disc", "a menu", "preview", "game_disc", "data_disc", "album"])
def test_everything_the_keyboard_reaches_has_a_name(window, generated_dir, tmp_path, disc) -> None:
    """A screen reader on Windows says the name, and nothing for a control without one."""
    if disc == "album":
        for number in (1, 2):
            (tmp_path / f"Track{number:02d}.cda").write_bytes(b"\0" * 44)
        window.open_path(tmp_path)
    elif disc:
        folder = generated_dir / {"a menu": "dvd_menu_disc", "preview": "bd_menu"}.get(disc, disc)
        if not folder.is_dir():
            pytest.skip("run: python tools/make_fixtures.py")
        window.open_path(folder)
    if disc == "a menu":
        window.do(PlayerAction.TOP_MENU)
    elif disc == "preview":
        window.preview.setVisible(True)  # Not by its menu item, which asks for a folder first.
        window.preview.show_folder(folder)
    settle()
    # After the engine's own word about its tracks, which fills the boxes too.
    window.transport.set_tracks([Track(0, "English"), Track(1, "French")], [Track(-1, "Off"), Track(0, "English")])
    reached = [
        widget
        for widget in window.findChildren(QWidget)
        if widget.isVisible() and widget.isEnabled() and widget.focusPolicy() & Qt.FocusPolicy.TabFocus
    ]
    assert reached
    wanted = {"a menu": window.menu_surface, "preview": window.preview._tree, "bd_feature": window.transport._audio}
    assert wanted.get(disc, reached[0]) in reached
    nameless = [
        f"{type(widget).__name__} {widget.objectName()}"
        for widget in reached
        # Qt gives a button's own words when it has no other name, and nothing for a list or a box.
        if not (widget.accessibleName() or (widget.text() if isinstance(widget, QAbstractButton) else "")).strip()
    ]
    assert nameless == []


# -- the rows on Home -----------------------------------------------------------


@repaired
class TestTheRowsOnHome:
    def test_a_copy_opens_from_the_keyboard(self, window) -> None:
        opened: list[str] = []
        window.welcome.open_shelf_entry.disconnect()
        window.welcome.open_shelf_entry.connect(opened.append)
        window.welcome.set_shelf([a_copy("A"), a_copy("B")])
        rows = window.welcome.findChildren(views._ShelfRow)
        assert rows[1] in tab_round(window, 8)
        rows[1].setFocus()
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Return)
        assert opened == [str(a_copy("B").root)] * 2

    def test_a_click_opens_a_row_once_and_leaves_the_keyboard_where_it_was(self, window) -> None:
        opened: list[str] = []
        window.welcome.open_drive.disconnect()
        window.welcome.open_drive.connect(opened.append)
        full, empty = window.welcome.findChildren(views._DriveRow)
        window.welcome._buttons[2].setFocus()
        QTest.mouseClick(full, Qt.MouseButton.LeftButton)
        QTest.mouseClick(empty, Qt.MouseButton.LeftButton)
        assert opened == [FULL.mount]
        assert QApplication.focusWidget() is window.welcome._buttons[2]

    def test_tab_goes_down_the_page(self, window) -> None:
        window.welcome.set_shelf([a_copy("A"), a_copy("B")])
        settle()
        full, _empty = window.welcome.findChildren(views._DriveRow)
        first, second = window.welcome.findChildren(views._ShelfRow)
        full.setFocus()
        # An empty drive has nothing to press, so Tab goes past it.
        assert tab_round(window, 6) == [first, second, *window.welcome._buttons, full]

    def test_a_row_is_called_by_its_words_and_not_by_its_path(self, window) -> None:
        window.welcome.set_shelf([a_copy("A")])
        row = window.welcome.findChildren(views._ShelfRow)[0]
        assert row.accessibleName() == row.accessibleDescription() == "A, Film · Someone"
        assert row.toolTip() == str(a_copy("A").root)
        full, empty = window.welcome.findChildren(views._DriveRow)
        assert full.accessibleName() == FULL.describe()
        assert empty.accessibleName() == EMPTY.describe()
        assert not empty.isEnabled()

    def test_looking_at_the_drives_again_does_not_take_the_keyboard_away(self, window) -> None:
        row = window.welcome.findChildren(views._DriveRow)[0]
        row.setFocus()
        window.poll_drives()
        settle()
        assert QApplication.focusWidget() is row
        # And a drive that changes under the keyboard is still where it was.
        window.welcome.set_drives([FULL, OpticalDrive("/Volumes/B", "Other Drive", True, "B")])
        settle()
        focused = QApplication.focusWidget()
        assert isinstance(focused, views._DriveRow)
        assert focused.mount == FULL.mount

    def test_coming_home_leaves_the_focus_where_it_has_always_been(self, qapp) -> None:
        """For somebody who never touched Tab: no row is marked that was not before."""
        pages, home, film = QStackedWidget(), views.WelcomeView(), views.VideoSurface()
        home.set_shelf([a_copy("A")])
        pages.addWidget(film)
        pages.addWidget(home)
        pages.show()
        pages.activateWindow()
        settle()
        film.setFocus()
        pages.setCurrentWidget(home)
        assert QApplication.focusWidget() is home._buttons[0]
        pages.close()

    def test_the_mark_is_drawn_only_where_the_keyboard_is(self, window) -> None:
        window.welcome.set_shelf([a_copy("A")])
        settle()
        row = window.welcome.findChildren(views._ShelfRow)[0]
        window.welcome._buttons[0].setFocus()
        plain = row.grab().toImage()
        row.setFocus()
        assert row.grab().toImage() != plain
        window.welcome._buttons[0].setFocus()
        assert row.grab().toImage() == plain


# -- the timeline and the volume bar ----------------------------------------------


@repaired
class TestTheTwoBars:
    def test_the_timeline_says_where_the_film_is(self, qapp) -> None:
        bar = transport.ScrubBar()
        moved: list[int] = []
        bar.seek.connect(moved.append)
        assert bar.accessibleName() == strings.TIMELINE
        bar.set_position(0, 0)
        assert bar.accessibleDescription() == "Timeline"
        bar.set_position(1_500_000, 6_000_000)
        assert bar.value() == 25
        assert bar.accessibleDescription() == "Timeline, 25:00 of 1:40:00"
        # Being told is not being moved: the film would jump to where it is.
        assert moved == []

    def test_voiceover_moves_the_film_and_the_volume(self, qapp) -> None:
        bar = transport.TransportBar()
        bar.resize(900, 100)
        sought: list[int] = []
        set_to: list[int] = []
        bar.seek.connect(sought.append)
        bar.volume_changed.connect(set_to.append)
        bar.set_position(0, 0)
        bar.scrub.setValue(10)  # what Qt does when VoiceOver says "up", with nothing playing
        assert sought == []
        bar.set_position(0, 100_000)
        bar.scrub.setValue(50)
        assert sought == [50_000]
        bar.set_volume(40)
        assert set_to == []
        bar._volume_bar.setValue(bar._volume_bar.value() + bar._volume_bar.singleStep())
        assert set_to == [45]

    def test_the_arrows_set_the_volume_when_tab_has_reached_it(self, qapp) -> None:
        bar = transport.VolumeBar()
        heard: list[int] = []
        bar.changed.connect(heard.append)
        bar.set_value(50)
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Down):
            QTest.keyClick(bar, key, Qt.KeyboardModifier.KeypadModifier)
        assert heard == [55, 60, 55, 50]

    def test_the_keys_and_the_wheel_go_on_to_the_window(self, qapp) -> None:
        """A slider would have kept both, and the arrows skip."""
        for bar in (transport.ScrubBar(), transport.VolumeBar()):
            keys = [Qt.Key.Key_PageUp, Qt.Key.Key_Home]
            if isinstance(bar, transport.ScrubBar):
                bar.set_position(50, 100)
                keys += [Qt.Key.Key_Left, Qt.Key.Key_Up]
            before = bar.value()
            for key in keys:
                pressed = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
                bar.keyPressEvent(pressed)
                assert not pressed.isAccepted()
            turned = QWheelEvent(
                QPointF(5, 5), QPointF(5, 5), QPoint(0, 30), QPoint(0, 120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False,
            )
            bar.wheelEvent(turned)
            assert not turned.isAccepted()
            assert bar.value() == before

    def test_tab_reaches_both_and_a_click_does_not(self, window) -> None:
        window.transport.show()
        bars = (window.transport.scrub, window.transport._volume_bar)
        window.welcome._buttons[0].setFocus()
        for bar in bars:
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton)
            assert QApplication.focusWidget() is window.welcome._buttons[0]
        reached = tab_round(window, 20)
        assert all(bar in reached for bar in bars)

    def test_the_pointer_still_does_everything_it_did(self, qapp) -> None:
        bar = transport.TransportBar()
        bar.resize(900, 100)
        bar.show()
        settle()
        bar.set_chapters([(0, "Opening"), (50_000, "The end")])
        bar.set_position(0, 100_000)
        scrub, volume = bar.scrub, bar._volume_bar
        sought: list[int] = []
        heard: list[int] = []
        bar.seek.connect(sought.append)
        bar.volume_changed.connect(heard.append)
        QTest.mousePress(scrub, Qt.MouseButton.LeftButton, pos=QPoint(90, 13))
        QTest.mouseMove(scrub, QPoint(675, 13))
        assert bar._elapsed.text() == "1:15"
        assert sought == []
        QTest.mouseRelease(scrub, Qt.MouseButton.LeftButton, pos=QPoint(675, 13))
        assert sought == [75_000]
        QTest.mouseMove(scrub, QPoint(720, 13))
        bar.set_position(75_000, 100_000)  # the next tick, which is when the words follow the pointer
        assert bar._readout._text == "1:20   The end"
        QTest.mousePress(volume, Qt.MouseButton.LeftButton, pos=QPoint(37, 15))
        QTest.mouseMove(volume, QPoint(74, 15))
        QTest.mouseRelease(volume, Qt.MouseButton.LeftButton, pos=QPoint(74, 15))
        assert heard[0] == 50
        assert volume.toolTip() == "Volume"
        bar.close()


# -- Space and Return ------------------------------------------------------------------


class TestSpaceAndReturn:
    @pytest.fixture
    def pressed(self, window, monkeypatch) -> list[str]:
        monkeypatch.setattr(repairs, "ON", True)
        said: list[str] = []
        monkeypatch.setattr(window.engine, "toggle_pause", lambda: said.append("pause"))
        folder = next(
            b for b in window.welcome.findChildren(QPushButton) if b.text() == strings.OPEN_FOLDER
        )
        folder.clicked.disconnect()
        folder.clicked.connect(lambda: said.append("folder"))
        self.folder = folder
        # A film is open. Space does nothing on a page with nothing to play.
        window.profile = DiscProfile(kind=DiscKind.BLU_RAY, root=Path("/Volumes/FILM"))
        window.engine.open(MediaTarget.blu_ray(Path("/Volumes/FILM")))
        window._offer_the_play_menu()
        settle()  # The engine's news arrives a moment later, and rebuilds the bar.
        # From somewhere else, so that arriving at the button is news.
        window.setFocus()
        return said

    def test_they_press_the_button_the_keyboard_is_on(self, window, pressed) -> None:
        self.folder.setFocus()
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        assert pressed == ["folder"]
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Return)
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        assert pressed == ["folder"] * 3

    def test_space_plays_and_pauses_everywhere_else(self, window, pressed) -> None:
        self.folder.setFocus()
        window.stack.setCurrentWidget(window.player_page)
        for place in (window.video, window.titles._list, window):
            place.setFocus()
            QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        assert pressed == ["pause"] * 3

    def test_space_still_means_the_film_after_a_click(self, window, pressed) -> None:
        window.stack.setCurrentWidget(window.player_page)
        window.transport.show()
        window.video.setFocus()
        QTest.mouseClick(window.transport._volume_button, Qt.MouseButton.LeftButton)
        muted = window._volume
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        assert pressed == ["pause"]
        assert window._volume == muted

    def test_a_box_of_tracks_opens(self, window, pressed, monkeypatch) -> None:
        window.transport.show()
        languages = [Track(0, "English"), Track(1, "French")]
        # The window asks the engine again while a film is on.
        monkeypatch.setattr(window.engine, "audio_tracks", lambda: languages)
        window.transport.set_tracks(languages, [])
        opened: list[QComboBox] = []
        box = window.transport._audio
        monkeypatch.setattr(type(box), "showPopup", lambda box: opened.append(box))
        box.setFocus()
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Return)
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        assert opened == [box, box]
        assert pressed == []

    def test_a_key_held_down_presses_once(self, window, pressed) -> None:
        self.folder.setFocus()
        for again in (False, True, True):
            QApplication.sendEvent(
                self.folder,
                QKeyEvent(
                    QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", again
                ),
            )
        assert pressed == ["folder"]

    def test_without_the_repairs_space_is_the_films_alone(self, window, pressed, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        self.folder.setFocus()
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Space)
        QTest.keyClick(window.windowHandle(), Qt.Key.Key_Return)
        assert pressed == ["pause"]

    def test_a_button_that_was_clicked_stays_quiet_after_another_program(self, window, pressed) -> None:
        keys = window.findChild(KeysPress)
        assert keys is not None
        # Where a click brings the focus along, as it does on Windows.
        held = QApplication.mouseButtons
        try:
            QApplication.mouseButtons = staticmethod(lambda: Qt.MouseButton.LeftButton)
            keys._focus_moved(window.video, self.folder)
        finally:
            QApplication.mouseButtons = held
        assert keys._on is None
        keys._focus_moved(self.folder, None)
        keys._focus_moved(None, self.folder)
        assert keys._on is None
        # Coming to the button with the Tab key is another matter.
        keys._focus_moved(self.folder, window.video)
        keys._focus_moved(window.video, self.folder)
        assert keys._on is self.folder


# -- a small screen ------------------------------------------------------------------------


#: A 13-inch MacBook at its largest text shows 1024 by 640 points. The menu
#: bar takes 24 of them, or 37 beside a camera, and the title bar up to 32.
SMALL = (1024, 640 - 37 - 32)


@repaired
class TestASmallScreen:
    def fits(self, window: MainWindow) -> None:
        window.resize(200, 150)
        settle()
        assert window.width() <= SMALL[0]
        assert window.height() <= SMALL[1]
        window.resize(*SMALL)
        settle()
        assert (window.width(), window.height()) == SMALL
        for bar in (window.top_bar, window.banner, window.transport):
            if bar.isVisible():
                assert window.centralWidget().rect().contains(bar.geometry())
                if bar is window.transport and bar._controls.isVisible():
                    for control in bar._controls.children():
                        if isinstance(control, QWidget) and control.isVisible():
                            assert bar._controls.rect().contains(control.geometry()), control

    def test_home_fits_and_a_long_shelf_scrolls(self, window) -> None:
        window.welcome.set_shelf([a_copy(f"Film {number}") for number in range(20)])
        self.fits(window)
        last = window.welcome._buttons[2]
        assert last.visibleRegion().isEmpty()
        # Tab brings what it lands on into view.
        window.welcome.findChildren(views._ShelfRow)[-1].setFocus()
        tab_round(window, 3)
        settle()
        assert last.hasFocus()
        assert last.visibleRegion().boundingRect() == last.rect()

    def test_the_words_on_home_are_whole_and_the_picture_gives_way(self, window) -> None:
        window.resize(1180, 720)
        settle()
        assert window.welcome._resting.isVisible()
        self.fits(window)
        assert not window.welcome._resting.isVisible()
        window.resize(1180, 720)
        settle()
        assert window.welcome._resting.isVisible()

    @pytest.mark.parametrize("mode", [transport.Mode.PLAYBACK, transport.Mode.MENU])
    @pytest.mark.parametrize("message", ["", "Something went wrong with the disc. " * 6])
    def test_a_film_fits(self, window, feature_disc, mode, message) -> None:
        window.open_path(feature_disc)
        settle()
        window.transport.set_tracks(
            [Track(0, "English"), Track(1, "Commentary by the director and the cast")],
            [Track(-1, "Off"), Track(0, "English for the hard of hearing")],
        )
        window.transport.set_mode(mode)
        if mode is transport.Mode.MENU:
            # As a Blu-ray's own menu has it: the keys and the boxes together.
            window.transport._audio.show()
            window.transport._subtitles.show()
        window.transport.set_chapters([(0, "A chapter with a name that goes on and on " * 3), (5, "")])
        window.transport.set_position(1, 5_400_000)
        if message:
            window.report(message)
        self.fits(window)

    def test_an_album_fits_and_its_disc_gives_way(self, window) -> None:
        window.stack.setCurrentWidget(window.audio_cd)
        window.transport.show()
        profile = DiscProfile(root=Path("/album"), kind=DiscKind.AUDIO_CD)
        window.audio_cd.show_disc(profile, album="An album with a long name", artist="Someone")
        window.resize(1180, 760)
        settle()
        assert window.audio_cd.face.width() == views.AudioCdView.FACE
        self.fits(window)
        assert views.AudioCdView.SMALL_FACE <= window.audio_cd.face.width() < views.AudioCdView.FACE
        for label in (window.audio_cd._album, window.audio_cd._artist, window.audio_cd._summary):
            assert label.visibleRegion().boundingRect() == label.rect()
            assert label.height() >= label.heightForWidth(label.width())

    @pytest.mark.parametrize("disc", ["data_disc", "game_disc"])
    def test_a_list_of_files_fits(self, window, disc) -> None:
        folder = ROOT / "tests" / "fixtures" / "_generated" / disc
        if not folder.is_dir():
            pytest.skip("run: python tools/make_fixtures.py")
        window.open_path(folder)
        settle()
        self.fits(window)

    def test_the_arrows_are_still_the_films_on_a_page_that_fits(self, window) -> None:
        window.resize(1180, 760)
        settle()
        scroller = window.welcome.findChild(views._Scroller)
        pressed = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        scroller.keyPressEvent(pressed)
        assert not pressed.isAccepted()

    def test_a_long_chapter_name_is_shortened_and_a_short_one_is_left_alone(self, qapp) -> None:
        ours, plain = transport.ChapterLabel("The long walk home"), transport.QLabel("The long walk home")
        for label in (ours, plain):
            label.resize(300, 20)
        assert ours.grab().toImage() == plain.grab().toImage()
        for label in (ours, plain):
            label.resize(50, 20)
        assert ours.grab().toImage() != plain.grab().toImage()


# -- without the repairs, and what a Mac itself reads -----------------------------------------


#: A window that is still open can keep a program that has failed from ending.
OR_STOP = """
import os, sys
sys.excepthook = lambda *what: (sys.__excepthook__(*what), sys.stderr.flush(), os._exit(1))
"""


def run_python(code: str, platform: str) -> str:
    done = subprocess.run(
        # A Mac that remembers a Python being stopped asks, in a box nobody is
        # there to answer, whether to open its windows again. Not here.
        [sys.executable, "-c", OR_STOP + code, "-ApplePersistenceIgnoreState", "YES"],
        cwd=ROOT,
        env={**os.environ, "QT_QPA_PLATFORM": platform},
        capture_output=True,
        encoding="utf-8",
        timeout=180,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


def test_without_the_repairs_everything_is_the_bare_widget_it_was() -> None:
    """Settled as the program starts, so this starts one."""
    said = json.loads(
        run_python(
            """
import json, sys
from pathlib import Path
from wti_player import repairs, shelf
repairs.ON = False
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QScrollArea, QWidget
app = QApplication(sys.argv[:1])
from wti_player.optical.drives import OpticalDrive
from wti_player.ui import transport, views
home = views.WelcomeView()
opened = []
home.open_drive.connect(opened.append)
drives = [OpticalDrive("E:", "Drive", True, "FILM"), OpticalDrive("F:", "Drive")]
home.set_drives(drives)
before = home._drives.itemAt(0).widget()
home.set_drives(drives)
rows = [home._drives.itemAt(i).widget() for i in range(2)]
for row in rows:
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
home.set_shelf([shelf.ShelfEntry(root=Path("x"), kind="film", title="A")])
copy = home._shelf.itemAt(0).widget()
bar = transport.TransportBar()
bar.set_position(50, 100)
bare = [type(w).__mro__[1] is QWidget for w in (rows[0], copy, bar.scrub, bar._volume_bar)]
no_focus = {w.focusPolicy().name for w in (rows[0], copy, bar.scrub, bar._volume_bar)}
print(json.dumps({
    "bare": bare,
    "focus": sorted(no_focus),
    "opened": opened,
    "made again": before is not rows[0],
    "empty drive enabled": rows[1].isEnabled(),
    "scrollers": len(home.findChildren(QScrollArea)),
    "plain": [type(bar._chapter) is QLabel, type(bar._audio) is QComboBox, type(bar._keys) is QWidget],
    "wide": home.minimumSizeHint().width() > 380 + 300,
    "album": views.AudioCdView().minimumSizeHint().height() > 400,
    "drive named": rows[0].accessibleName(),
}))
""",
            "offscreen",
        )
    )
    assert said == {
        "bare": [True] * 4,
        "focus": ["NoFocus"],
        "opened": ["E:"],
        "made again": True,
        "empty drive enabled": True,
        "scrollers": 0,
        "plain": [True] * 3,
        "wide": True,
        "album": True,
        "drive named": "",
    }


def somebody_is_logged_in() -> bool:
    """Whether there is a screen for a window to be on at all."""
    if sys.platform != "darwin":
        return False
    graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    graphics.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
    return bool(graphics.CGSessionCopyCurrentDictionary())


@pytest.mark.skipif(not somebody_is_logged_in(), reason="needs a Mac with somebody logged in")
def test_the_mac_itself_reads_a_role_a_name_and_a_value() -> None:
    """Asked of the Mac's own accessibility tree, which is what VoiceOver reads.

    Qt's half of the answer says the same for a widget the Mac never lists.
    """
    pytest.importorskip("AppKit", reason="needs pyobjc-framework-Cocoa")
    said = json.loads(
        run_python(
            """
import json, sys
from pathlib import Path
import objc
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget
app = QApplication(sys.argv[:1])
from wti_player import shelf
from wti_player.optical.drives import OpticalDrive
from wti_player.ui import transport, views
window = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
home, bar = views.WelcomeView(), transport.TransportBar()
layout = QVBoxLayout(window)
layout.addWidget(home)
layout.addWidget(bar)
home.set_drives([OpticalDrive("/a", "Slim Drive", True, "FILM"), OpticalDrive("/b", "Other Drive")])
home.set_shelf([shelf.ShelfEntry(root=Path("/c"), kind="film", title="A Film", author="Someone")])
opened, sought, heard = [], [], []
home.open_shelf_entry.connect(opened.append)
bar.seek.connect(sought.append)
bar.volume_changed.connect(heard.append)
bar.set_position(1_500_000, 6_000_000)
bar.set_volume(40)
window.setGeometry(-4000, -4000, 1100, 800)
window.show()
for _ in range(20):
    app.processEvents()

def walk(element):
    for child in element.accessibilityChildren() or []:
        yield child
        yield from walk(child)

listed = {}
for element in walk(objc.objc_object(c_void_p=int(window.winId()))):
    name = element.accessibilityLabel() or element.accessibilityTitle()
    if element.accessibilityRole() in ("AXButton", "AXSlider") and name:
        listed[name] = element
said = [
    [str(e.accessibilityRole()), str(n), e.accessibilityValue() and str(e.accessibilityValue())]
    for n, e in listed.items()
]
listed["A Film, Film \\u00b7 Someone"].accessibilityPerformAction_("AXPress")
listed["Timeline, 25:00 of 1:40:00"].accessibilityPerformAction_("AXIncrement")
listed["Volume"].accessibilityPerformAction_("AXDecrement")
# Qt holds the button down for a moment, so that the press can be seen.
QTest.qWait(400)
print(json.dumps({"said": said, "opened": opened, "sought": sought, "heard": heard}))
""",
            "cocoa",
        )
    )
    names = [name for _role, name, _value in said["said"]]
    for expected in (
        ["AXButton", "Slim Drive · FILM", None],
        ["AXButton", "Other Drive · empty", None],
        ["AXButton", "A Film, Film · Someone", None],
        ["AXButton", strings.ADD_TO_SHELF, None],
        ["AXSlider", "Timeline, 25:00 of 1:40:00", "25"],
        ["AXSlider", "Volume", "40"],
    ):
        assert expected in said["said"]
    # Read in the order they are on the page.
    assert names.index("Slim Drive · FILM") < names.index("A Film, Film · Someone")
    assert names.index("A Film, Film · Someone") < names.index(strings.OPEN_FOLDER)
    assert said["opened"] == ["/c"]
    assert said["sought"] == [1_560_000]
    assert said["heard"] == [35]


def test_the_two_words_for_the_bars() -> None:
    assert strings.where_in(725_000, 5_530_000) == "Timeline, 12:05 of 1:32:10"
    assert strings.where_in(0, 0) == strings.TIMELINE
