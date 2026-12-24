"""The window and the pages of a DVD's menu: turning them, and what comes after a title.

The engine here plays nothing and writes down what it was asked for. The same
walk with libvlc is in ``tests/integration/test_window_and_engine.py``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from tests.fixtures.authoring import pages
from wti_player import repairs, strings
from wti_player.engine.base import EngineTitle, PlaybackState, Track
from wti_player.engine.fake import FakeDisc, FakeEngine
from wti_player.formats import dvd_vm as vm
from wti_player.inputs.actions import PlayerAction
from wti_player.optical.drives import DriveWatcher, FakeScanner
from wti_player.optical.reader import ImmediateReader
from wti_player.ui import main_window
from wti_player.ui.main_window import MainWindow
from wti_player.ui.prefs import MemoryPreferences
from wti_player.ui.transport import Mode


@pytest.fixture(autouse=True)
def _repairs_on(monkeypatch):
    monkeypatch.setattr(repairs, "ON", True)


class HeldReader(ImmediateReader):
    """Reads at once, until it is told to take its time."""

    def __init__(self) -> None:
        super().__init__()
        self.slow = False
        self.held: list = []

    def run(self, label, work, done) -> None:
        if not self.slow:
            super().run(label, work, done)
            return
        self.held.append(lambda: done(work()))

    def cancel(self) -> None:
        super().cancel()
        self.held.clear()

    def finish(self) -> None:
        self.held.pop(0)()


@pytest.fixture
def disc(tmp_path):
    return pages.write(tmp_path / "disc")


@pytest.fixture
def window(qapp, disc):
    # One file and no titles of its own, which is all libvlc sees of a DVD.
    made = MainWindow(
        FakeEngine(FakeDisc(titles=[EngineTitle(0, "The files", 3000)])),
        watcher=DriveWatcher(FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=HeldReader(),
        prefs=MemoryPreferences(),
        auto_play=True,
    )
    made.open_path(disc)
    pump(qapp)
    yield made
    made.close()


def pump(qapp) -> None:
    for _ in range(6):
        qapp.processEvents()


def chain(window) -> int:
    assert window._dvd_menu is not None, "no menu is up"
    return window._dvd_menu.page.place.number


def lit(window) -> int:
    return window._dvd_menu.menu.navigator.selected


def choose(window, button: int) -> None:
    """Go to a button, and press it."""
    while lit(window) != button:
        before = lit(window)
        window.do(PlayerAction.DOWN if button > before else PlayerAction.UP)
        assert lit(window) != before, f"there is no button {button}"
    window.do(PlayerAction.ACTIVATE)


def run_out(window, qapp) -> None:
    """What is playing comes to its end."""
    window.engine.finish()
    pump(qapp)


class TestTurningThePages:
    def test_chapters_and_back(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        assert (chain(window), lit(window)) == (pages.ROOT, 1)
        choose(window, 2)
        assert (chain(window), lit(window)) == (pages.CHAPTERS, 1)
        choose(window, 4)
        assert (chain(window), lit(window)) == (pages.ROOT, 2)
        assert not window.banner.message()

    def test_each_page_plays_its_own_part_of_the_file(self, window) -> None:
        window.do(PlayerAction.TOP_MENU)
        first = window.engine.opened[-1]
        choose(window, 2)
        second = window.engine.opened[-1]
        assert first.source == second.source
        assert first.sectors and second.sectors and first.sectors != second.sectors

    def test_the_picture_that_is_up_stays_until_the_next_one_comes(self, window, qapp) -> None:
        """No stop between two pages: that would be a black picture for a moment."""
        window.do(PlayerAction.TOP_MENU)
        before, buffer = window._dvd_menu, window._dvd_menu.buffer
        stops: list[int] = []
        window.engine.stop = lambda: stops.append(1)
        choose(window, 2)
        assert not stops
        assert window._dvd_menu is not before and not before.active
        assert window._dvd_menu.buffer is buffer
        # The new buttons are for the new picture.
        assert window.menu_surface.navigator is not window._dvd_menu.menu.navigator
        window.menu_surface.frame_ready.emit()
        pump(qapp)
        assert window.menu_surface.navigator is window._dvd_menu.menu.navigator

    def test_a_late_picture_of_the_page_before_does_not_count(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        window.engine.picture_is_new = False
        choose(window, 2)
        window.menu_surface.frame_ready.emit()
        pump(qapp)
        assert window.menu_surface.navigator is not window._dvd_menu.menu.navigator
        window.engine.picture_is_new = True
        window.menu_surface.frame_ready.emit()
        pump(qapp)
        assert window.menu_surface.navigator is window._dvd_menu.menu.navigator

    def test_a_chapter_starts_there(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        choose(window, 2)
        choose(window, 2)
        assert window._dvd_menu is None
        assert window._dvd_title.number == pages.FILM
        assert window._pending_seek_ms == 1000

    def test_a_choice_outlives_the_film(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        choose(window, 3)
        assert chain(window) == pages.ON
        choose(window, 1)
        assert chain(window) == pages.OFF
        choose(window, 3)
        choose(window, 1)
        assert window._dvd_menu is None
        window.do(PlayerAction.TOP_MENU)
        choose(window, 3)
        assert chain(window) == pages.OFF

    def test_and_is_forgotten_with_the_disc(self, window, tmp_path, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        choose(window, 3)
        choose(window, 1)
        window.open_path(pages.write(tmp_path / "another"))
        pump(qapp)
        window.do(PlayerAction.TOP_MENU)
        choose(window, 3)
        assert chain(window) == pages.ON

    def test_a_page_the_disc_cannot_show_leaves_the_one_that_is_up(self, window, disc) -> None:
        window.do(PlayerAction.TOP_MENU)
        session = window._dvd_menu
        vob = disc / "VIDEO_TS" / "VTS_01_0.VOB"
        vob.write_bytes(vob.read_bytes()[: 3 * 2048])
        choose(window, 2)
        assert window._dvd_menu is session
        assert window.transport.mode is Mode.MENU
        assert window.banner.message()


class TestASlowDisc:
    def test_the_bar_says_so_only_when_it_takes_long(self, window, qapp, monkeypatch) -> None:
        window.do(PlayerAction.TOP_MENU)
        later: list = []
        monkeypatch.setattr(
            main_window.QTimer, "singleShot", lambda ms, call: later.append((ms, call))
        )
        window.reader.slow = True
        choose(window, 2)
        assert window.transport.mode is Mode.MENU
        ((when, say_so),) = later
        assert when == main_window.SLOW_PAGE_MS
        say_so()
        assert window.transport.mode is Mode.READING
        assert chain(window) == pages.ROOT
        window.reader.finish()
        assert window.transport.mode is Mode.MENU
        assert chain(window) == pages.CHAPTERS

    @pytest.mark.parametrize("way", ["leave", "home", "eject"])
    def test_a_page_nobody_wants_any_more_does_not_come_up(self, window, qapp, way) -> None:
        window.do(PlayerAction.TOP_MENU)
        window.reader.slow = True
        choose(window, 2)
        page = window.reader.held[0]
        if way == "leave":
            window.leave_dvd_menu()
        elif way == "home":
            window.show_welcome()
        else:
            window.eject()
        page()
        pump(qapp)
        assert window._dvd_menu is None
        assert window.stack.currentWidget() is not window.menu_surface
        assert window.transport.mode is not Mode.READING

    def test_the_second_press_is_the_one_that_counts(self, window) -> None:
        window.do(PlayerAction.TOP_MENU)
        window.reader.slow = True
        choose(window, 2)
        choose(window, 3)
        window.reader.finish()
        assert chain(window) == pages.ROOT
        window.reader.finish()
        assert chain(window) == pages.ON


class TestAPageThatRunsOut:
    @pytest.fixture
    def clips(self, window, qapp):
        window.do(PlayerAction.TOP_MENU)
        choose(window, 5)
        return window

    def test_the_scene_leads_to_the_buttons(self, clips, qapp) -> None:
        assert clips._dvd_menu.page.first == 1
        assert not clips._dvd_menu.menu.navigator.active
        run_out(clips, qapp)
        assert (chain(clips), clips._dvd_menu.page.first, lit(clips)) == (pages.CLIPS, 2, 1)

    def test_and_they_go_round_with_the_lit_one_left_alone(self, clips, qapp, monkeypatch) -> None:
        run_out(clips, qapp)
        clips.do(PlayerAction.DOWN)
        session, opened = clips._dvd_menu, len(clips.engine.opened)
        session._began -= 60
        run_out(clips, qapp)
        assert clips._dvd_menu is session
        assert lit(clips) == 2
        assert len(clips.engine.opened) == opened + 1

    def test_a_press_meanwhile_comes_first(self, clips, qapp) -> None:
        run_out(clips, qapp)
        clips.reader.slow = True
        run_out(clips, qapp)  # Going round, and the disc is being asked how.
        choose(clips, 3)
        asked, pressed = clips.reader.held
        asked()
        assert chain(clips) == pages.CLIPS
        pressed()
        assert (chain(clips), lit(clips)) == (pages.ROOT, 5)

    def test_one_that_stands_for_a_while_does(self, window, tmp_path, qapp, monkeypatch) -> None:
        window.open_path(
            pages.write_one_page(tmp_path / "one", after=(pages.play(1),), still=20)
        )
        pump(qapp)
        window.do(PlayerAction.TOP_MENU)
        waits: list = []
        monkeypatch.setattr(
            main_window.QTimer, "singleShot", lambda wait, then: waits.append((wait, then))
        )
        run_out(window, qapp)
        assert window._dvd_menu is not None
        [(_wait, then)] = [each for each in waits if each[0] == 20_000]
        then()
        pump(qapp)
        assert window._dvd_menu is None
        assert window.engine.state is PlaybackState.PLAYING

    def test_a_picture_that_stays_stays(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        opened = len(window.engine.opened)
        run_out(window, qapp)
        assert len(window.engine.opened) == opened
        assert chain(window) == pages.ROOT
        window.do(PlayerAction.DOWN)
        assert lit(window) == 2


class TestAfterATitle:
    def test_the_menu_comes_with_play_lit(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        window.do(PlayerAction.DOWN)
        window.leave_dvd_menu()
        pump(qapp)
        run_out(window, qapp)
        assert (chain(window), lit(window)) == (pages.ROOT, 1)
        assert window.stack.currentWidget() is window.menu_surface

    def test_play_all_plays_all(self, window, qapp) -> None:
        window.do(PlayerAction.TOP_MENU)
        choose(window, 4)
        pump(qapp)
        assert window._dvd_title.number == pages.FIRST_CLIP
        run_out(window, qapp)
        assert window._dvd_title.number == pages.SECOND_CLIP
        assert window.engine.state is PlaybackState.PLAYING
        assert window._dvd_menu is None
        run_out(window, qapp)
        assert (chain(window), lit(window)) == (pages.ROOT, 4)

    def test_play_on_that_menu_is_the_film_from_its_beginning(self, window, qapp) -> None:
        run_out(window, qapp)
        window.do(PlayerAction.ACTIVATE)
        pump(qapp)
        assert window._dvd_menu is None
        assert window.engine.state is PlaybackState.PLAYING
        assert window._pending_seek_ms == 0

    def test_a_disc_that_takes_its_time_does_not_take_over_what_is_played_next(
        self, window, qapp
    ) -> None:
        window.reader.slow = True
        run_out(window, qapp)
        asked = window.reader.held[0]
        window.play_title(pages.SECOND_CLIP)
        pump(qapp)
        asked()
        pump(qapp)
        assert window._dvd_menu is None
        assert window._dvd_title.number == pages.SECOND_CLIP
        assert window.engine.state is PlaybackState.PLAYING

    def test_play_while_the_disc_is_asked_is_the_film_again(self, window, qapp) -> None:
        window.reader.slow = True
        run_out(window, qapp)
        window.do(PlayerAction.PLAY_PAUSE)
        while window.reader.held:
            window.reader.finish()
        pump(qapp)
        assert window._dvd_menu is None
        assert window.engine.state is PlaybackState.PLAYING

    def test_a_disc_is_told_which_one_it_was_without_a_menu_before(
        self, window, tmp_path, qapp
    ) -> None:
        """The film started by itself, so nothing is remembered yet."""
        ending = pages.commands(
            pages.link(2, when=(pages.SET_TITLE, 1)),
            pages.link(3, when=(pages.SET_TITLE, 2)),
            pages.call_root(),
        )
        one = pages.film(after=(pages.link(4),))
        window.open_path(pages.disc_with(tmp_path / "one", one, one, one, ending, named=3))
        pump(qapp)
        window.play_title(3)
        assert window._dvd_memory is None
        run_out(window, qapp)
        assert window._dvd_menu is not None
        window.leave_dvd_menu(resume=False)
        window.play_title(1)
        played = []
        while window._dvd_menu is None:
            played.append(window._dvd_title.number)
            run_out(window, qapp)
        assert played == [1, 2, 3]

    def test_a_title_with_only_commands_is_nothing_to_play(self, window, tmp_path, qapp) -> None:
        way = pages.commands(pages.play(2))
        window.open_path(pages.disc_with(tmp_path / "one", way, pages.film(), named=2))
        pump(qapp)
        assert [title.number for title in window.profile.titles] == [2]
        assert window._dvd_title.number == 2
        opened = len(window.engine.opened)
        assert not window.play_title(1)
        assert len(window.engine.opened) == opened
        window.do(PlayerAction.TOP_MENU)
        window.do(PlayerAction.ACTIVATE)  # "jump title 1", which leads on.
        pump(qapp)
        assert window._dvd_menu is None
        assert window._dvd_title.number == 2
        assert len(window.engine.opened) == opened + 2

    def test_the_end_of_what_was_left_is_not_the_films(self, window, disc, qapp) -> None:
        """An album's last track ends, and the DVD is opened before the window hears of it."""
        window.engine.finish()  # On its way, from another thread.
        window.open_path(disc)
        opened = len(window.engine.opened)
        pump(qapp)
        assert window._dvd_menu is None
        assert window.engine.state is PlaybackState.PLAYING
        assert len(window.engine.opened) - opened <= 1
        window.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert window._dvd_menu is not None

    def test_a_disc_that_says_nothing_shows_its_menu_as_before(self, window, tmp_path, qapp) -> None:
        window.open_path(pages.write_one_page(tmp_path / "one", commands=(pages.play(1),)))
        pump(qapp)
        run_out(window, qapp)
        assert window._dvd_menu is not None
        assert window.transport.mode is Mode.MENU


