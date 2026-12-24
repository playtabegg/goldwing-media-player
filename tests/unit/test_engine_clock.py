"""The time on a Blu-ray, while libvlc has not found it yet.

``blu_ray_words.py`` holds what the real one said. ``tests/integration/test_blu_ray_clock.py``
asks it again.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.unit.blu_ray_words import WORDS
from tests.unit.test_engine_repairs import _engine
from wti_player import repairs
from wti_player.engine import clock as clock_module
from wti_player.engine.base import MediaTarget, PlaybackState
from wti_player.engine.clock import HELD, CarriedClock

LENGTH = 200_000


class _Hand:
    """The time, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def hand(monkeypatch) -> _Hand:
    made = _Hand()
    monkeypatch.setattr(clock_module, "time", made)
    return made


def fills(film: CarriedClock) -> None:
    for percent in (0, 55, 100):
        film.filled(percent)


@pytest.fixture
def film(hand) -> CarriedClock:
    """A film whose first picture is just coming up."""
    made = CarriedClock()
    made.runs(True)
    fills(made)
    return made


def shown(film, hand, seconds: float, given: int) -> int:
    """What the window shows after so long, asking five times a second as it does."""
    for _ in range(round(seconds / 0.2)):
        hand.now += 0.2
        time = film.read(given)
    return time


def keeps_time(film, hand, seconds: float, start: int) -> int:
    """libvlc gives the time four times a second, and it is right."""
    for quarter in range(1, round(seconds * 4) + 1):
        hand.now += 0.25
        film.heard(start + quarter * 250)
        film.read(start + quarter * 250)
    return start + quarter * 250


def near(time: int, wanted: int, by: int = 700) -> bool:
    return abs(time - wanted) <= by


class TestWhatItReallySaid:
    @pytest.mark.parametrize("name", WORDS)
    def test_the_clock_goes_with_the_film(self, name, hand) -> None:
        place, really, end, words = WORDS[name]
        began, full, given = hand.now, None, place
        film = CarriedClock()
        film.start_over(place)
        film.runs(True)
        ours: list[int] = []
        ahead = 0.0
        look = 0.0
        for second, kind, value in [*words, (end, "", 0)]:
            while look < second:
                hand.now = began + look
                time = film.read(given)
                if full is not None and look > full + 0.4:
                    there = really + (look - full) * 1000
                    assert near(time, round(there), 1700), f"{time} at {look:.1f} s"
                    ours.append(time)
                look += 0.2
            hand.now = began + second
            if kind == "S":
                film.runs(value == "PLAYING")
            elif kind == "B":
                film.filled(value)
                full = second if value == 100 else None
            elif kind == "T":
                given = value
                film.heard(value)
                if full is not None:
                    ahead = max(ahead, value - really - (second - full) * 1000)
        assert len(ours) > 10
        assert ours == sorted(ours), "it turned back"
        assert ahead > 2500, "a word far ahead is what this is about"


