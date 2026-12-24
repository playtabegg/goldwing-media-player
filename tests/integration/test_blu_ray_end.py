"""A Blu-ray that runs out, played by the real engine.

``bd_feature`` is what tsMuxeR makes and nothing else, so it has no menu to go
back to. Its film used to end with the engine still saying "playing", one
processor core at full tilt, and no end reported to anybody. A film whose file
is cut short did the same in the middle.
"""

from __future__ import annotations

import shutil
import threading
import time

import pytest

from tests.fixtures.authoring import bdmv, hdmv
from tests.integration.test_vlc_engine import wait_for_playing, wait_until
from tests.rest import rest
from wti_player import repairs
from wti_player.engine.base import MediaTarget, NavAction, PlaybackState
from wti_player.engine.thread_work import naps
from wti_player.formats import clpi

pytestmark = [
    pytest.mark.engine,
    pytest.mark.media,
    pytest.mark.skipif(
        not repairs.ON, reason="the repairs are off, so a Blu-ray's end is not looked for"
    ),
]


@pytest.fixture
def heard(engine) -> list[tuple[PlaybackState, str]]:
    events: list[tuple[PlaybackState, str]] = []
    engine.add_listener(
        lambda event: events.append((event.state, threading.current_thread().name))
    )
    return events


def states(heard) -> list[PlaybackState]:
    return [state for state, _who in heard]


def near_the_end(engine, before_ms: int) -> None:
    """Skip to ``before_ms`` short of the end, once there is somewhere to skip to."""
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.duration_ms > 10_000)
    engine.seek(engine.duration_ms - before_ms)


def held_picture(disc, copy):
    """The same disc, told to hold its last frame until somebody does something."""
    shutil.copytree(disc, copy)
    for playlist in copy.rglob("*.mpls"):
        data = bytearray(playlist.read_bytes())
        # The list's address, then its length, two reserved bytes and two
        # counts; in the first item, the mode follows its names and times.
        first_item = int.from_bytes(data[8:12], "big") + 10
        data[first_item + 31] = 2
        playlist.write_bytes(bytes(data))
    return copy