class TestSoundAndSubtitles:
    """The names in the two boxes, and the choice made on the disc's own page."""

    @pytest.fixture
    def film(self, window, qapp):
        window.engine.disc.audio = [Track(-1, "Audio off"), Track(0, "Track 1", 0x80)]
        window.engine.disc.subtitles = [
            Track(-1, "Subtitles off"), Track(1, "Track 1", 0x20), Track(2, "Track 2", 0x22),
            Track(3, "Track 3", 0x21), Track(4, "Track 4", 0x23),
        ]
        return window

    def names(self, box) -> list[str]:
        return [box.itemText(row) for row in range(box.count())]

    def test_they_are_named_and_the_copies_are_not_offered(self, film, qapp) -> None:
        film.play_title(pages.FILM)
        pump(qapp)
        assert self.names(film.transport._audio) == ["Audio off", "English"]
        assert self.names(film.transport._subtitles) == ["Subtitles off", "English", "Japanese"]

    def test_the_engine_is_told_of_them_and_of_the_titles_own_part(self, film) -> None:
        film.play_title(pages.SECOND_CLIP)
        title, target = film._dvd_title, film.engine.opened[-1]
        assert target.sectors == title.sectors and target.sectors[0][0] > 0
        assert target.places == title.places
        assert target.streams == (0x80,)
        # It begins where it begins, and is not looked for in the whole file.
        assert title.start_ms == 0
        assert film._pending_seek_ms == 0

    def test_nothing_chosen_changes_nothing(self, film, qapp) -> None:
        film.play_title(pages.FILM)
        pump(qapp)
        assert film.engine.selected_audio is None
        assert film.engine.selected_subtitle is None

    def test_what_was_chosen_in_the_menu_is_on_in_the_film(self, film, qapp) -> None:
        film.do(PlayerAction.TOP_MENU)
        film._dvd_menu.menu.navigator.registers.system[vm.SPRM_SUBTITLE_STREAM] = 0x41
        film._dvd_menu.menu.navigator.registers.system[vm.SPRM_AUDIO_STREAM] = 0
        choose(film, 1)
        pump(qapp)
        assert film._dvd_menu is None
        assert film.engine.selected_subtitle == 2
        assert film.engine.selected_audio == 0

    def test_it_is_put_on_once(self, film, qapp) -> None:
        self.test_what_was_chosen_in_the_menu_is_on_in_the_film(film, qapp)
        film.engine.selected_subtitle = None
        film._show_tracks()
        assert film.engine.selected_subtitle is None

    def test_it_is_on_again_after_stop_and_play(self, film, qapp) -> None:
        self.test_what_was_chosen_in_the_menu_is_on_in_the_film(film, qapp)
        film.do(PlayerAction.STOP)
        film.engine.selected_subtitle = None
        film.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        film._show_tracks()
        assert film.engine.selected_subtitle == 2

    def test_what_is_chosen_in_the_box_is_what_the_disc_remembers(self, film, qapp) -> None:
        self.test_what_was_chosen_in_the_menu_is_on_in_the_film(film, qapp)
        film.transport.subtitle_track_chosen.emit(1)
        assert vm.chosen_subtitles(film._dvd_memory.system) == 0
        film.transport.subtitle_track_chosen.emit(-1)
        assert vm.chosen_subtitles(film._dvd_memory.system) is None
        film.do(PlayerAction.TOP_MENU)
        choose(film, 3)
        assert chain(film) == pages.OFF

    def test_what_was_chosen_before_the_first_menu_is_still_on_after_it(self, film, qapp) -> None:
        """A DVD starts with its film, so that is where most people choose."""
        film.play_title(pages.FILM)
        pump(qapp)
        assert film._dvd_memory is None
        film.transport.subtitle_track_chosen.emit(2)
        film.do(PlayerAction.TOP_MENU)
        # The disc itself would have English ones on.
        assert vm.chosen_subtitles(film._dvd_menu.memory.system) == 1
        film.engine.selected_subtitle = None
        film.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert film._dvd_menu is None
        assert film.engine.selected_subtitle == 2

    def test_and_after_stop_and_play(self, film, qapp) -> None:
        film.play_title(pages.FILM)
        pump(qapp)
        film.transport.subtitle_track_chosen.emit(2)
        film.do(PlayerAction.STOP)
        film.engine.selected_subtitle = None
        film.do(PlayerAction.PLAY_PAUSE)
        pump(qapp)
        film._show_tracks()
        assert film.engine.selected_subtitle == 2

    def test_and_in_the_title_that_comes_next(self, film, qapp) -> None:
        film.play_title(pages.FILM)
        pump(qapp)
        film.transport.subtitle_track_chosen.emit(2)
        run_out(film, qapp)
        assert vm.chosen_subtitles(film._dvd_menu.memory.system) == 1

    def test_but_not_on_the_next_disc(self, film, tmp_path, qapp) -> None:
        film.play_title(pages.FILM)
        film.transport.subtitle_track_chosen.emit(2)
        film.open_path(pages.write(tmp_path / "another"))
        pump(qapp)
        film.do(PlayerAction.TOP_MENU)
        assert vm.chosen_subtitles(film._dvd_menu.memory.system) == 0

    def test_an_engine_that_learns_them_late(self, film, qapp) -> None:
        """And the sounds a moment before the subtitles, as libvlc does."""
        late, film.engine.disc.subtitles = film.engine.disc.subtitles, []
        film.do(PlayerAction.TOP_MENU)
        film._dvd_menu.menu.navigator.registers.system[vm.SPRM_SUBTITLE_STREAM] = 0x40
        choose(film, 1)
        pump(qapp)
        assert film.engine.selected_subtitle is None
        film.engine.disc.subtitles = late
        film._show_tracks()
        assert film.engine.selected_subtitle == 1