class TestAFilmThatIsReadFarAhead:
    @pytest.mark.parametrize("ahead", [9000, 24_600])
    def test_how_far_it_was_read_is_not_where_it_is(self, film, hand, ahead) -> None:
        film.heard(ahead)
        assert near(shown(film, hand, 6, ahead), 6000)

    def test_the_lowest_is_where_it_is(self, film, hand) -> None:
        film.heard(17_600)
        hand.now += 1.0
        film.heard(0)
        assert near(shown(film, hand, 4, 0), 4000)

    def test_its_steps_of_a_second_are_evened_out(self, film, hand) -> None:
        # A step is right when it comes, and a second behind before the next one.
        for second in range(3):
            film.heard(second * 1000)
            hand.now += 0.9
            film.heard(second * 1000)
            hand.now += 0.1
        film.heard(30_000)
        assert near(shown(film, hand, 2, 30_000), 4600, 100)

    def test_a_word_ahead_after_a_second_of_right_ones(self, film, hand) -> None:
        time = keeps_time(film, hand, 2, 0)
        film.heard(time + 5000)
        assert near(shown(film, hand, 4, time + 5000), time + 4000)

    def test_it_never_passes_what_was_read(self, film, hand) -> None:
        # A drive that meets a scratch two seconds after a jump. The picture
        # stands still, and so does the clock.
        film.start_over(100_000)
        fills(film)
        time = keeps_time(film, hand, 2, 100_000)
        assert shown(film, hand, 15, time) <= time + 200
        # And when it finds its way again, both go on, and at once.
        film.heard(time + 250)
        assert near(film.read(time + 250), time + 250)
        time = keeps_time(film, hand, 1, time + 250)
        assert near(film.read(time), time)

    def test_a_silence_that_nothing_announced_is_made_up_for_at_once(self, film, hand) -> None:
        # Really heard: a jump to 99.5 s, and libvlc never said that it read ahead.
        film.start_over(99_513)
        fills(film)
        hand.now += 0.05
        film.heard(100_600)
        film.heard(99_800)
        shown(film, hand, 8.8, 99_800)
        film.heard(107_900)
        assert near(film.read(107_900), 107_900)
        assert near(shown(film, hand, 1, 107_900), 108_300, 500)

    def test_the_seconds_it_hung_are_not_counted_later(self, film, hand) -> None:
        time = keeps_time(film, hand, 1, 0)
        shown(film, hand, 10, time)
        film.heard(24_600)
        assert near(shown(film, hand, 3, 24_600), 5000, 1300)

    @pytest.mark.parametrize("ahead", [9000, 24_600])
    def test_nor_after_it_has_gone_on(self, film, hand, ahead) -> None:
        time = keeps_time(film, hand, 1, 0)
        shown(film, hand, 10, time)
        time = keeps_time(film, hand, 1, time)
        film.heard(ahead)
        assert near(shown(film, hand, 1, ahead), 3000)

    @pytest.mark.parametrize("ahead", [0, 24_600])
    def test_a_computer_that_hangs_as_the_film_begins(self, film, hand, ahead) -> None:
        film.start_over(100_000)
        fills(film)
        film.heard(100_000 + ahead)
        hand.now += 12
        time = keeps_time(film, hand, 0.5, 100_000)
        assert near(film.read(time), time)
        assert near(keeps_time(film, hand, 1, time), film.read(time + 1000))

    def test_a_jump_goes_on_from_where_it_went(self, film, hand) -> None:
        film.start_over(120_000)
        fills(film)
        film.heard(131_000)
        assert near(shown(film, hand, 3, 131_000), 123_000)

    def test_a_word_from_before_the_jump_changes_nothing(self, film, hand) -> None:
        film.heard(9000)
        film.start_over(40_000)
        film.heard(9100)
        film.heard(38_000)
        fills(film)
        film.heard(9200)
        film.heard(52_000)
        assert near(shown(film, hand, 4, 52_000), 44_000)

    def test_a_jump_lands_a_little_before_and_an_old_word_is_ten_seconds_back(
        self, film, hand
    ) -> None:
        film.start_over(40_000)
        fills(film)
        film.heard(30_000)
        film.heard(38_000)
        film.heard(52_000)
        # Half a step more than the 38 it gave, and three seconds on.
        assert near(shown(film, hand, 3, 52_000), 41_500, 100)

    def test_several_jumps_faster_than_libvlc_makes_them(self, film, hand) -> None:
        keeps_time(film, hand, 10, 0)
        film.start_over(20_000)
        film.start_over(30_000)
        fills(film)
        hand.now += 0.1
        fills(film)
        film.heard(45_000)
        assert near(shown(film, hand, 4, 45_000), 34_000)

    def test_a_pause_in_the_silence_holds_it_there(self, film, hand) -> None:
        film.heard(24_600)
        there = shown(film, hand, 4, 24_600)
        film.runs(False)
        assert shown(film, hand, 30, 24_600) == there
        film.runs(True)
        assert near(shown(film, hand, 2, 24_600), there + 2000, 100)

    def test_and_so_does_one_the_moment_before_the_next_look(self, film, hand) -> None:
        film.heard(24_600)
        hand.now += 3
        film.runs(False)
        hand.now += 9
        assert near(film.read(24_600), 3000)

    def test_a_late_word_after_the_pause_is_how_far_it_was_read(self, film, hand) -> None:
        shown(film, hand, 1, 0)
        film.runs(False)
        film.heard(24_600)
        assert near(film.read(24_600), 1000)

    @pytest.mark.parametrize("full", [True, False])
    def test_a_jump_under_a_pause_is_where_libvlc_says(self, film, hand, full) -> None:
        # The picture may land seconds after the place, and no word comes. Only
        # the answer changes, also while the buffer is still being filled.
        old = keeps_time(film, hand, 5, 60_000)
        film.runs(False)
        film.start_over(55_000)
        assert film.read(old) == 55_000
        fills(film)
        if not full:
            film.filled(0)
        assert shown(film, hand, 2, 61_600) == 61_600
        assert shown(film, hand, 2, 60_000) == 60_000
        film.filled(100)
        film.runs(True)
        film.heard(75_000)
        film.heard(60_200)
        assert near(shown(film, hand, 4, 60_200), 64_000)

    def test_two_jumps_under_a_pause_and_a_late_word_of_the_first(self, film, hand) -> None:
        # Really heard, on a drive as slow as they come.
        film.runs(False)
        film.start_over(80_000)
        film.start_over(100_000)
        film.heard(79_100)
        assert film.read(79_100) == 100_000
        film.runs(True)
        fills(film)
        film.heard(99_100)
        assert near(shown(film, hand, 1, 99_100), 100_500)

    def test_a_late_word_of_the_first_of_three(self, film, hand) -> None:
        film.runs(False)
        for place in (80_000, 120_000, 100_000):
            film.start_over(place)
        assert film.read(79_100) == 100_000

    def test_a_jump_under_a_pause_may_land_long_before_the_place(self, film, hand) -> None:
        # Really heard: a disc made at home, with a whole picture every ten seconds.
        old = keeps_time(film, hand, 5, 20_000)
        film.runs(False)
        film.start_over(68_000)
        assert film.read(old) == 68_000
        fills(film)
        assert film.read(58_100) == 68_000, "it may be a late word"
        assert shown(film, hand, 0.6, 58_100) == 58_100
        film.runs(True)
        film.heard(75_000)
        film.heard(58_300)
        assert near(shown(film, hand, 4, 58_300), 62_100)

    def test_and_so_may_the_second_of_two(self, film, hand) -> None:
        film.runs(False)
        film.start_over(78_000)
        film.start_over(68_000)
        fills(film)
        assert shown(film, hand, 2, 58_100) == 58_100

    def test_and_so_may_ten_seconds_forward_again(self, film, hand) -> None:
        # The next whole picture is ten seconds on, near the place asked for before.
        film.runs(False)
        for place, picture in ((35_000, 29_300), (39_300, 39_100), (49_300, 39_400)):
            film.start_over(place)
            assert film.read(place) == place
            fills(film)
            # A step back of a second or so is held, as everywhere.
            assert near(shown(film, hand, 1, picture), picture, HELD)

    @pytest.mark.parametrize("place", [49_400, 30_000])
    def test_and_on_the_very_picture_it_left(self, film, hand, place) -> None:
        # Then there is no news: libvlc's answer is what it was.
        film.runs(False)
        film.start_over(45_000)
        fills(film)
        assert shown(film, hand, 1, 39_400) == 39_400
        film.start_over(place)
        assert shown(film, hand, 3, 39_400) == place, "a drive may need its time"
        fills(film)
        assert shown(film, hand, 1, 39_400) == 39_400

    @pytest.mark.parametrize("word", [0, 5237])
    def test_a_word_from_before_the_pause(self, film, hand, word) -> None:
        # Really heard, once in 56 times: pause, and the arrow key held at once.
        keeps_time(film, hand, 5, 0)
        film.start_over(100_000)
        film.start_over(110_000)
        film.runs(False)
        film.heard(word)
        assert film.read(word) == 110_000
        fills(film)
        assert film.read(word) == 110_000
        assert near(shown(film, hand, 1, 109_100), 109_100, HELD)
        film.runs(True)
        film.heard(125_000)
        film.heard(109_300)
        assert near(shown(film, hand, 4, 109_300), 113_100)

    def test_an_answer_has_to_stand_before_it_is_the_place(self, film, hand) -> None:
        # Each new answer, and each word about the buffer, starts the wait again.
        film.runs(False)
        film.start_over(100_000)
        fills(film)
        hand.now += 0.4
        assert film.read(79_100) == 100_000
        hand.now += 0.4
        assert film.read(79_100) == 100_000
        film.filled(100)
        hand.now += 0.4
        assert film.read(79_100) == 100_000
        hand.now += 0.2
        assert film.read(79_100) == 79_100

    def test_on_a_slow_drive_the_buffer_is_empty_again_at_once(self, film, hand) -> None:
        film.runs(False)
        film.start_over(45_200)
        assert shown(film, hand, 1, 45_200) == 45_200
        fills(film)
        film.filled(0)
        assert shown(film, hand, 1, 39_700) == 45_200, "it may be the jump before"
        assert shown(film, hand, 1.4, 39_700) == 39_700

    def test_a_late_word_on_a_slow_drive(self, film, hand) -> None:
        # The first jump is done, the second is still being read, for over a second.
        film.runs(False)
        film.start_over(80_000)
        film.start_over(100_000)
        fills(film)
        film.heard(79_100)
        film.filled(0)
        assert shown(film, hand, 1.6, 79_100) == 100_000
        film.filled(100)
        assert near(shown(film, hand, 1, 99_100), 99_100, HELD)

    @pytest.mark.parametrize("paused_first", [True, False])
    def test_a_jump_after_the_film_played_forgets_the_ones_before(self, film, hand, paused_first) -> None:
        film.runs(False)
        film.start_over(60_000)
        fills(film)
        film.runs(True)
        hand.now += 2
        if paused_first:
            film.runs(False)
        film.start_over(68_000)
        film.runs(False)
        fills(film)
        assert shown(film, hand, 1, 59_000) == 59_000

    def test_nothing_plays_before_the_buffer_is_full(self, hand) -> None:
        film = CarriedClock()
        film.runs(True)
        film.filled(0)
        film.filled(28)
        assert shown(film, hand, 20, 0) == 0
        film.filled(100)
        film.heard(9000)
        assert near(shown(film, hand, 3, 9000), 3000)