def cut_short(disc, copy, share: float):
    """The same disc with only the first ``share`` of its film on it."""
    shutil.copytree(disc, copy)
    for film in copy.rglob("*.m2ts"):
        with film.open("r+b") as file:
            file.truncate(int(film.stat().st_size * share) // 6144 * 6144)
    return copy


def pictures_on_the_way(disc, root):
    """The same film as one that stops for two and for five seconds, and goes on."""
    clip = clpi.read(disc / "BDMV" / "CLIPINF" / "00000.clpi")
    streams = (
        bdmv.StreamSpec(pid=0x1011, coding_type=bdmv.CODING_H264, format_rate=0x51),
        bdmv.StreamSpec(pid=0x1100, coding_type=bdmv.CODING_AC3, language="eng", format_rate=0x31),
    )
    places = [clip.presentation_start + second * 45000 for second in (0, 2, 4)]
    items = [
        bdmv.PlayItemSpec(
            clip_id="00000",
            in_time=start,
            out_time=stop,
            streams=streams,
            still_mode=1 if held else 0,
            still_seconds=held,
        )
        for start, stop, held in zip(
            places, (*places[1:], clip.presentation_end), (2, 5, 0), strict=True
        )
    ]
    play = bdmv.MovieObjectSpec(commands=(hdmv.cmd_play_playlist(0),))
    files = {
        "BDMV/index.bdmv": bdmv.build_index(first_play=0, top_menu=0, titles=[0]),
        "BDMV/MovieObject.bdmv": bdmv.build_movie_objects([play]),
        "BDMV/PLAYLIST/00000.mpls": bdmv.build_playlist(items=items, marks=[(0, places[0])]),
    }
    for name in ("BDMV/CLIPINF/00000.clpi", "BDMV/STREAM/00000.m2ts"):
        files[name] = (disc / name).read_bytes()
    bdmv.write_bdmv(root, files)
    return root


def looping(engine) -> bool:
    """Has the clock stood still for half a second with a core kept busy?

    Or, on a Linux with more to do than it can, with one that would be: the loop
    lies down for an instant in each round, hundreds of times a second.
    """
    reader = engine._end._reader or 0
    for _ in range(2):
        place, used, rounds = engine.position_ms, time.process_time(), naps(reader)
        rest(0.25)
        busy = time.process_time() - used >= 0.07 or naps(reader) - rounds >= 25
        if engine.position_ms != place or not busy:
            return False
    return True


def paused_in_the_loop(engine, heard, how: PlaybackState) -> None:
    """Pause where the film has run out: it stays paused, and Play says ``how`` it ends."""
    engine.toggle_pause()
    assert wait_until(lambda: PlaybackState.PAUSED in states(heard), 5)
    rest(6.0)
    assert engine.state is PlaybackState.PAUSED
    engine.toggle_pause()
    assert wait_until(lambda: how in states(heard), 25)
    assert {PlaybackState.ENDED, PlaybackState.ERROR} & set(states(heard)) == {how}
    assert states(heard).count(PlaybackState.PAUSED) == 1
    assert wait_until(lambda: engine.state is PlaybackState.STOPPED)


def core_used(seconds: float) -> float:
    used = time.process_time()
    rest(seconds)
    return (time.process_time() - used) / seconds


class TestTheEnd:
    def test_is_said_once_and_the_disc_is_let_go(self, engine, feature_disc, heard) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 2500)

        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 25), engine.position_ms
        assert wait_until(lambda: engine.state is PlaybackState.STOPPED)
        rest(1.0)
        assert states(heard).count(PlaybackState.ENDED) == 1
        # The question that found the end out is not anybody else's business.
        assert PlaybackState.PAUSED not in states(heard)

        # The loop is over with it.
        used = time.process_time()
        rest(1.0)
        assert time.process_time() - used < 0.4

        # And Play starts the film again.
        engine.play()
        assert wait_for_playing(engine)

    def test_nothing_is_done_to_the_film_to_find_it_out(
        self, engine, feature_disc, monkeypatch
    ) -> None:
        # A pause and a resume nobody asked for can be heard, and can take the
        # place of one somebody did ask for.
        asked: list[str] = []
        for name in ("pause", "set_pause"):
            monkeypatch.setattr(engine._player, name, lambda *_a, name=name: asked.append(name))
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 2500)
        assert wait_until(lambda: looping(engine), 25)
        rest(1.0)
        assert asked == []

    def test_waits_for_a_film_paused_on_its_last_picture(
        self, engine, feature_disc, heard
    ) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 1500)
        assert wait_until(lambda: looping(engine), 25)
        paused_in_the_loop(engine, heard, PlaybackState.ENDED)

    @pytest.mark.parametrize("ask", ["seek", "title", "disc"])
    def test_gives_way_to_a_person_who_wants_something_else(
        self, engine, feature_disc, menu_disc, heard, ask
    ) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 1500)
        assert wait_until(lambda: looping(engine), 25)
        rest(0.7)
        if ask == "seek":
            engine.seek(1000)
        elif ask == "title":
            engine.select_title(1)
            engine.play()
        else:
            engine.open(MediaTarget.blu_ray(menu_disc))
        rest(4.0)
        assert engine.state is PlaybackState.PLAYING
        assert PlaybackState.ENDED not in states(heard)
        assert PlaybackState.STOPPED not in states(heard)
        # And their Pause is a pause.
        engine.toggle_pause()
        assert wait_until(lambda: engine.state is PlaybackState.PAUSED, 5)

    @pytest.mark.parametrize("place", [None, 4000, 9000, 11_500])
    def test_play_goes_on_when_all_of_the_film_has_been_read(
        self, engine, feature_disc, heard, place
    ) -> None:
        # libvlc reads ahead of the picture, and this film is short. With the
        # libbluray of VLC 3.0.24 as it came, Play then ended the program. See
        # mend_the_blu_ray_reader in tools/fetch_vlc.py.
        engine.open(MediaTarget.blu_ray(feature_disc))
        assert wait_for_playing(engine)
        if place is not None:
            assert wait_until(lambda: engine.duration_ms > 10_000)
            engine.seek(place)
        for wait in (0.6, 0.2, 0.4):
            rest(wait)
            engine.toggle_pause()
            assert wait_until(lambda: engine.state is PlaybackState.PAUSED, 5)
            rest(0.3)
            engine.toggle_pause()
            assert wait_until(lambda: engine.state is PlaybackState.PLAYING, 5)
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 25)
        assert PlaybackState.ERROR not in states(heard)

    def test_waits_for_a_person_who_paused(self, engine, feature_disc, heard) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 900)
        assert wait_until(lambda: engine.position_ms >= engine.duration_ms - 900)
        engine.toggle_pause()
        assert wait_until(lambda: engine.state is PlaybackState.PAUSED)
        rest(5.0)
        assert engine.state is PlaybackState.PAUSED
        assert PlaybackState.ENDED not in states(heard)

        engine.toggle_pause()
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 25)

    @pytest.mark.parametrize("places", [(3000, 8000, 10_500, 6000, 11_500), (11_000, 21_000, 31_000)])
    def test_waits_for_a_person_who_skips_about_under_a_pause(
        self, engine, feature_disc, heard, places
    ) -> None:
        # libvlc reads on under the pause, comes to the end and loops there.
        engine.open(MediaTarget.blu_ray(feature_disc))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.duration_ms > 10_000)
        engine.toggle_pause()
        assert wait_until(lambda: engine.state is PlaybackState.PAUSED)
        for place in places:
            engine.seek(place)
            rest(0.3)
        rest(8.0)
        assert engine.state is PlaybackState.PAUSED
        assert set(states(heard)) == {
            PlaybackState.OPENING, PlaybackState.PLAYING, PlaybackState.PAUSED
        }

        engine.toggle_pause()
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 25)
        assert PlaybackState.ERROR not in states(heard)

    def test_is_not_called_on_a_picture_that_is_being_held(
        self, engine, feature_disc, heard, tmp_path
    ) -> None:
        engine.open(MediaTarget.blu_ray(held_picture(feature_disc, tmp_path / "held")))
        near_the_end(engine, 1500)
        assert wait_until(lambda: engine.position_ms >= engine.duration_ms - 50, 25)
        rest(5.0)
        assert engine.state is PlaybackState.PLAYING
        assert PlaybackState.ENDED not in states(heard)
        assert PlaybackState.PAUSED not in states(heard)

    def test_is_not_called_on_pictures_held_on_the_way(
        self, engine, feature_disc, heard, tmp_path
    ) -> None:
        engine.open(MediaTarget.blu_ray(pictures_on_the_way(feature_disc, tmp_path / "stills")))
        assert wait_for_playing(engine)
        assert wait_until(lambda: len(engine.titles()) > 1)
        # Chosen as a title, because the engine gives no length to a film
        # started any other way, and does not watch one.
        engine.select_title(1)
        assert wait_until(lambda: engine.duration_ms > 10_000)
        assert wait_until(lambda: engine.position_ms > 6000, 40), engine.position_ms
        assert set(states(heard)) == {PlaybackState.OPENING, PlaybackState.PLAYING}
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 25)
        assert PlaybackState.ERROR not in states(heard)

    def test_is_not_called_on_a_film_that_is_moved_about_in(
        self, engine, feature_disc, heard
    ) -> None:
        engine.open(MediaTarget.blu_ray(feature_disc))
        near_the_end(engine, 3000)
        for number in range(24):
            engine.seek(engine.duration_ms - 1500 if number % 2 else 500 * number)
            rest(0.05 * (number % 7))
        engine.seek(3000)
        rest(3.0)
        assert engine.state is PlaybackState.PLAYING
        assert set(states(heard)) == {PlaybackState.OPENING, PlaybackState.PLAYING}

    def test_is_not_called_on_a_film_that_goes_back_to_its_menu(
        self, engine, menu_disc, heard
    ) -> None:
        engine.open(MediaTarget.blu_ray(menu_disc))
        assert wait_for_playing(engine)
        assert wait_until(lambda: len(engine.titles()) > 2)
        engine.select_title(1)
        near_the_end(engine, 2500)

        menu = next(title.number for title in engine.titles() if title.is_menu)
        assert wait_until(lambda: engine.current_title == menu, 25)
        rest(4.0)
        assert engine.state is PlaybackState.PLAYING
        assert PlaybackState.ENDED not in states(heard)


