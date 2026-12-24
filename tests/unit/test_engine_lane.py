"""The Mac's engine thread: in order, one at a time, and never in the way.

No libvlc here. What is pinned is the promise the interface leans on: a command
that hangs in the video output does not hang the window, and a question asked
meanwhile is answered from what was last known.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from wti_player import repairs
from wti_player.engine import vlc_engine
from wti_player.engine.base import MediaTarget, NavAction, PlaybackState
from wti_player.engine.lane import Lane
from wti_player.engine.pieces import Pieces
from wti_player.engine.vlc_engine import VlcEngine


@pytest.fixture
def lane():
    made = Lane()
    yield made
    made.close()


class TestTheLane:
    def test_commands_run_in_the_order_they_were_given(self, lane) -> None:
        seen: list[int] = []
        for number in range(50):
            lane.put(lambda n=number: seen.append(n))
        assert lane.wait(5)
        assert seen == list(range(50))

    def test_none_of_them_runs_on_the_callers_thread(self, lane) -> None:
        where: list[threading.Thread] = []
        lane.put(lambda: where.append(threading.current_thread()))
        assert lane.wait(5)
        assert where[0] is not threading.current_thread()

    def test_one_that_fails_does_not_take_the_rest_with_it(self, lane) -> None:
        seen: list[str] = []

        def boom() -> None:
            raise RuntimeError("no")

        lane.put(boom)
        lane.put(lambda: seen.append("after"))
        assert lane.wait(5)
        assert seen == ["after"]

    def test_a_stuck_one_costs_the_questions_one_short_wait_between_them(self, lane) -> None:
        go = threading.Event()
        lane.put(lambda: go.wait(10))
        try:
            started = time.monotonic()
            answers = [lane.ready() for _ in range(50)]
            assert not any(answers)
            assert time.monotonic() - started < 1.0
        finally:
            go.set()
        assert lane.wait(5)
        assert lane.ready()

    def test_a_closed_one_answers_no_questions(self, lane) -> None:
        # The player behind it is being released, or already has been.
        assert lane.ready()
        lane.close()
        assert not lane.ready()

    def test_closing_while_a_question_waits_is_a_no(self, lane) -> None:
        go = threading.Event()
        lane.put(lambda: go.wait(10))
        threading.Timer(0.01, lambda: (lane.close(), go.set())).start()
        assert not lane.ready()

    def test_closing_finishes_what_was_already_asked(self, lane) -> None:
        seen: list[str] = []
        lane.put(lambda: seen.append("before"))
        lane.close()
        lane.put(lambda: seen.append("after"))
        assert lane.wait(5)
        assert seen == ["before"]


class _Player:
    """A libvlc player whose stop can be made to hang, as the Mac's does."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.go = threading.Event()
        self.go.set()
        self.time = 5000

    def set_media(self, media: object) -> None:
        self.go.wait(10)
        self.calls.append(f"media {media.mrl}")

    def play(self) -> int:
        self.calls.append("play")
        return 0

    def pause(self) -> None:
        self.calls.append("pause")

    def stop(self) -> None:
        self.go.wait(10)
        self.calls.append("stop")

    def release(self) -> None:
        self.calls.append("release")

    def get_time(self) -> int:
        return self.time

    length = 60_000
    position = 0.0

    def get_length(self) -> int:
        return self.length

    def get_position(self) -> float:
        return self.position

    def set_position(self, share: float) -> None:
        self.calls.append(f"share {share:.3f}")

    def get_title(self) -> int:
        return 3

    def is_seekable(self) -> bool:
        return True

    def is_playing(self) -> bool:
        return True

    def set_time(self, value: int) -> None:
        self.calls.append(f"seek {value}")


class _Media:
    def __init__(self, mrl: str) -> None:
        self.mrl = mrl

    def add_option(self, _option: str) -> None:
        pass


class _Instance:
    def media_new(self, mrl: str) -> _Media:
        return _Media(mrl)

    def release(self) -> None:
        pass


@pytest.fixture
def engine():
    """The real engine on a real lane, with libvlc taken out from under it."""
    made = VlcEngine.__new__(VlcEngine)
    made._player = _Player()
    made._instance = _Instance()
    made._listeners = []
    made._state = PlaybackState.IDLE
    made._target = None
    made._finished = False
    made._titles_cache = None
    made._chapters_cache = {}
    made._frame_callbacks = []
    made._read_callbacks = []
    made._pieces = None
    made._hardware_decoding = made._instance_hardware = True
    made._log_handle = None
    made._lane = lane = Lane()
    yield made
    made._player.go.set()
    lane.close()