class TestATimeThatIsBelieved:
    def test_after_three_steady_seconds_libvlc_alone_counts(self, film, hand) -> None:
        time = keeps_time(film, hand, 4, 5000)
        assert film.read(time) == time
        # Silence is now a scratch, and the picture stands still with the clock.
        assert shown(film, hand, 20, time) == time
        # And a jump nobody was told of is one.
        assert shown(film, hand, 0.2, 90_000) == 90_000
        assert shown(film, hand, 0.2, 3000) == 3000

    @pytest.mark.parametrize(
        ("off", "gap", "steady"),
        [(1100, 0.25, True), (1400, 0.25, False), (0, 1.1, True), (0, 1.4, False)],
    )
    def test_what_counts_as_steady(self, film, hand, off, gap, steady) -> None:
        # Its clock comes in steps of a second, give or take, and on a busy
        # computer a word may be a second late.
        for word in range(1, round(6 / gap) + 1):
            hand.now += gap
            film.heard(round(word * gap * 1000) + off * (word % 2))
        # Believed, it may go anywhere at once. If not, how far it was read is all that is.
        assert (film.read(150_000) == 150_000) is steady

    def test_steps_and_gaps_are_not_steady(self, film, hand) -> None:
        for step in range(8):
            hand.now += 0.5
            film.heard(step * 2000)
        assert near(film.read(14_000), 4000)
        film.start_over(0)
        fills(film)
        for step in range(4):
            film.heard(8000 + step * 2000)
            hand.now += 2.0
        assert near(film.read(14_000), 8000)

    def test_also_when_the_buffer_never_says_that_it_is_full(self, film, hand) -> None:
        film.start_over(50_000)
        time = keeps_time(film, hand, 4, 50_000)
        assert film.read(time) == time
        fills(film)
        film.heard(95_000)
        film.heard(80_000)
        assert near(shown(film, hand, 3, 80_000), 83_000)

    def test_a_small_step_back_is_held_and_a_big_one_is_not(self, film, hand) -> None:
        time = keeps_time(film, hand, 4, 5000)
        assert film.read(time - 1400) == time
        assert film.read(time + 100) == time + 100
        assert film.read(time - 1500) == time - 1500