class TestAFilmStartedFromItsMenu:
    def test_is_known_by_its_title_and_its_length(self, engine, feature_disc, tmp_path) -> None:
        from tools import make_fixtures

        clip = make_fixtures.OUT / "bd_menu_clip"
        if not (clip / "BDMV" / "CLIPINF" / "00000.clpi").is_file():
            pytest.skip("run: python tools/make_fixtures.py")
        disc = make_fixtures.assemble_menu_disc(clip, feature_disc, tmp_path / "menu")
        engine.open(MediaTarget.blu_ray(disc))
        assert wait_for_playing(engine)
        rest(3.0)
        assert engine.duration_ms == 0, "the menu"
        engine.navigate(NavAction.ACTIVATE)
        # The menu's clip is six seconds, and the press is heard between two rounds.
        assert wait_until(lambda: engine.current_title == 1, 20)
        assert wait_until(lambda: engine.duration_ms > 10_000, 5)
        assert len(engine.chapters()) == 3


class TestAFilmWhoseSoundGoesOn:
    """libvlc's clock stands seconds short of the end of one, or never moves."""

    @pytest.mark.parametrize("sound", [15, 17])
    def test_is_over_and_nothing_is_wrong_with_the_disc(
        self, engine, feature_disc, heard, sound
    ) -> None:
        from tools import make_fixtures

        try:
            disc = make_fixtures.build_long_sound(
                make_fixtures.SRC / "feature.mkv", make_fixtures.OUT / f"bd_sound_{sound}", sound, False
            )
        except make_fixtures.MissingTool as missing:
            pytest.skip(str(missing))

        engine.open(MediaTarget.blu_ray(disc))
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 60), engine.position_ms
        assert PlaybackState.ERROR not in states(heard)
        assert wait_until(lambda: engine.state is PlaybackState.STOPPED)