@pytest.fixture
def reading(engine, monkeypatch, tmp_path):
    """The engine with a DVD's film that we read, of a hundred sectors."""
    from wti_player.engine import vlc_engine

    monkeypatch.setattr(repairs, "ON", True)
    engine._vlc = None

    def media_of(_vlc, _instance, pieces):
        return _Media(str(pieces.paths[0].name)), (pieces,)

    monkeypatch.setattr(vlc_engine, "media_of", media_of)

    def dvd(name: str, places=((0, 0), (30_000, 50), (42_000, 100))) -> MediaTarget:
        path = tmp_path / name
        path.write_bytes(bytes(100 * 2048))
        return MediaTarget.dvd_title([path], sectors=((0, 99),), places=places)

    return engine, dvd


class TestWhatLibvlcReadsThroughUs:
    def test_what_is_opened_in_a_hurry_does_not_push_out_what_plays(self, reading) -> None:
        """libvlc goes on calling the film before until the next has its place."""
        engine, dvd = reading
        engine.open(dvd("a"))
        assert engine._lane.wait(5)
        playing = engine._pieces
        engine._player.go.clear()
        for name in "bcdefg":
            engine.open(dvd(name))
        kept: list[bool] = []
        real = engine._player.set_media

        def set_media(media) -> None:
            kept.append(any(playing in each for each in engine._read_callbacks))
            real(media)

        engine._player.set_media = set_media
        engine._player.go.set()
        assert engine._lane.wait(5)
        assert kept and all(kept)
        assert engine._player.calls[-2:] == ["media g", "play"]
        assert any(engine._pieces in each for each in engine._read_callbacks)

    def test_and_not_everything_is_kept_for_ever(self, reading) -> None:
        engine, dvd = reading
        for name in "abcdefgh":
            engine.open(dvd(name))
            assert engine._lane.wait(5)
        assert len(engine._read_callbacks) <= 4

    @staticmethod
    def playing(reading, length: int, **more):
        engine, dvd = reading
        engine.open(dvd("a", **more))
        engine._player.length = length
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        return engine, engine._player

    def test_a_clock_that_starts_again_is_not_believed(self, reading) -> None:
        """Two videos in one title. libvlc knows the length of the longer, or the one we gave."""
        engine, player = self.playing(reading, 30_000)
        assert engine.duration_ms == 42_000
        # libvlc takes off what it has read ahead, as a share of its length.
        player.position = 0.75 - 300 / 30_000
        assert engine.position_ms == 36_000 - 300
        engine.seek(36_000)
        engine.seek(43_000)  # Past the end, and the film plays on.
        assert engine._lane.wait(5)
        assert player.calls[-1] == "share 0.745"

    def test_nor_is_it_early_in_the_first_moments(self, reading) -> None:
        """An uneven film begins small, and what is read ahead of it is many seconds."""
        places = ((0, 0), (30_000, 1), (42_000, 100))
        engine, player = self.playing(reading, 30_000, places=places)
        player.position, player.time = 0.0, 700
        assert engine.position_ms == 700
        player.time = 60_000_000  # Nonsense is not believed there either.
        assert engine.position_ms <= 30_000

    @pytest.mark.parametrize("length", [41_600, 41_958, 42_042, 42_400])
    def test_one_that_runs_through_is(self, reading, length) -> None:
        """And shown as the disc counts: its seconds are a thousandth longer in America."""
        engine, player = self.playing(reading, length)
        assert engine.duration_ms == 42_000
        # Its place is a share of its size, and not of its time.
        for given, player.position in ((0, 0.1), (length // 3, 0.1), (length, 0.9)):
            player.time = given
            assert engine.position_ms == given * 42_000 // length
        player.time = length + 700
        assert engine.position_ms == 42_000

    def test_a_long_film_in_american_seconds(self, reading) -> None:
        places = ((0, 0), (7_200_000, 100))
        engine, player = self.playing(reading, 7_207_160, places=places)
        player.time = 7_207_160 // 2
        assert abs(engine.position_ms - 3_600_000) <= 1
        player.length = 7_190_000  # Ten seconds are missing: another video.
        player.position = 0.25
        assert abs(engine.position_ms - 1_800_000) <= 1

    def test_a_disc_that_says_no_times(self, reading) -> None:
        engine, player = self.playing(reading, 9000, places=())
        player.position = 0.1
        assert (engine.position_ms, engine.duration_ms) == (5000, 9000)

    def test_a_jump_under_a_pause_is_where_it_went(self, reading) -> None:
        """libvlc shows the picture, and has the time wrong until the film goes on."""
        engine, player = self.playing(reading, 42_000)
        engine._on_state(None, PlaybackState.PAUSED)
        for place in (30_000, 12_000, 0):
            engine.seek(place)
            assert engine._lane.wait(5)
            assert engine.position_ms == place
        engine.seek(99_000)  # Refused, so it is still there.
        assert engine._lane.wait(5)
        assert engine.position_ms == 0
        engine._on_state(None, PlaybackState.PLAYING)
        assert engine.position_ms == 0  # libvlc still has the time from before.
        player.time = 240
        assert engine.position_ms == 240
        player.time = 5000
        assert engine.position_ms == 5000

    def test_a_jump_while_it_plays_is_there_at_once(self, reading) -> None:
        """Or ten seconds on, pressed twice, starts from what libvlc says in between."""
        engine, player = self.playing(reading, 42_000)
        for place in (15_000, 25_000, 35_000):
            engine.seek(engine.position_ms + 10_000)
            assert engine._lane.wait(5)
            assert engine.position_ms == place
        # libvlc comes past all it was told, as shares of a length.
        for said in (5000, 5400, *(int(float(c.split()[1]) * 42_000) for c in player.calls[-3:])):
            player.time = said
            assert engine.position_ms == 35_000
        player.time = 24_850  # The one before was there for a moment.
        assert engine.position_ms == 35_000
        player.time, player.position = 35_200, 0.7
        assert engine.position_ms == 35_200
        player.time, player.position = 5400, 0.05  # Those are not remembered.
        assert engine.position_ms == 5400

    def test_a_pause_right_after_a_jump(self, reading) -> None:
        engine, player = self.playing(reading, 42_000)
        engine.seek(30_000)
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PAUSED)
        player.time = 20_600
        assert engine.position_ms == 30_000

    def test_a_jump_is_over_when_the_film_is(self, reading) -> None:
        engine, player = self.playing(reading, 42_000)
        engine.seek(30_000)
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.STOPPED)
        engine._on_state(None, PlaybackState.PLAYING)
        assert engine.position_ms == player.time

    def test_a_jump_does_not_take_for_ever(self, reading, monkeypatch) -> None:
        """libvlc's time can stand still at the end of a first video, as it did before."""
        from wti_player.engine import vlc_engine

        now = [100.0]
        clock = SimpleNamespace(monotonic=lambda: now[0], sleep=time.sleep)
        monkeypatch.setattr(vlc_engine, "time", clock)
        engine, _player = self.playing(reading, 42_000)
        engine.seek(30_000)
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PAUSED)
        now[0] += 60  # A pause does not count.
        assert engine.position_ms == 30_000
        engine._on_state(None, PlaybackState.PLAYING)
        now[0] += 2
        assert engine.position_ms == 30_000
        now[0] += 4
        assert engine.position_ms == 5000

    def test_a_key_held_down_is_not_remembered_for_ever(self, reading) -> None:
        engine, _player = self.playing(reading, 42_000)
        for _ in range(200):
            engine.seek(30_000)
        assert engine._lane.wait(5)
        assert engine.position_ms == 30_000
        assert len(engine._jump.shares) == len(engine._jump.befores) <= 50

    #: A film with six seconds of something else before it, and its time every
    #: four seconds. A hundredth of its size is a minute.
    LOGO = 6000
    MESHED = tuple((time * 4000, time * 100) for time in range(1501))

    def film_after_a_logo(self, reading, places):
        # American seconds make up for what is missing.
        engine, player = self.playing(reading, 6_000_000, places=places)
        assert engine.duration_ms == 6_000_000

        def plays(place: int) -> int:
            """libvlc's clock starts again when the logo is over."""
            player.time = place - (self.LOGO if place >= self.LOGO else 0)
            player.position = (place - 300) / 6_000_000
            return engine.position_ms

        return engine, plays

    def test_a_few_seconds_before_the_film_are_noticed(self, reading, monkeypatch) -> None:
        """Too short to be missed in its length, and Next chapter would lead to the same one."""
        monkeypatch.setattr(Pieces, "size", 150_000 * 2048)
        engine, plays = self.film_after_a_logo(reading, self.MESHED)
        assert plays(3000) == 3000
        for place in (13_000, 60_000, 3_000_000, 5000):
            assert abs(plays(place) - place) <= 310
        assert engine._clock_starts_again
        _engine, dvd = reading
        engine.open(dvd("b"))
        assert not engine._clock_starts_again

    def test_nor_is_a_quiet_stretch(self, reading, monkeypatch) -> None:
        """What libvlc has read ahead is more film there than anywhere else."""
        monkeypatch.setattr(Pieces, "size", 150_000 * 2048)
        # Forty quiet seconds, of four sectors each.
        quiet = tuple((time * 1000, time * 4) for time in range(41))
        busy = tuple((40_000 + time * 1000, 160 + time * 25) for time in range(1, 5960))
        places = (*quiet, *busy, (6_000_000, 150_000))
        engine, player = self.playing(reading, 6_000_000, places=places)
        player.time = 20_000
        player.position = (80 - 22) / 150_000  # Nearly a second of the busy part.
        assert engine.position_ms == 20_000
        assert not engine._clock_starts_again

    def test_nor_are_its_first_moments(self, reading, monkeypatch) -> None:
        """libvlc has read many quiet seconds ahead by then, and says no place yet."""
        monkeypatch.setattr(Pieces, "size", 150_000 * 2048)
        quiet = tuple((time * 4000, time) for time in range(6))
        engine, player = self.playing(reading, 6_000_000, places=(*quiet, *self.MESHED[6:]))
        player.time, player.position = 700, 0.0
        assert engine.position_ms == 700
        assert not engine._clock_starts_again

    def test_with_only_its_chapters_to_go_by(self, reading, monkeypatch) -> None:
        """Between two of them the tables say nothing, so libvlc's time is the better one."""
        monkeypatch.setattr(Pieces, "size", 150_000 * 2048)
        chapters = ((0, 0), (6000, 150), (600_000, 15_000), (3_000_000, 75_000), (6_000_000, 150_000))
        engine, plays = self.film_after_a_logo(reading, chapters)
        assert plays(602_000) == 600_000
        assert plays(1_000_000) == 994_000
        assert not engine._clock_starts_again

    def test_a_quiet_film_is_left_alone(self, reading, monkeypatch) -> None:
        """Between two times in the tables it need not be where the tables would guess."""
        monkeypatch.setattr(Pieces, "size", 150_000 * 2048)
        engine, player = self.playing(reading, 6_000_000, places=self.MESHED)
        player.time, player.position = 1_003_800, (1_000_100 - 300) / 6_000_000
        assert engine.position_ms == 1_003_800
        assert not engine._clock_starts_again

    def test_and_is_forgotten_with_the_film(self, reading) -> None:
        engine, _player = self.playing(reading, 42_000)
        _engine, dvd = reading
        engine._on_state(None, PlaybackState.PAUSED)
        engine.seek(30_000)
        engine.open(dvd("b"))
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        engine._on_state(None, PlaybackState.PAUSED)
        assert engine.position_ms == 5000

    @pytest.mark.parametrize("late", [False, True])
    def test_a_jump_still_waiting_when_something_else_is_opened(self, reading, late) -> None:
        engine, _player = self.playing(reading, 42_000)
        _engine, dvd = reading
        engine._on_state(None, PlaybackState.PAUSED)
        hold = threading.Event()
        engine._lane.put(hold.wait)
        engine.seek(30_000)
        engine.open(dvd("b"))
        if late:  # it had looked already, and writes this down a moment after
            engine._jump = vlc_engine._Jump(30_000, (0,), (0.5,))
        hold.set()
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        engine._on_state(None, PlaybackState.PAUSED)
        assert engine.position_ms == 5000

    def test_a_jump_in_a_blu_ray_does_not_move_the_clock_of_the_next(self, reading, monkeypatch, tmp_path) -> None:
        engine, _dvd = reading
        moved: list = []
        monkeypatch.setattr(vlc_engine.CarriedClock, "start_over", lambda clock, place=0: moved.append((clock, place)))
        engine._player.get_length = lambda: 42_000
        engine.open(MediaTarget.blu_ray(tmp_path / "a"))
        assert engine._lane.wait(5)
        hold = threading.Event()
        engine._lane.put(hold.wait)
        engine.seek(30_000)
        engine.open(MediaTarget.blu_ray(tmp_path / "b"))
        hold.set()
        assert engine._lane.wait(5)
        assert engine._clock is not None and engine._clock not in [clock for clock, place in moved if place]

    @pytest.mark.parametrize("way", ["stop", "open", "end", "release"])
    def test_what_is_stopped_is_not_read_on(self, reading, way) -> None:
        engine, dvd = reading
        engine.open(dvd("a"))
        assert engine._lane.wait(5)
        playing = engine._pieces
        said: list[bool] = []
        for name in ("stop", "set_media"):
            real = getattr(engine._player, name)
            setattr(
                engine._player, name,
                lambda *a, real=real: (said.append(playing.unwanted), real(*a))[1],
            )
        assert not playing.unwanted
        if way == "open":
            engine.open(dvd("b"))
            assert not engine._pieces.unwanted
        elif way == "end":
            engine._do(engine._ran_out)
        else:
            getattr(engine, way)()
        assert engine._lane.wait(5)
        assert said and said[0]
        if way == "open":
            assert not engine._pieces.unwanted

    def test_the_arrows_are_not_for_libvlc_there(self, reading) -> None:
        """It would take "left" for a jump back, and land anywhere."""
        engine, dvd = reading
        engine.open(dvd("a"))
        asked = []
        engine._vlc = SimpleNamespace(
            NavigateMode=SimpleNamespace(left=SimpleNamespace(value=3)),
            libvlc_media_player_navigate=lambda _player, way: asked.append(way),
        )
        engine.navigate(NavAction.LEFT)
        assert engine._lane.wait(5)
        assert asked == []
        engine.open(film("b"))
        engine.navigate(NavAction.LEFT)
        assert engine._lane.wait(5)
        assert asked == [3]

    def test_a_picture_is_new_once_the_next_thing_has_its_place(self, reading) -> None:
        engine, dvd = reading
        engine.open(dvd("a"))
        assert engine._lane.wait(5)
        engine.picture_is_new = True
        engine._player.go.clear()
        engine.open(dvd("b"))
        # The window asks at once, and libvlc is still at the one before.
        assert not engine.picture_is_new
        engine._player.go.set()
        assert engine._lane.wait(5)
        assert not engine.picture_is_new