class TestWhereTheDiscGoesByItself:
    def test_a_menu_may_start_a_film_at_any_chapter(self, film, hand) -> None:
        shown(film, hand, 20, 0)
        fills(film)
        film.heard(60_000)
        assert film.read(48_000) == 48_500  # An answer that no word came before.
        assert near(shown(film, hand, 4, 48_000), 52_000)

    def test_and_go_on_from_there_at_once(self, film, hand) -> None:
        shown(film, hand, 20, 0)
        fills(film)
        film.heard(48_000)
        hand.now += 0.5
        fills(film)
        film.heard(90_000)
        assert near(shown(film, hand, 0.4, 90_000), 90_000)

    def test_and_so_may_a_menu_over_the_film(self, film, hand) -> None:
        # No title changes, and libvlc had not found the time yet.
        film.start_over(100_000)
        fills(film)
        film.heard(120_000)
        shown(film, hand, 3, 120_000)
        fills(film)
        shown(film, hand, 0.4, 120_000)  # The old answer, asked for once more.
        film.heard(160_000)
        film.heard(150_000)
        assert near(shown(film, hand, 3, 150_000), 153_000)
        fills(film)
        film.heard(9000)
        film.heard(0)
        assert near(shown(film, hand, 3, 0), 3000)

    def test_a_drive_too_slow_for_the_film_is_left_to_libvlc(self, film, hand) -> None:
        time = keeps_time(film, hand, 4, 60_000)
        film.filled(0)
        assert shown(film, hand, 5, time) == time
        film.filled(100)
        assert shown(film, hand, 5, time) == time
        film.heard(time + 300)
        assert near(film.read(time + 300), time + 300)


