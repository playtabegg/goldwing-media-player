"""Three promises about the engine, kept without libvlc.

A Blu-ray that runs out ends, whatever libvlc says about it. No file is ever
read by whatever guesses best. And a built app runs its own engine only, and
its log cannot fill a disk.

Each has a counterpart with the switch in :mod:`wti_player.repairs` turned
off, which is how 1.0.3 ran.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from wti_player import repairs
from wti_player.engine import libvlc_loader
from wti_player.engine.base import MediaTarget, PlaybackState
from wti_player.engine.vlc_engine import VlcEngine

LENGTH = 11_970


class _Clock:
    """The time, moved by hand, and how hard the thread that reads the disc works."""

    #: Of one core: in the loop, and while a film plays or a drive is waited for.
    LOOP, QUIET = 0.6, 0.01

    def __init__(self) -> None:
        self.now = 1000.0
        self.share = self.LOOP
        self.worked = 0.0

    def monotonic(self) -> float:
        return self.now

    def on(self, seconds: float) -> None:
        self.now += seconds
        self.worked += seconds * self.share


@pytest.fixture
def clock(monkeypatch):
    from wti_player.engine import ending

    made = _Clock()
    monkeypatch.setattr(ending, "time", made)
    monkeypatch.setattr(ending, "seconds_worked", lambda _thread: made.worked)
    return made


@pytest.fixture
def watch(clock):
    from wti_player.engine.ending import EndWatch

    film = SimpleNamespace(length=LENGTH, time=None)
    # Its length and its time are all it can be asked for. Anything else would
    # be heard or seen.
    made = EndWatch(
        SimpleNamespace(
            get_length=lambda: film.length,
            get_time=lambda: made._time if film.time is None else film.time,
        ),
        put=lambda _command: None,
        playing=lambda: True,
        over=lambda: None,
    )
    made.film = film
    made.started()
    made.look()
    return made


def looks(watch, clock, seconds: float, *, every: float = 0.25, says: int = 0, at: int = 0):
    """After how many seconds it was called over, or ``None``.

    ``says`` is how often libvlc repeats the time between two looks.
    """
    for number in range(1, int(seconds / every) + 1):
        clock.on(every)
        for _ in range(says):
            watch.heard(at)
        if watch.look():
            return number * every
    return None


class TestTheEndOfABluRay:
    @pytest.mark.parametrize("says", [0, 1000])
    def test_a_loop_is_the_end_whether_it_repeats_itself_or_not(self, watch, clock, says) -> None:
        watch.heard(LENGTH - 3)
        after = looks(watch, clock, 10, says=says, at=LENGTH - 3)
        assert 2.0 <= after <= 2.5, "the last of the sound has to be out first"

    @pytest.mark.parametrize("says", [0, 1000])
    @pytest.mark.parametrize("at", [0, 7000, LENGTH - 1600])
    def test_a_loop_in_the_middle_is_the_end_of_it_too(self, watch, clock, says, at) -> None:
        watch.heard(at)
        after = looks(watch, clock, 10, says=says, at=at)
        assert 4.0 <= after <= 4.5, "longer than at the end, to be sure"

    def test_a_disc_that_ran_past_the_length_it_gave_has_ended(self, watch, clock) -> None:
        watch.heard(LENGTH + 4000)
        assert looks(watch, clock, 10) <= 2.5

    def test_a_skip_nobody_was_told_of_counts(self, watch, clock) -> None:
        # Skipped to the end under a pause: the last time given is from before.
        watch.heard(355)
        watch.film.time = LENGTH - 400
        assert looks(watch, clock, 10) <= 2.5

    def test_a_drive_that_is_still_reading_is_not(self, watch, clock) -> None:
        clock.share = clock.QUIET
        for position in (LENGTH - 900, 5000):
            watch.heard(position)
            assert not looks(watch, clock, 600)

    def test_a_still_picture_is_not(self, watch, clock) -> None:
        # Twenty times a second, which is what a disc waiting on purpose does.
        clock.share = clock.QUIET
        assert not looks(watch, clock, 600, says=5, at=LENGTH)
        # Nor with buttons on it that take some drawing.
        clock.share = 0.4
        assert not looks(watch, clock, 600, says=5, at=LENGTH)

    def test_a_still_picture_too_short_to_give_a_time_is_not(self, watch, clock) -> None:
        clock.share = clock.QUIET
        watch.heard(LENGTH)
        watch.film.length = 42
        watch.heard()
        assert not looks(watch, clock, 600)

    def test_a_menu_is_not(self, watch, clock) -> None:
        # The engine gives a menu, and a film started from one, no length.
        watch.film.length = 0
        watch.heard(0)
        assert not looks(watch, clock, 600)

    def test_a_film_that_goes_on_is_not(self, watch, clock) -> None:
        for position in range(0, LENGTH, 50):
            assert not looks(watch, clock, 0.25, says=1000, at=position)

    def test_a_buffer_that_fills_is_not(self, watch, clock) -> None:
        watch.heard(LENGTH)
        for _ in range(100):
            assert not looks(watch, clock, 1.0)
            watch.heard()

    def test_somebody_asking_for_something_comes_first(self, watch, clock) -> None:
        watch.heard(LENGTH)
        for _ in range(100):
            assert not looks(watch, clock, 1.75)
            watch.start_over()
        # And when nobody does, the end is still noticed.
        assert looks(watch, clock, 3)

    def test_a_loop_before_the_drive_got_stuck_does_not_count(self, watch, clock) -> None:
        watch.heard(LENGTH)
        assert not looks(watch, clock, 1.75)
        clock.share = clock.QUIET
        assert not looks(watch, clock, 60)
        clock.share = clock.LOOP
        assert not looks(watch, clock, 1.75)

    def test_a_long_pause_does_not_hide_the_loop_after_it(self, watch, clock) -> None:
        clock.share = clock.QUIET
        watch.heard(LENGTH)
        assert not looks(watch, clock, 3600)
        clock.share = clock.LOOP
        assert looks(watch, clock, 3)

    def test_a_loop_that_naps_in_every_round_is_a_loop(self, watch, clock, monkeypatch) -> None:
        # Linux on a busy computer: next to no work, and hundreds of rounds a second.
        from wti_player.engine import ending

        a_second = [150]
        monkeypatch.setattr(ending, "naps", lambda _thread: int(clock.now * a_second[0]))
        clock.share = clock.QUIET
        watch.heard(LENGTH)
        assert looks(watch, clock, 3)
        # The machine stands still for one look in the middle of it.
        stood = [0]
        monkeypatch.setattr(ending, "naps", lambda _thread: int((clock.now - stood[0]) * 600))
        watch.start_over()
        assert not looks(watch, clock, 1.5)
        stood[0] = 0.25
        assert looks(watch, clock, 1)
        # A picture that is held.
        monkeypatch.setattr(ending, "naps", lambda _thread: int(clock.now * a_second[0]))
        a_second[0] = 45
        watch.start_over()
        assert not looks(watch, clock, 60)

    @pytest.mark.parametrize("naps, share, is_the_end", [
        (104, 0.15, True), (90, 0.12, True),  # the loop, where every wait takes a hundredth of a second
        (45, 0.15, False), (90, 0.03, False), (45, 0.03, False),  # a held picture is one of the two at most
    ])
    def test_a_slow_loop_is_known_by_its_naps_and_its_work_together(
        self, watch, clock, monkeypatch, naps, share, is_the_end
    ) -> None:
        from wti_player.engine import ending

        monkeypatch.setattr(ending, "naps", lambda _thread: int(clock.now * naps))
        clock.share = share
        watch.heard(LENGTH)
        assert bool(looks(watch, clock, 3 if is_the_end else 60)) is is_the_end

    def test_a_film_nobody_can_measure_is_left_alone(self, watch, clock, monkeypatch) -> None:
        from wti_player.engine import ending

        monkeypatch.setattr(ending, "seconds_worked", lambda _thread: None)
        watch.heard(LENGTH)
        assert not looks(watch, clock, 60)


@pytest.mark.skipif(
    sys.platform not in ("darwin", "win32", "linux"), reason="no other system is asked"
)
class TestTheWorkOfOneThread:
    def test_is_its_own_and_nobody_elses(self) -> None:
        from wti_player.engine.thread_work import seconds_worked

        busy = threading.get_native_id()
        idle: list[int] = []
        known, done = threading.Event(), threading.Event()

        def wait() -> None:
            idle.append(threading.get_native_id())
            known.set()
            done.wait(30)

        waiting = threading.Thread(target=wait)
        waiting.start()
        try:
            assert known.wait(10)
            before = seconds_worked(busy), seconds_worked(idle[0])
            deadline = time.monotonic() + 30
            while seconds_worked(busy) - before[0] < 0.3:
                assert time.monotonic() < deadline
            assert seconds_worked(idle[0]) - before[1] < 0.1
        finally:
            done.set()
            waiting.join()

    @pytest.mark.skipif(
        sys.platform == "win32", reason="Windows may give a thread's number to the next one"
    )
    def test_of_a_thread_that_is_gone_is_not_known(self) -> None:
        from wti_player.engine.thread_work import seconds_worked

        numbers: list[int] = []
        gone = threading.Thread(target=lambda: numbers.append(threading.get_native_id()))
        gone.start()
        gone.join()
        # Python is done with the thread a moment before the system is.
        deadline = time.monotonic() + 10
        while seconds_worked(numbers[0]) is not None:
            assert time.monotonic() < deadline
            time.sleep(0.01)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no clock ticks to count in")
class TestTheWorkOfOneThreadOnLinux:
    def test_is_read_past_a_name_with_anything_in_it(self, tmp_path) -> None:
        from wti_player.engine.thread_work import _on_linux

        ticks = os.sysconf("SC_CLK_TCK")
        (tmp_path / "42").mkdir()
        (tmp_path / "42" / "stat").write_text(
            f"42 (vlc) 7 (a) S 1 2 3 4 5 6 7 8 9 10 {3 * ticks} {ticks} 77 88 99\n"
        )
        assert _on_linux(42, tmp_path) == 4.0
        assert _on_linux(43, tmp_path) is None
        (tmp_path / "42" / "stat").write_text("")
        assert _on_linux(42, tmp_path) is None

    def test_counts_the_time_it_stood_in_line(self, tmp_path) -> None:
        from wti_player.engine.thread_work import _on_linux

        ticks = os.sysconf("SC_CLK_TCK")
        (tmp_path / "42").mkdir()
        (tmp_path / "42" / "stat").write_text(f"42 (vlc) S 1 2 3 4 5 6 7 8 9 10 {ticks} 0 7\n")
        (tmp_path / "42" / "schedstat").write_text("1000000000 2500000000 77\n")
        assert _on_linux(42, tmp_path) == 3.5
        # What a Linux says that does not count it.
        (tmp_path / "42" / "schedstat").write_text("0 0 0\n")
        assert _on_linux(42, tmp_path) == 1.0

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="asks Linux itself")
    def test_linux_counts_it_for_a_thread_that_gets_little(self) -> None:
        import subprocess

        # Three programs that never rest, on one processor. Each gets a third.
        program = (
            "import os, threading, time\n"
            "from wti_player.engine.thread_work import seconds_worked\n"
            "me = threading.get_native_id()\n"
            "began, before, own = time.monotonic(), seconds_worked(me), time.thread_time()\n"
            "while time.monotonic() - began < 3: pass\n"
            "print((seconds_worked(me) - before) / 3, (time.thread_time() - own) / 3)\n"
        )
        one = {min(os.sched_getaffinity(0))}
        started = [
            subprocess.Popen(
                [sys.executable, "-c", program], cwd=Path(__file__).resolve().parents[2],
                stdout=subprocess.PIPE, text=True, preexec_fn=lambda: os.sched_setaffinity(0, one),
            )
            for _ in range(3)
        ]
        shares = [tuple(map(float, each.communicate(timeout=60)[0].split())) for each in started]
        assert min(own for _wanted, own in shares) < 0.6, "nobody had to wait"
        assert min(wanted for wanted, _own in shares) > 0.8


class _Player:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __getattr__(self, name: str):
        def call(*_args: object) -> int:
            self.calls.append((name, threading.current_thread().name))
            return 0

        return call


class _Media:
    def __init__(self) -> None:
        self.options: list[str] = []

    def add_option(self, option: str) -> None:
        self.options.append(option)


def _engine(lane=None) -> VlcEngine:
    made = VlcEngine.__new__(VlcEngine)
    made.media = []
    made._player = _Player()
    made._instance = SimpleNamespace(
        media_new=lambda _mrl: made.media.append(_Media()) or made.media[-1],
        release=lambda: None,
    )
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
    made._lane = lane
    return made


class TestTheEngineItself:
    def test_the_end_is_said_once_and_the_film_stopped(self, monkeypatch) -> None:
        from wti_player.engine.lane import Lane

        monkeypatch.setattr(repairs, "ON", True)
        lane = Lane()
        engine = _engine(lane)
        heard: list[PlaybackState] = []
        engine.add_listener(lambda event: heard.append(event.state))
        try:
            engine.open(MediaTarget.blu_ray(Path("disc")))
            assert lane.wait(5)
            engine._on_state(None, PlaybackState.PLAYING)
            end = engine._end
            monkeypatch.setattr(end, "look", lambda: PlaybackState.ENDED)
            for _ in range(3):
                lane.put(end._look_in_turn)
            assert lane.wait(5)
            assert heard.count(PlaybackState.ENDED) == 1
            assert engine.state is PlaybackState.ENDED
            assert engine._finished, "Play has to open the disc again"
            # From the engine's own thread, which is not one of libvlc's.
            assert [who for name, who in engine._player.calls if name == "stop"] == [
                "goldwing-engine"
            ]
        finally:
            engine.release()

    def test_a_film_that_ran_out_is_over_and_its_place_is_remembered(self, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        heard: list[tuple[PlaybackState, str]] = []
        engine.open(MediaTarget.blu_ray(Path("disc")))
        engine._on_state(None, PlaybackState.PLAYING)
        engine.add_listener(lambda event: heard.append((event.state, event.message)))
        engine._end.close(1)
        engine._player.get_time = lambda: 7000
        engine._ran_out()
        assert heard == [(PlaybackState.ENDED, "")]
        assert engine._player.calls[-1][0] == "stop"
        # Stopped, libvlc no longer knows. Whoever tells a film that ended
        # from one that broke off asks after that.
        engine._player.get_time = lambda: -1
        engine._on_state(None, PlaybackState.STOPPED)
        assert engine.position_ms == 7000
        engine.play()
        assert engine.position_ms == 0
        assert len(engine.media) == 2, "Play has to open the disc again"
        engine.release()

    def test_every_pause_and_resume_is_somebodys(self, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        heard: list[PlaybackState] = []
        engine.open(MediaTarget.blu_ray(Path("disc")))
        engine._on_state(None, PlaybackState.PLAYING)
        engine.add_listener(lambda event: heard.append(event.state))
        engine._player.calls.clear()
        for state in (PlaybackState.PAUSED, PlaybackState.PLAYING):
            engine.toggle_pause()
            engine._on_state(None, state)
        assert heard == [PlaybackState.PAUSED, PlaybackState.PLAYING]
        assert [name for name, _who in engine._player.calls] == ["pause", "pause"]
        engine.release()

    def test_only_a_film_that_plays_is_watched(self, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        engine.open(MediaTarget.blu_ray(Path("disc")))
        end = engine._end
        for state, watched in (
            (PlaybackState.OPENING, False),
            (PlaybackState.PLAYING, True),
            (PlaybackState.PAUSED, False),
            (PlaybackState.STOPPED, False),
        ):
            engine._on_state(None, state)
            assert end._wanted() is watched
        engine._on_state(None, PlaybackState.PLAYING)
        engine._asked += 1  # another disc is on its way
        assert not end._wanted()
        engine.release()

    def test_whatever_somebody_asks_for_puts_the_end_off(self, monkeypatch) -> None:
        from wti_player.engine.base import NavAction

        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        engine.open(MediaTarget.blu_ray(Path("disc")))
        engine._on_state(None, PlaybackState.PLAYING)
        engine._vlc = SimpleNamespace(
            NavigateMode=SimpleNamespace(up=SimpleNamespace(value=1)),
            libvlc_media_player_navigate=lambda *_args: None,
        )
        put_off: list[int] = []
        monkeypatch.setattr(engine._end, "start_over", lambda: put_off.append(1))
        asks = (
            engine.toggle_pause,
            engine.pause,
            engine.play,
            lambda: engine.seek(1000),
            lambda: engine.select_title(1),
            lambda: engine.select_chapter(1),
            lambda: engine.navigate(NavAction.UP),
            engine.stop,
        )
        for number, ask in enumerate(asks, start=1):
            ask()
            assert len(put_off) == number
        engine.release()

    def test_only_a_blu_ray_is_watched(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        engine.open(MediaTarget.blu_ray(tmp_path))
        first = engine._end
        assert first is not None
        engine.open(MediaTarget.file(tmp_path / "01.wav"))
        assert engine._end is None
        assert first._closed.is_set()

    def test_with_the_repairs_off_nothing_is_different(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        engine = _engine()
        for target in (
            MediaTarget.blu_ray(tmp_path),
            MediaTarget.file(tmp_path / "01.wav"),
            MediaTarget.dvd_title([tmp_path / "VTS_01_1.VOB"]),
        ):
            engine.open(target)
            assert engine._end is None
            assert engine.media[-1].options == [
                ":bluray-menu", ":dvdnav-menu", *target.options,
            ]
        engine._on_state(None, PlaybackState.PLAYING)
        engine.toggle_pause()
        assert engine._player.calls[-1][0] == "pause"


class TestWhatReadsAFile:
    @pytest.mark.parametrize(
        ("name", "reader"),
        [
            ("01.wav", ":demux=dts,wav,avformat"),
            ("01.WAV", ":demux=dts,wav,avformat"),
            ("1 Audio Track.aiff", ":demux=avformat"),
            ("1 Audio Track.aif", ":demux=avformat"),
            ("1 Audio Track.cdda", ":demux=avformat"),
            # Nothing plays one of these as a file, so nothing opens one.
            ("film.mkv", ":demux=none"),
            ("playlist", ":demux=none"),
        ],
    )
    def test_a_file_has_its_reader_named(self, monkeypatch, tmp_path, name, reader) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        engine.open(MediaTarget.file(tmp_path / name))
        options = engine.media[-1].options
        assert reader in options
        assert ":no-sub-autodetect-file" in options
        # FFmpeg guesses unless it is told, even once it has been chosen.
        told = [option for option in options if option.startswith(":avformat-format=")]
        assert told == {
            ":demux=avformat": [":avformat-format=aiff"],
            ":demux=dts,wav,avformat": [":avformat-format=wav"],
            ":demux=none": [],
        }[reader]

    def test_a_dvds_video_has_its_reader_named(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        engine = _engine()
        engine.open(MediaTarget.dvd_title([tmp_path / "VTS_01_1.VOB"]))
        assert ":demux=ps" in engine.media[-1].options

    def test_a_disc_is_read_by_what_its_address_names(self, tmp_path) -> None:
        for target in (
            MediaTarget.blu_ray(tmp_path),
            MediaTarget.dvd(tmp_path / "film.iso"),
            MediaTarget.audio_cd("E:\\", track=1),
        ):
            assert target.reader_options == ()


class TestABuiltApp:
    @pytest.fixture
    def built(self, monkeypatch, tmp_path) -> Path:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "app"), raising=False)
        monkeypatch.setenv(libvlc_loader.VLC_HOME_ENV, str(tmp_path / "elsewhere"))
        return tmp_path

    def test_does_not_look_for_an_engine_outside_itself(self, built, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        homes = libvlc_loader.candidate_homes()
        assert homes[0] == built / "app" / "vlc"
        assert built / "elsewhere" not in homes

    def test_with_the_repairs_off_it_still_does(self, built, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        assert libvlc_loader.candidate_homes()[0] == built / "elsewhere"

    def test_a_source_checkout_may_still_be_pointed_elsewhere(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        monkeypatch.setenv(libvlc_loader.VLC_HOME_ENV, str(tmp_path))
        assert libvlc_loader.candidate_homes()[0] == tmp_path


class TestTheLog:
    @pytest.fixture(autouse=True)
    def _small(self, monkeypatch) -> None:
        from wti_player.engine import log_limit

        monkeypatch.setattr(log_limit, "LIMIT", 10_000)
        monkeypatch.setattr(log_limit, "KEEP", 1_000)

    def test_a_log_that_grows_too_long_keeps_both_its_ends(self, tmp_path) -> None:
        from wti_player.engine import log_limit

        path = tmp_path / "player.log"
        with path.open("ab", buffering=0) as writer:
            writer.write(b"--- Goldwing ---\n")
            for number in range(2000):
                writer.write(b"line %d\n" % number)
            assert log_limit.trim(path)
            cut = path.read_bytes()
            assert len(cut) < 3_000
            assert cut.startswith(b"--- Goldwing ---\nline 0\n")
            assert cut.endswith(b"line 1999\n")
            assert log_limit.LEFT_OUT in cut

            # The writer never knew, and has not left a hole behind it.
            writer.write(b"after\n")
        assert path.read_bytes() == cut + b"after\n"
        assert not log_limit.trim(path)

    def test_a_log_that_never_stops_never_gets_long(self, tmp_path) -> None:
        from wti_player.engine import log_limit

        path = tmp_path / "player.log"
        with path.open("ab", buffering=0) as writer:
            for _ in range(50):
                writer.write(b"object not playing playlist !\n" * 500)
                log_limit.trim(path)
                assert path.stat().st_size <= log_limit.LIMIT
        assert path.read_bytes().count(log_limit.LEFT_OUT) < 10

    def test_a_log_that_is_not_there_is_nobodys_problem(self, tmp_path) -> None:
        from wti_player.engine import log_limit

        assert not log_limit.trim(tmp_path / "none.log")

    @pytest.mark.parametrize("on", [True, False])
    def test_it_is_looked_after_from_the_start(self, tmp_path, monkeypatch, on) -> None:
        from wti_player import app

        kept: list[Path] = []
        monkeypatch.setattr(repairs, "ON", on)
        monkeypatch.setattr(app, "keep_small", kept.append)
        monkeypatch.setattr(sys, "stderr", sys.stderr)
        monkeypatch.setattr(os, "dup2", lambda *_args: None)
        path = tmp_path / "player.log"
        assert app.start_logging(path)
        assert kept == ([path] if on else [])


class TestALibraryThatIsNotOurs:
    """Linux: one that came in with a disc. Asked again whenever something plays."""

    @pytest.fixture
    def came_in(self, monkeypatch) -> list[str]:
        from wti_player.engine import vlc_engine

        there: list[str] = []

        def refuse() -> None:
            if there:
                raise libvlc_loader.RuntimeRefused(f"not ours: {there[0]}")

        monkeypatch.setattr(vlc_engine, "refuse_strangers", refuse)
        return there

    def test_stops_the_disc_that_brought_it(self, came_in, tmp_path) -> None:
        engine = _engine()
        heard: list = []
        engine.add_listener(lambda event: heard.append((event.state, event.message, event.refused)))
        engine.open(MediaTarget.blu_ray(tmp_path))
        came_in.append("libaacs.so.0")
        engine._on_state(None, PlaybackState.PLAYING)
        engine._stopping.join(5)
        assert heard[-1] == (PlaybackState.ERROR, "not ours: libaacs.so.0", True)
        assert PlaybackState.PLAYING not in [state for state, _message, _refused in heard]
        assert engine._player.calls[-1][0] == "stop"

    def test_a_dvd_that_is_stopped_for_it_has_not_come_to_its_end(self, came_in, tmp_path) -> None:
        # libvlc says that of a DVD whose reading stops. The window would write
        # "That is the end" over the reason.
        engine = _engine()
        heard: list = []
        engine.add_listener(lambda event: heard.append(event.state))
        engine.open(MediaTarget.dvd(tmp_path))
        came_in.append("libdvdcss.so.2")
        for state in (PlaybackState.OPENING, PlaybackState.PLAYING, PlaybackState.ENDED):
            engine._on_state(None, state)
        engine._stopping.join(5)
        assert heard[-1] is PlaybackState.ERROR
        came_in.clear()
        for state in (PlaybackState.OPENING, PlaybackState.PLAYING, PlaybackState.ENDED):
            engine._on_state(None, state)
        assert heard[-1] is PlaybackState.ENDED, "the end of one that did play"

    def test_and_nothing_plays_after_it(self, came_in, tmp_path) -> None:
        engine = _engine()
        came_in.append("libdvdcss.so.2")
        engine.open(MediaTarget.file(tmp_path / "01.wav"))
        assert engine.state is PlaybackState.ERROR
        assert "play" not in [name for name, _thread in engine._player.calls]

    def test_what_was_on_when_it_was_found_stops_too(self, came_in, tmp_path, monkeypatch) -> None:
        engine = _engine()
        heard: list = []
        engine.add_listener(heard.append)
        engine.open(MediaTarget.blu_ray(tmp_path))
        engine._on_state(None, PlaybackState.PLAYING)
        watch, stop = engine._end, engine._player.stop
        # libvlc says so from inside the call.
        monkeypatch.setattr(
            engine._player, "stop",
            lambda: (stop(), [engine._on_state(None, x) for x in (PlaybackState.ENDED, PlaybackState.STOPPED)]),
        )
        came_in.append("libdvdcss.so.2")
        engine.open(MediaTarget.dvd(tmp_path))
        assert engine._player.calls[-1][0] == "stop", "the film before played on"
        assert engine._end is None and watch._closed.is_set()
        assert engine.state is PlaybackState.ERROR
        assert PlaybackState.ENDED not in [event.state for event in heard]
        assert heard[-1].message == "not ours: libdvdcss.so.2", "the last word"
        assert heard[-1].refused, "and it is not about the disc"
        # Play asks for the new one, not for the film the player still holds.
        plays = [name for name, _thread in engine._player.calls].count("play")
        said = len(heard)
        engine.toggle_pause()
        assert [name for name, _thread in engine._player.calls].count("play") == plays
        assert heard[said:] and heard[-1].refused