def film(name: str) -> MediaTarget:
    return MediaTarget(kind=None, mrl=name)  # type: ignore[arg-type]


class TestTheEngineOnIt:
    def test_a_hung_stop_does_not_hang_the_caller(self, engine) -> None:
        engine.open(film("a"))
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        assert engine.position_ms == 5000

        engine._player.go.clear()
        started = time.monotonic()
        engine.stop()
        assert engine.state is PlaybackState.STOPPED
        assert engine.position_ms == 0
        assert engine.titles() == []
        assert engine.audio_tracks() == []
        assert time.monotonic() - started < 1.0

    def test_two_films_in_a_hurry_play_the_second(self, engine) -> None:
        engine._player.go.clear()
        engine.open(film("a"))
        engine.open(film("b"))
        engine.open(film("c"))
        engine._player.go.set()
        assert engine._lane.wait(5)
        assert engine._player.calls[-2:] == ["media c", "play"]
        assert "media b" not in engine._player.calls

    def test_the_film_before_does_not_speak_for_the_one_after(self, engine) -> None:
        engine.open(film("a"))
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        heard: list[PlaybackState] = []
        engine.add_listener(lambda event: heard.append(event.state))

        engine._player.go.clear()
        engine.open(film("b"))
        engine._on_state(None, PlaybackState.ENDED)  # "a" running out, late
        engine._on_error(None)
        assert heard == [PlaybackState.OPENING]
        assert engine.state is PlaybackState.OPENING
        assert not engine._finished

        engine._player.go.set()
        assert engine._lane.wait(5)
        engine._on_state(None, PlaybackState.PLAYING)
        assert heard[-1] is PlaybackState.PLAYING

    def test_what_is_asked_for_happens_in_the_order_it_was_asked(self, engine) -> None:
        engine.open(film("a"))
        engine.seek(1000)
        engine.pause()
        engine.stop()
        assert engine._lane.wait(5)
        assert engine._player.calls == ["media a", "play", "seek 1000", "pause", "stop"]

    def test_closing_takes_it_all_down_and_then_says_nothing(self, engine) -> None:
        heard: list[object] = []
        engine.add_listener(heard.append)
        engine.open(film("a"))
        heard.clear()
        engine.release()
        assert engine._player.calls[-2:] == ["stop", "release"]
        engine._on_state(None, PlaybackState.STOPPED)
        assert heard == []

    def test_closing_does_not_wait_for_ever(self, engine, monkeypatch) -> None:
        from wti_player.engine import vlc_engine

        monkeypatch.setattr(vlc_engine, "RELEASE_WAIT", 0.2)
        engine._player.go.clear()
        started = time.monotonic()
        engine.release()
        assert time.monotonic() - started < 3.0

    def test_without_a_lane_every_call_is_made_there_and_then(self, engine) -> None:
        engine._lane = None
        engine.open(film("a"))
        engine.stop()
        assert engine._player.calls == ["media a", "play", "stop"]