class TestInTheEngine:
    @pytest.fixture
    def engine(self, hand, monkeypatch, tmp_path):
        monkeypatch.setattr(repairs, "ON", True)
        made = _engine()
        made._player.get_time = lambda: made.given
        made._player.get_length = lambda: LENGTH
        made._player.is_seekable = lambda: True
        made.given = 0
        made.open(MediaTarget.blu_ray(tmp_path))
        made._end.close(1)
        self.starts(made)
        yield made
        made.release()

    def starts(self, engine) -> None:
        engine._on_state(None, PlaybackState.OPENING)
        engine._on_state(None, PlaybackState.PLAYING)
        self.fills(engine)

    def fills(self, engine) -> None:
        for percent in (0.0, 55.0, 100.0):
            engine._on_buffering(SimpleNamespace(u=SimpleNamespace(new_cache=percent)))

    def says(self, engine, time: int) -> None:
        engine.given = time
        engine._on_time(SimpleNamespace(u=SimpleNamespace(new_time=time)))

    def after(self, engine, hand, seconds: float) -> int:
        for _ in range(round(seconds / 0.2)):
            hand.now += 0.2
            time = engine.position_ms
        return time

    def test_the_time_goes_on_in_the_silence(self, engine, hand) -> None:
        self.says(engine, 24_600)
        assert near(self.after(engine, hand, 6), 6000)

    def test_it_stands_while_the_film_is_paused(self, engine, hand) -> None:
        self.says(engine, 24_600)
        there = self.after(engine, hand, 3)
        engine._on_state(None, PlaybackState.PAUSED)
        assert self.after(engine, hand, 9) == there

    def test_a_jump_is_from_where_the_film_is(self, engine, hand) -> None:
        self.says(engine, 24_600)
        self.after(engine, hand, 8)
        engine.seek(engine.position_ms + 10_000)
        assert near(engine.position_ms, 18_000)
        self.fills(engine)
        self.says(engine, 31_000)
        assert near(self.after(engine, hand, 2), 20_000)

    @pytest.mark.parametrize(
        ("length", "where", "really"), [(LENGTH, LENGTH + 1700, 191_700), (0, 10_000, 0)]
    )
    def test_a_jump_the_disc_refuses_is_none(self, engine, hand, length, where, really) -> None:
        # Ten seconds forward in the last ten seconds, or in a menu.
        if length:
            time = keeps_time(engine._clock, hand, 4, really - 4000)
            assert time == really
            self.says(engine, time)
        engine._player.get_length = lambda: length
        engine.seek(where)
        engine._player.get_length = lambda: LENGTH
        self.fills(engine)
        self.says(engine, really + 500)
        assert near(self.after(engine, hand, 0.4), really + 500)

    def test_a_jump_to_the_very_end_is_one(self, engine, hand) -> None:
        engine.seek(LENGTH)
        assert engine.position_ms == LENGTH

    @pytest.mark.parametrize("name", ["set_time", "set_title"])
    def test_the_clock_knows_of_a_jump_before_libvlc_does(self, engine, hand, name) -> None:
        # libvlc's own thread may have made it before this one is back.
        self.says(engine, 24_600)
        setattr(engine._player, name, lambda _where: self.fills(engine))
        engine.seek(0) if name == "set_time" else engine.select_title(2)
        self.says(engine, 9000)
        assert near(self.after(engine, hand, 4), 4000)

    def test_a_title_the_disc_went_to_is_where_libvlc_says(self, engine, hand) -> None:
        self.after(engine, hand, 20)
        self.fills(engine)
        self.says(engine, 60_000)
        self.says(engine, 48_000)
        assert near(self.after(engine, hand, 4), 52_000)

    def test_play_after_stop_begins_at_the_beginning(self, engine, hand) -> None:
        engine.seek(100_000)
        self.fills(engine)
        self.says(engine, 108_000)
        self.after(engine, hand, 2)
        engine._on_state(None, PlaybackState.STOPPED)
        engine.given = 0
        engine._player.get_length = lambda: 0  # It has none while it is stopped.
        assert engine.position_ms == 0
        engine._player.get_length = lambda: LENGTH
        self.starts(engine)
        self.says(engine, 9000)
        assert near(self.after(engine, hand, 3), 3000)

    def test_it_never_runs_past_the_end(self, engine, hand) -> None:
        self.says(engine, LENGTH + 4000)
        # A disc may play on past the length it gave. Only libvlc can say so.
        engine._clock.start_over(LENGTH - 1000)
        self.fills(engine)
        engine.given = 24_600
        engine._on_time(SimpleNamespace(u=SimpleNamespace(new_time=LENGTH + 9000)))
        assert self.after(engine, hand, 8) == LENGTH
        time = keeps_time(engine._clock, hand, 4, LENGTH + 4000)
        engine.given = time
        assert engine.position_ms == time

    def test_a_menu_has_no_time_to_count(self, engine, hand) -> None:
        engine._player.get_length = lambda: 0
        self.says(engine, 9000)
        self.says(engine, 0)
        assert self.after(engine, hand, 8) == 0

    def test_where_the_film_ran_out_is_the_time_that_was_shown(self, engine, hand) -> None:
        self.says(engine, 24_600)
        there = self.after(engine, hand, 8)
        engine._ran_out()
        assert engine.position_ms == there

    def test_only_a_blu_ray_needs_it(self, engine, hand, tmp_path) -> None:
        engine.open(MediaTarget.dvd_title([tmp_path / "VTS_01_1.VOB"]))
        assert engine._clock is None
        self.says(engine, 700)
        self.starts(engine)
        engine.seek(900)
        engine.select_title(1)
        assert self.after(engine, hand, 8) == 700

    def test_with_the_repairs_off_the_time_is_libvlcs_own(
        self, engine, hand, monkeypatch, tmp_path
    ) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        engine.open(MediaTarget.blu_ray(tmp_path))
        self.starts(engine)
        self.says(engine, 24_600)
        assert self.after(engine, hand, 8) == 24_600
