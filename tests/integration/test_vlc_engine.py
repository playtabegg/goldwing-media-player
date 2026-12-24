"""The real engine against real discs.

These are the tests that would have caught every finding in the day-one
spike, so they run whenever a VLC runtime and the generated fixtures are
present, and skip with instructions when they are not.
"""

from __future__ import annotations

import time

import pytest

from tests.rest import rest
from wti_player.engine.base import MediaTarget, NavAction, PlaybackState

pytestmark = [pytest.mark.engine, pytest.mark.media]


def wait_for_playing(engine, seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if engine.state is PlaybackState.PLAYING:
            return True
        if engine.state is PlaybackState.ERROR:
            return False
        rest(0.1)
    return False


def wait_until(condition, seconds: float = 15.0, step: float = 0.15) -> bool:
    """Wait for a thing to become true, rather than sleeping and hoping.

    A fixed sleep followed by an assertion is a test that passes on a fast
    machine and fails on a loaded one, and says nothing either way. How long
    libvlc takes to get a picture moving depends on the decoder, the disc and
    what else the machine is doing.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        rest(step)
    return condition()


class TestBluRay:
    def test_opens_a_bdmv_folder_and_finds_its_titles(self, engine, feature_disc) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        assert wait_for_playing(engine)
        rest(1.0)

        titles = engine.titles()
        assert len(titles) >= 2
        assert any(title.is_menu for title in titles)
        feature = engine.main_feature_title()
        assert feature is not None
        assert titles[feature].duration_ms > 10_000
        assert titles[feature].chapters == 3

    def test_chapters_come_back_where_the_disc_put_them(self, engine, feature_disc) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        assert wait_for_playing(engine)
        rest(1.0)

        feature = engine.main_feature_title()
        marks = engine.chapters(feature)
        assert [round(mark / 1000) for mark in marks] == [0, 4, 8]

    def test_opens_an_iso(self, engine, generated_dir) -> None:
        image = generated_dir / "bd_feature.iso"
        if not image.is_file():
            pytest.skip("run: python tools/make_fixtures.py")

        engine.open(MediaTarget.blu_ray(image))
        assert wait_for_playing(engine)
        rest(1.0)
        assert engine.titles()

    def test_a_menu_disc_reports_an_interactive_title(self, engine, menu_disc) -> None:
        engine.open(MediaTarget.blu_ray(menu_disc))
        assert wait_for_playing(engine)
        rest(1.5)

        titles = engine.titles()
        assert any(title.is_menu and title.is_interactive for title in titles)

    def test_navigating_a_menu_does_not_throw(self, engine, menu_disc) -> None:
        engine.open(MediaTarget.blu_ray(menu_disc))
        assert wait_for_playing(engine)
        rest(1.5)

        for action in (NavAction.DOWN, NavAction.UP, NavAction.RIGHT, NavAction.LEFT):
            engine.navigate(action)
            rest(0.2)
        assert engine.state is PlaybackState.PLAYING

    def test_a_folder_that_is_not_a_disc_errors_rather_than_hanging(
        self, engine, data_disc
    ) -> None:
        engine.open(MediaTarget.blu_ray(data_disc))
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if engine.state in (PlaybackState.ERROR, PlaybackState.ENDED, PlaybackState.STOPPED):
                break
            rest(0.1)
        assert engine.state is not PlaybackState.PLAYING


class TestABluRayMenusButtons:
    """Pressing them, on a disc written now and not one kept from an earlier run."""

    @pytest.fixture
    def on_the_menu(self, engine, feature_disc, generated_dir, tmp_path):
        from tools import make_fixtures

        clip = generated_dir / "bd_menu_clip"
        if not (clip / "BDMV" / "CLIPINF" / "00000.clpi").is_file():
            pytest.skip("run: python tools/make_fixtures.py")
        disc = make_fixtures.assemble_menu_disc(clip, feature_disc, tmp_path / "menu")
        engine.open(MediaTarget.blu_ray(disc))
        assert wait_for_playing(engine)
        rest(3.0)
        assert engine.current_title != 1
        assert engine.duration_ms == 0, "the menu"
        return engine

    def test_play_starts_title_one_and_its_length_is_known(self, on_the_menu) -> None:
        on_the_menu.navigate(NavAction.ACTIVATE)
        assert wait_until(lambda: on_the_menu.current_title == 1, 20)
        assert wait_until(lambda: on_the_menu.duration_ms > 10_000, 5)
        assert len(on_the_menu.chapters()) == 3
        assert on_the_menu.position_ms < 4_000

    def test_chapter_two_starts_at_chapter_two(self, on_the_menu) -> None:
        on_the_menu.navigate(NavAction.DOWN)
        rest(0.5)
        on_the_menu.navigate(NavAction.ACTIVATE)
        assert wait_until(lambda: on_the_menu.current_title == 1, 20)
        assert wait_until(lambda: on_the_menu.duration_ms > 10_000, 5)
        # The mark is at 4 s and the film is 12 s long.
        assert wait_until(lambda: on_the_menu.position_ms >= 3_000, 2)

    def test_the_film_ends_at_the_top_menu(self, on_the_menu) -> None:
        on_the_menu.navigate(NavAction.ACTIVATE)
        assert wait_until(lambda: on_the_menu.current_title == 1, 20)
        assert wait_until(lambda: on_the_menu.current_title == 0, 40)
        assert on_the_menu.duration_ms == 0


class TestErrorText:
    def test_a_missing_disc_is_explained_in_words_a_person_would_use(
        self, engine, tmp_path
    ) -> None:
        messages: list[str] = []
        engine.add_listener(
            lambda event: messages.append(event.message) if event.message else None
        )
        engine.open(MediaTarget.blu_ray(tmp_path / "not-here"))

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not messages:
            rest(0.1)
        assert messages, "an unopenable disc must say something"
        assert "stack" not in messages[0].lower()
        assert messages[0][0].isupper()


class TestMainFeature:
    def test_first_play_is_not_mistaken_for_the_feature(self, engine, menu_disc) -> None:
        # libbluray reports First Play as a title carrying the menu clip's
        # length. On a disc whose menu is longer than its film — which every
        # test disc is — the naive "longest title" answer picks the menu.
        engine.open(MediaTarget.blu_ray(menu_disc))
        assert wait_for_playing(engine)
        rest(1.5)

        titles = engine.titles()
        feature = engine.main_feature_title()
        assert feature is not None
        chosen = next(title for title in titles if title.number == feature)
        assert not chosen.is_menu
        assert not chosen.is_interactive


class TestDvd:
    """DVD playback with no DVD engine and no descrambler anywhere.

    The structure comes from our own IFO reader; the video is the VOB files,
    handed to libvlc as the single program stream they are. These tests run
    against the DVD-plugin-free plugin set, which is the point.
    """

    def test_a_dvd_title_plays_from_its_vob_files(self, engine, dvd_disc) -> None:
        from wti_player.formats import ifo

        disc = ifo.read(dvd_disc)
        title = disc.main_feature
        assert title is not None
        vobs = disc.vob_files(title)
        assert vobs

        engine.open(MediaTarget.dvd_title(vobs))
        assert wait_for_playing(engine)

        assert wait_until(lambda: engine.duration_ms > 5_000), engine.duration_ms
        assert wait_until(lambda: engine.position_ms > 0), "the clock never advanced"

    @staticmethod
    def as_the_player_opens_it(disc, number: int) -> MediaTarget:
        from wti_player.ui.track_names import streams_of

        title = disc.title(number)
        return MediaTarget.dvd_title(
            disc.vob_files(title),
            sectors=title.sectors, streams=streams_of(title), places=title.places,
        )

    def test_a_film_in_two_files_plays_on_from_one_to_the_next(
        self, engine, dvd_disc, tmp_path
    ) -> None:
        """A DVD splits a film every gigabyte. It used to end at the end of the first file."""
        (whole,) = (dvd_disc / "VIDEO_TS").glob("VTS_01_1.VOB")
        data = whole.read_bytes()
        seam = len(data) // 2048 * 2 // 5 * 2048
        halves = [tmp_path / "VTS_01_1.VOB", tmp_path / "VTS_01_2.VOB"]
        halves[0].write_bytes(data[:seam])
        halves[1].write_bytes(data[seam:])
        heard = []
        engine.add_listener(lambda event: heard.append(event.state))

        engine.open(MediaTarget.dvd_title(halves))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.position_ms > 6_000), engine.position_ms
        assert PlaybackState.ENDED not in heard
        assert wait_until(lambda: PlaybackState.ENDED in heard)

    def test_back_to_the_very_beginning_from_near_the_end(self, engine, dvd_disc) -> None:
        """libvlc looks for the beginning a little before it, and takes that for the end."""
        from wti_player.formats import ifo

        heard = []
        engine.add_listener(lambda event: heard.append(event.state))
        engine.open(self.as_the_player_opens_it(ifo.read(dvd_disc), 1))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.position_ms > 0)
        engine.seek(7_000)
        assert wait_until(lambda: engine.position_ms > 7_300)
        engine.seek(0)
        assert wait_until(lambda: 200 < engine.position_ms < 3_000), engine.position_ms
        assert PlaybackState.ENDED not in heard

    def test_a_jump_under_a_pause_says_where_it_went(self, engine, dvd_disc) -> None:
        from wti_player.formats import ifo

        engine.open(self.as_the_player_opens_it(ifo.read(dvd_disc), 1))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.position_ms > 500)
        engine.pause()
        assert wait_until(lambda: engine.state is PlaybackState.PAUSED)
        for place in (6_000, 2_000, 4_000):
            engine.seek(place)
            assert wait_until(lambda place=place: engine.position_ms == place)
            rest(0.6)
            assert engine.position_ms == place
        engine.play()
        assert wait_until(lambda: engine.state is PlaybackState.PLAYING)
        assert wait_until(lambda: engine.position_ms > 4_200)
        assert engine.position_ms < 6_500

    def test_a_dvd_is_read_well_ahead(self, engine, dvd_disc, monkeypatch) -> None:
        """A drive that has to spin up again must not be heard.

        libvlc's plugin ``prefetch`` does this. Without it only half a second of
        sound is held in reserve, and a drive that waits for one second is silence.
        """
        from wti_player.engine.pieces import Pieces
        from wti_player.formats import ifo

        read, found = Pieces.read, []

        def counted(pieces, count):
            helping = read(pieces, count)
            found.append(len(helping or b""))
            return helping

        monkeypatch.setattr(Pieces, "read", counted)
        engine.open(self.as_the_player_opens_it(ifo.read(dvd_disc), 1))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.position_ms > 300)
        assert engine.position_ms < 3_000
        # All of this short film, before a third of it has played.
        assert sum(found) > engine._pieces.size * 0.9

    def test_two_quick_jumps_add_up(self, engine, dvd_disc) -> None:
        from wti_player.formats import ifo

        engine.open(self.as_the_player_opens_it(ifo.read(dvd_disc), 1))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.position_ms > 300)
        engine.seek(1_000)
        assert wait_until(lambda: engine.position_ms == 1_000)
        for place in (2_500, 4_000):
            engine.seek(engine.position_ms + 1_500)
            assert wait_until(lambda place=place: engine.position_ms == place, seconds=0.2)
        assert wait_until(lambda: engine.position_ms > 4_000)
        assert engine.position_ms < 5_500

    @pytest.mark.parametrize("short_one_first", [False, True])
    def test_a_title_of_two_videos_keeps_the_time(
        self, engine, dvd_disc, pages_dvd, short_one_first
    ) -> None:
        """Each has its own clock. libvlc took the length of one for that of both."""
        from wti_player.formats import ifo

        parts = [(ifo.read(dvd_disc), 1), (ifo.read(pages_dvd), 2)]
        parts = parts[::-1] if short_one_first else parts
        files, sectors, places = [], [], []
        time = place = counted = 0
        for disc, number in parts:
            title = disc.title(number)
            (file,) = disc.vob_files(title)
            files.append(file)
            sectors += [(first + counted, last + counted) for first, last in title.sectors]
            places += [(time + ms, place + before) for ms, before in title.places[:-1]]
            time, place = time + title.places[-1][0], place + title.places[-1][1]
            counted += file.stat().st_size // 2048
        heard = []
        engine.add_listener(lambda event: heard.append(event.state))
        engine.open(
            MediaTarget.dvd_title(
                files, sectors=sectors, streams=(0x80,), places=(*places, (time, place))
            )
        )
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.duration_ms > 0)
        assert abs(engine.duration_ms - time) < 200
        engine.seek(4_000)
        assert wait_until(lambda: 3_500 < engine.position_ms < 5_500), engine.position_ms
        engine.seek(engine.position_ms + 2_000)
        assert wait_until(lambda: 5_300 < engine.position_ms < 7_500), engine.position_ms
        assert PlaybackState.ENDED not in heard
        assert wait_until(lambda: PlaybackState.ENDED in heard)

    def test_a_title_that_shares_its_file_ends_at_its_own_end(self, engine, pages_dvd) -> None:
        from wti_player.formats import ifo

        disc = ifo.read(pages_dvd)
        assert len(disc.vob_files(disc.title(1))) == 1
        for title in disc.titles:
            heard = []
            engine.add_listener(lambda event, heard=heard: heard.append(event.state))
            engine.open(self.as_the_player_opens_it(disc, title.number))
            assert wait_for_playing(engine)
            assert wait_until(lambda: engine.duration_ms > 0)
            assert abs(engine.duration_ms - title.duration_ms) < 200
            assert wait_until(lambda heard=heard: PlaybackState.ENDED in heard)

    def test_its_subtitles_are_known_before_the_first_line(self, engine, pages_dvd) -> None:
        """There is none in this file at all, and the disc says that there are two."""
        from wti_player.formats import ifo
        from wti_player.ui.track_names import named

        disc = ifo.read(pages_dvd)
        film = disc.title(1)
        engine.open(self.as_the_player_opens_it(disc, 1))
        assert wait_for_playing(engine)
        assert wait_until(lambda: len(engine.subtitle_tracks()) == 5, step=0.05)
        lines = named(engine.subtitle_tracks(), film.subtitles)
        assert [track.name for track in lines] == ["Subtitles off", "English", "Japanese"]
        sounds = named(engine.audio_tracks(), film.audio)
        assert [track.name for track in sounds] == ["Audio off", "English"]

    def test_seeking_to_a_chapter_lands_where_the_ifo_said(self, engine, dvd_disc) -> None:
        from wti_player.formats import ifo

        disc = ifo.read(dvd_disc)
        title = disc.main_feature
        engine.open(MediaTarget.dvd_title(disc.vob_files(title)))
        assert wait_for_playing(engine)
        rest(1.5)

        second_chapter = title.chapters_ms[1]
        engine.seek(second_chapter)
        assert wait_until(
            lambda: abs(engine.position_ms - second_chapter) < 1500
        ), f"seeking to {second_chapter} landed at {engine.position_ms}"