class TestAMenuThatIsOnlyAWay:
    @pytest.fixture
    def short(self, window, tmp_path, qapp):
        window.open_path(pages.write_one_page(tmp_path / "one", before=(pages.play(1),)))
        pump(qapp)
        return window

    def test_the_film_that_is_on_is_not_started_over(self, short) -> None:
        opened = len(short.engine.opened)
        short.do(PlayerAction.TOP_MENU)
        assert len(short.engine.opened) == opened
        assert short.banner.message() == strings.NO_DVD_MENU
        assert short.transport.mode is Mode.PLAYBACK

    def test_and_after_stop_it_plays(self, short, qapp) -> None:
        short.do(PlayerAction.STOP)
        short.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert short.engine.state is PlaybackState.PLAYING

    def test_at_the_end_the_film_does_not_start_itself_again(self, short, qapp) -> None:
        opened = len(short.engine.opened)
        run_out(short, qapp)
        assert len(short.engine.opened) == opened
        assert short.banner.message() == strings.TITLE_ENDED
        assert short.transport.mode is Mode.PLAYBACK
        assert not short.panel.isHidden()

    def test_and_does_when_somebody_wants_it(self, short, qapp) -> None:
        for way in (PlayerAction.PLAY_PAUSE, PlayerAction.TOP_MENU):
            run_out(short, qapp)
            assert short.engine.state is not PlaybackState.PLAYING
            short.do(way)
            pump(qapp)
            assert short.engine.state is PlaybackState.PLAYING