class TestAFilmCutShort:
    @pytest.mark.parametrize("share", [0.25, 0.6])
    def test_is_over_where_it_was_cut(
        self, engine, feature_disc, heard, tmp_path, share
    ) -> None:
        engine.open(MediaTarget.blu_ray(cut_short(feature_disc, tmp_path / "cut", share)))
        assert wait_until(lambda: PlaybackState.ENDED in states(heard), 40), engine.position_ms
        assert wait_until(lambda: engine.state is PlaybackState.STOPPED)
        rest(1.0)
        assert states(heard).count(PlaybackState.ENDED) == 1
        assert PlaybackState.ERROR not in states(heard)
        # How far it got, for the window, which knows how long the film is.
        assert engine.position_ms < 12_000 * (share + 0.15)
        assert core_used(1.0) < 0.4

        # And Play starts the film again.
        engine.play()
        assert wait_for_playing(engine)

    def test_can_be_paused_and_gone_back_in(self, engine, feature_disc, heard, tmp_path) -> None:
        engine.open(MediaTarget.blu_ray(cut_short(feature_disc, tmp_path / "cut", 0.6)))
        assert wait_for_playing(engine)
        assert wait_until(lambda: engine.duration_ms > 10_000)
        engine.seek(5000)
        assert wait_until(lambda: looping(engine), 25)
        engine.seek(500)
        rest(2.5)
        assert engine.state is PlaybackState.PLAYING
        assert engine.position_ms < 6000
        assert wait_until(lambda: looping(engine), 25)
        assert PlaybackState.ENDED not in states(heard)
        paused_in_the_loop(engine, heard, PlaybackState.ENDED)