class TestAMenuThatGoesOnToTheFilmByItself:
    """Once it has been shown to its end. Nobody has pressed anything."""

    def disc(self, window, qapp, tmp_path, *buttons: bytes):
        window.open_path(
            pages.write_one_page(
                tmp_path / "one", commands=buttons, after=(pages.play(1),), still=0
            )
        )
        pump(qapp)
        run_out(window, qapp)
        assert window._dvd_menu is not None
        return window, len(window.engine.opened)

    def test_one_with_buttons_stays_up(self, window, tmp_path, qapp) -> None:
        shown, opened = self.disc(window, qapp, tmp_path, pages.play(1))
        shown._dvd_menu._began -= 60
        run_out(shown, qapp)
        assert shown._dvd_menu is not None
        assert len(shown.engine.opened) == opened + 1  # Its own video, once more.
        shown.do(PlayerAction.ACTIVATE)
        pump(qapp)
        assert shown._dvd_menu is None
        assert shown.engine.state is PlaybackState.PLAYING

    def test_one_without_leaves(self, window, tmp_path, qapp) -> None:
        shown, opened = self.disc(window, qapp, tmp_path)
        run_out(shown, qapp)
        assert shown._dvd_menu is None
        assert len(shown.engine.opened) == opened
        assert shown.banner.message() == strings.TITLE_ENDED
        assert shown.stack.currentWidget() is shown.player_page

    def test_one_that_presses_its_own_button_stays_up_too(self, window, tmp_path, qapp) -> None:
        window.open_path(
            pages.write_one_page(tmp_path / "one", commands=(pages.play(1),), activated=1)
        )
        pump(qapp)
        assert window.engine.state is PlaybackState.PLAYING
        for _ in range(3):
            run_out(window, qapp)
            assert window._dvd_menu is not None
            opened = len(window.engine.opened)
            window.do(PlayerAction.ACTIVATE)  # Now there is somebody.
            pump(qapp)
            assert len(window.engine.opened) == opened + 1
            assert window._dvd_menu is None
        window.do(PlayerAction.STOP)
        window.do(PlayerAction.TOP_MENU)
        pump(qapp)
        assert window.engine.state is PlaybackState.PLAYING

    def test_and_a_menu_that_was_asked_for_may(self, window, tmp_path, qapp) -> None:
        shown, _opened = self.disc(window, qapp, tmp_path)
        shown.do(PlayerAction.STOP)
        shown.leave_dvd_menu(resume=False)
        shown.do(PlayerAction.TOP_MENU)
        run_out(shown, qapp)
        assert shown._dvd_menu is None
        assert shown.engine.state is PlaybackState.PLAYING


def test_the_disc_is_told_which_title_was_on(window, qapp) -> None:
    window.play_title(pages.SECOND_CLIP)
    window.do(PlayerAction.TOP_MENU)
    window.leave_dvd_menu()
    memory = window._disc_memory()
    assert memory.system[vm.SPRM_TITLE] == pages.SECOND_CLIP


def test_with_the_repairs_off_nothing_of_this_happens(window, qapp, monkeypatch) -> None:
    monkeypatch.setattr(repairs, "ON", False)
    window.do(PlayerAction.TOP_MENU)
    assert window._dvd_menu.page is None
    assert "VTS_01_0.VOB" in window.engine.opened[-1].options[0]
