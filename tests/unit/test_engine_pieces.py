"""A part of a file, played as if it were a file of its own."""

from __future__ import annotations

import random
import sys

import pytest

from wti_player import repairs
from wti_player.engine import pieces as pieces_module
from wti_player.engine.base import MediaKind, MediaTarget
from wti_player.engine.introduction import (
    MOST_STREAMS,
    PADDING_SECTOR,
    believed,
    closing,
    introduction,
    streams_in,
)
from wti_player.engine.pieces import HELPING, MOST_MISSES, PATCH, SECTOR, Pieces


@pytest.fixture
def vob(tmp_path):
    """Twenty sectors, each full of its own number."""
    path = tmp_path / "VTS_01_0.VOB"
    path.write_bytes(b"".join(bytes([number]) * SECTOR for number in range(20)))
    return path


def everything(pieces: Pieces, step: int = 700) -> bytes:
    assert pieces.open()
    out = bytearray()
    while found := pieces.read(step):
        out += found
    pieces.close()
    return bytes(out)


class TestReading:
    def test_only_the_sectors_that_were_asked_for(self, vob) -> None:
        pieces = Pieces(vob, [(3, 4), (9, 9)])
        assert pieces.size == 3 * SECTOR
        assert everything(pieces) == b"\x03" * SECTOR + b"\x04" * SECTOR + b"\x09" * SECTOR

    def test_from_any_place_in_them(self, vob) -> None:
        pieces, dice = Pieces(vob, [(3, 4), (9, 11), (0, 0)]), random.Random(3)
        whole = everything(pieces)
        assert pieces.open()
        for _ in range(300):
            place, count = dice.randrange(len(whole) + 1), dice.randrange(1, 5000)
            assert pieces.seek(place)
            found = pieces.read(count)
            assert found == whole[place : place + len(found)]
            assert found or place == len(whole)

    def test_not_past_the_end(self, vob) -> None:
        pieces = Pieces(vob, [(0, 1)])
        assert pieces.open()
        assert not pieces.seek(2 * SECTOR + 1)
        assert not pieces.seek(-1)
        assert pieces.seek(2 * SECTOR)
        assert pieces.read(100) == b""

    def test_runs_that_make_no_sense_are_left_out(self, vob) -> None:
        assert everything(Pieces(vob, [(5, 4), (-3, 1), (6, 6)])) == b"\x06" * SECTOR

    def test_a_file_that_ends_too_soon_is_the_end(self, vob) -> None:
        assert everything(Pieces(vob, [(19, 40)])) == b"\x13" * SECTOR

    def test_a_file_that_is_gone(self, vob) -> None:
        pieces = Pieces(vob, [(0, 1)])
        vob.unlink()
        assert not pieces.open()
        assert pieces.read(10) is None
        assert not pieces.seek(0)
        pieces.close()

    def test_opened_again_it_starts_again(self, vob) -> None:
        pieces = Pieces(vob, [(2, 3)])
        assert everything(pieces) == everything(pieces)


class TestTheTarget:
    def test_a_page_is_its_sectors(self, vob) -> None:
        target = MediaTarget.dvd_page(vob, ((3, 4),))
        assert target.kind is MediaKind.DVD_VIDEO
        assert target.source == vob
        assert target.sectors == ((3, 4),)
        assert not target.options

    def test_a_page_that_is_the_whole_file_is_the_file(self, vob) -> None:
        assert MediaTarget.dvd_page(vob, ((0, 19),)) == MediaTarget.dvd_title([vob])


def packet(code: int, *, inside: int | None = None, size: int = 60) -> bytes:
    body = b"\x81\x00\x00" + (bytes([inside]) if inside is not None else b"") + b"\x55" * size
    return b"\x00\x00\x01" + bytes([code]) + len(body).to_bytes(2, "big") + body


def sector(*packets: bytes, stuffing: int = 0) -> bytes:
    head = b"\x00\x00\x01\xba" + b"\x44\x00\x04\x00\x04\x01\x01\x89\xc3" + bytes([0xF8 | stuffing])
    body = head + b"\xff" * stuffing + b"".join(packets)
    return body + packet(0xBE, size=SECTOR - len(body) - 9)


class TestSeveralFilesAsOne:
    @pytest.fixture
    def film(self, tmp_path):
        """Three files: sectors 0 to 4, 5 to 7 and 8 to 11."""
        paths, number = [], 0
        for place, count in enumerate((5, 3, 4), start=1):
            path = tmp_path / f"VTS_01_{place}.VOB"
            path.write_bytes(b"".join(bytes([number + n]) * SECTOR for n in range(count)))
            number += count
            paths.append(path)
        return paths

    def test_one_after_another(self, film) -> None:
        whole = b"".join(path.read_bytes() for path in film)
        pieces = Pieces(film)
        assert pieces.size == len(whole)
        assert everything(pieces) == whole
        assert everything(pieces, step=5 * SECTOR) == whole

    def test_sectors_are_counted_through_all_of_them(self, film) -> None:
        found = everything(Pieces(film, [(3, 8), (11, 11)]))
        assert [found[place] for place in range(0, len(found), SECTOR)] == [3, 4, 5, 6, 7, 8, 11]

    def test_from_any_place_in_them(self, film) -> None:
        whole, dice = b"".join(path.read_bytes() for path in film), random.Random(9)
        pieces = Pieces(film)
        assert pieces.open()
        for _ in range(300):
            place = dice.randrange(len(whole) + 1)
            assert pieces.seek(place)
            found = pieces.read(dice.randrange(1, 9000))
            # Nothing is the end, and never the seam between two files.
            assert found == whole[place : place + len(found)]
            assert found or place == len(whole)

    def test_one_that_goes_missing_is_an_error_and_not_the_end(self, film) -> None:
        pieces = Pieces(film)
        assert pieces.open()
        film[1].unlink()
        assert pieces.seek(5 * SECTOR)
        assert pieces.read(10) is None
        assert pieces.seek(0)
        assert pieces.read(1) == b"\x00"

    def test_a_large_wish_gets_a_small_helping(self, tmp_path) -> None:
        """libvlc waits for all of what it asked for, and it asks for 16 MB."""
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(bytes(range(256)) * 8 * 200)
        pieces = Pieces(path)
        assert pieces.open()
        assert len(pieces.read(1 << 24)) == HELPING
        assert everything(pieces, step=1 << 24) == path.read_bytes()

    def test_no_more_than_one_is_open(self, film) -> None:
        pieces = Pieces(film)
        assert pieces.open()
        first = pieces._handle
        assert pieces.seek(9 * SECTOR)
        assert pieces.read(1) == b"\x09"
        assert first.closed and not pieces._handle.closed
        last = pieces._handle
        pieces.close()
        assert last.closed


class TestTheIntroduction:
    def test_it_names_them_in_order_at_the_films_own_moment(self) -> None:
        first = sector(packet(0xE0), stuffing=3)
        made = introduction(first, (0x80, 0xC1, 0x20, 0x22))
        assert len(made) == SECTOR
        assert made.startswith(first[:17])
        assert streams_in(made) == {0x80, 0xC1, 0x20, 0x22}
        places = [made.index(b"\x81\x00\x00\x80"), made.index(b"\x01\xc1"), made.index(b"\x81\x00\x00\x20")]
        assert places == sorted(places)

    def test_it_says_nothing_about_a_file_that_is_no_dvds(self) -> None:
        assert introduction(b"#EXTM3U\n" * 300, (0x20,)) == b""
        assert introduction(b"", (0x20,)) == b""
        assert introduction(sector(), ()) == b""

    def test_what_is_in_a_film(self) -> None:
        film = sector(packet(0xBB, size=9), packet(0xE0)) + sector(packet(0xBD, inside=0x81))
        assert streams_in(film) == {0xE0, 0x81}
        assert streams_in(film + sector(packet(0xC0))[:900]) == {0xE0, 0x81}
        assert streams_in(b"\x00" * SECTOR * 3) == set()

    def test_nonsense_is_got_through(self) -> None:
        dice = random.Random(12)
        for _ in range(200):
            made = bytearray(sector(packet(0xE0), packet(0xBD, inside=0x80)))
            for _ in range(dice.randrange(1, 40)):
                made[dice.randrange(len(made))] = dice.choice((0, 1, 0xBD, 0xFF, dice.randrange(256)))
            streams_in(bytes(made))
            introduction(bytes(made), (0x20, 0x80))

    def test_a_sound_that_is_not_there_is_not_named(self) -> None:
        """libvlc would start with it, and the film would be silent."""
        assert believed((0x80, 0x81, 0x20), {0xE0, 0x80, 0x81}) == (0x80, 0x81, 0x20)
        assert believed((0x80, 0x81, 0x20), {0xE0, 0x80}) == (0x20,)
        assert believed((0x20, 0x22, 0x20), set()) == (0x20, 0x22)

    def test_no_more_than_libvlc_can_take(self) -> None:
        assert len(believed(range(0x20, 0x40), set())) == MOST_STREAMS

    def test_in_front_of_the_film(self, tmp_path) -> None:
        path = tmp_path / "VTS_01_1.VOB"
        film = sector(packet(0xE0)) + sector(packet(0xBD, inside=0x80))
        path.write_bytes(film)
        pieces = Pieces(path, streams=(0x80, 0x20))
        found = everything(pieces)
        assert found[SECTOR:] == film
        assert streams_in(found[:SECTOR]) == {0x80, 0x20}
        assert pieces.introduced == (0x80, 0x20)
        assert pieces.size == len(found)

    def test_nothing_in_front_of_what_is_no_film(self, vob) -> None:
        pieces = Pieces(vob, streams=(0x20,))
        assert everything(pieces) == vob.read_bytes()
        assert pieces.introduced == ()


def marks(data: bytes) -> list[int]:
    """The times that the packets say which are only there for them."""
    found, at = [], 0
    while (at := data.find(b"\x00\x00\x01\xf3", at)) >= 0:
        a, b, c, d, e = data[at + 9 : at + 14]
        assert a >> 4 == 2 and a & 1 and c & 1 and e & 1
        ticks = (a >> 1 & 7) << 30 | b << 22 | (c >> 1) << 15 | d << 7 | e >> 1
        found.append(ticks // 90)
        at += 4
    return found


class TestHowLongAFilmIs:
    """libvlc takes the last time in it less the first one, and a title can have several clocks."""

    @pytest.fixture
    def vob(self, tmp_path):
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(sector(packet(0xE0)) * 20)
        return path

    @staticmethod
    def apart(front: bytes, back: bytes) -> int:
        (before,), (after,) = marks(front), marks(back)
        return after - before

    def test_it_is_nearly_what_the_disc_says(self, vob) -> None:
        """A little less, so that a film with one clock is still seen to be longer."""
        pieces = Pieces(vob, streams=(0x20,), places=((0, 0), (9000, 5), (210_000, 20)))
        found = everything(pieces)
        assert found[SECTOR:-SECTOR] == vob.read_bytes()
        assert len(found) == pieces.size == 22 * SECTOR
        assert self.apart(found[:SECTOR], found[-SECTOR:]) == 206_900
        assert streams_in(found[:SECTOR]) >= {0x20}

    def test_also_for_one_with_nothing_to_introduce(self, vob) -> None:
        pieces = Pieces(vob, places=((0, 0), (9000, 20)))
        assert len(everything(pieces)) == 22 * SECTOR
        assert pieces.introduced == ()

    @pytest.mark.parametrize("length", [2000, 90_000, 9 * 3600 * 1000, 26 * 3600 * 1000])
    def test_a_very_long_one(self, length) -> None:
        front = introduction(sector(packet(0xE0)), (), measured=True)
        assert self.apart(front, closing(length)) == length * 99 // 100 - 1000
        assert len(closing(length)) == SECTOR

    def test_a_very_short_one(self, vob) -> None:
        assert closing(0) == closing(1000) == b""
        pieces = Pieces(vob, places=((0, 0), (900, 20)))
        assert everything(pieces) == vob.read_bytes()

    def test_there_is_room_for_it_beside_all_streams(self) -> None:
        many = believed(range(0x20, 0x40), set())
        made = introduction(sector(packet(0xE0), stuffing=7), many, measured=True)
        assert len(made) == SECTOR and len(marks(made)) == 1
        assert streams_in(made) >= set(many)

    def test_what_is_no_film_is_left_as_it_is(self, tmp_path) -> None:
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(bytes(20 * SECTOR))
        assert everything(Pieces(path, places=((0, 0), (9000, 20)))) == path.read_bytes()

    def test_times_and_places_do_not_count_it(self, vob) -> None:
        pieces = Pieces(vob, places=((0, 0), (10_000, 10), (20_000, 20)))
        assert pieces.open()
        for time in (1000, 5000, 10_000, 19_000):
            assert time - 1500 <= pieces.time_at(pieces.share_before(time, 0)) <= time
        assert pieces.time_at(1) == 20_000
        short = Pieces(vob, streams=(0x20,))
        assert short.open()
        assert short.share_before(10_000, 10_000) == pytest.approx(20.5 / 21)


class TestBetweenTwoTimes:
    def test_which_two(self, tmp_path) -> None:
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(sector(packet(0xE0)) * 20)
        pieces = Pieces(path, places=((0, 0), (10_000, 5), (30_000, 20)))
        assert pieces.times_around(0.0) == pieces.times_around(0.2) == (0, 10_000)
        assert pieces.times_around(0.3) == pieces.times_around(1.0) == (10_000, 30_000)
        assert not pieces.is_close_meshed
        assert Pieces(path, places=((0, 0), (15_000, 20))).is_close_meshed


class TestWhereATimeIs:
    @pytest.fixture
    def pieces(self, vob):
        # Ten sectors in the first second, and ten in the nine after it.
        return Pieces(vob, places=((0, 0), (1000, 10), (10_000, 20)))

    def sectors(self, pieces, time_ms: int) -> float:
        return pieces.share_before(time_ms, 10_000) * 20

    def test_by_the_discs_own_table(self, pieces) -> None:
        assert self.sectors(pieces, 0) == 0
        assert self.sectors(pieces, -300) == 0
        assert self.sectors(pieces, 500) == pytest.approx(4.5)
        assert self.sectors(pieces, 1000) == pytest.approx(9.5)
        assert self.sectors(pieces, 5500) == pytest.approx(14.5)
        assert self.sectors(pieces, 10_000) == pytest.approx(19.5)
        assert self.sectors(pieces, 99_000) == pytest.approx(19.5)

    def test_without_one_by_the_length(self, vob) -> None:
        pieces = Pieces(vob)
        assert pieces.share_before(0, 10_000) == 0
        assert pieces.share_before(5000, 10_000) == pytest.approx(9.5 / 20)

    def test_with_neither_nobody_knows(self, vob, tmp_path) -> None:
        assert Pieces(vob).share_before(500, 0) is None
        assert Pieces(tmp_path / "gone.VOB").share_before(500, 1000) is None

    def test_a_cell_of_no_length(self, vob) -> None:
        pieces = Pieces(vob, places=((0, 0), (0, 5), (1000, 20)))
        assert pieces.share_before(0, 1000) == pytest.approx(4.5 / 20)


    def test_and_back_again(self, pieces) -> None:
        for time in (0, 250, 999, 1000, 4000, 9500):
            # A sector and a half can be lost on the way, on purpose.
            found = pieces.time_at(pieces.share_before(time, 0))
            assert time - 1.5 * (100 if time <= 1000 else 900) <= found <= time
        assert pieces.length_ms == 10_000
        assert pieces.time_at(1) == 10_000
        assert pieces.time_at(0) == pieces.time_at(-1) == 0

    def test_a_place_that_has_nothing_before_the_next(self, vob) -> None:
        pieces = Pieces(vob, places=((0, 0), (1000, 0), (2000, 20)))
        assert pieces.time_at(0.5) == 1500


class _Scratched:
    """A file on a disc that cannot be read between two places.

    A system may hand over what it had read by then, or say no to all of it.
    """

    tries = 0
    hands_over = True

    def __init__(self, handle, first: int, last: int) -> None:
        self.handle, self.first, self.last = handle, first * SECTOR, (last + 1) * SECTOR
        self.place = 0

    def seek(self, place: int) -> None:
        self.place = place

    def read(self, count: int) -> bytes:
        if self.hands_over and self.place < self.first:
            count = min(count, self.first - self.place)
        if self.place < self.last and self.place + count > self.first:
            _Scratched.tries += 1
            raise OSError(5, "Input/output error")
        self.handle.seek(self.place)
        found = self.handle.read(count)
        self.place += len(found)
        return found

    def close(self) -> None:
        self.handle.close()


class TestAScratch:
    """libvlc takes one failed read for the end of the film, and reads ahead."""

    SECTORS = 20_000

    @pytest.fixture
    def scratched(self, tmp_path, monkeypatch):
        """A film of 40 MB, and a way to scratch it."""
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(b"".join(n.to_bytes(4, "big") * (SECTOR // 4) for n in range(self.SECTORS)))

        def scratch(first: int, last: int) -> Pieces:
            made, _Scratched.tries = Pieces(path), 0
            real = made._take

            def take(wanted) -> None:
                real(wanted)
                if not isinstance(made._handle, _Scratched):
                    made._handle = _Scratched(made._handle, first, last)

            monkeypatch.setattr(made, "_take", take)
            return made

        return scratch

    def lost(self, found: bytes) -> list[int]:
        """The sectors that were left out. Every other one is what it should be.

        One can be there in half, when a read began or ended in the middle of it.
        """
        out = []
        for number in range(len(found) // SECTOR):
            sector = found[number * SECTOR : (number + 1) * SECTOR]
            if sector == PADDING_SECTOR:
                out.append(number)
            elif sector != (whole := number.to_bytes(4, "big") * (SECTOR // 4)):
                pairs = zip(whole, PADDING_SECTOR, strict=True)
                assert all(byte in pair for byte, pair in zip(sector, pairs, strict=True))
                out.append(number)
        return out

    @pytest.mark.parametrize("hands_over", [True, False])
    @pytest.mark.parametrize("step", [700, SECTOR, 10 * HELPING])
    def test_a_small_one_costs_little_more_than_itself(
        self, scratched, step, hands_over, monkeypatch
    ) -> None:
        monkeypatch.setattr(_Scratched, "hands_over", hands_over)
        found = everything(scratched(5000, 5002), step)
        assert len(found) == self.SECTORS * SECTOR
        lost = self.lost(found)
        assert {5000, 5001, 5002} <= set(lost)
        assert len(lost) <= 2 * PATCH // SECTOR + 1
        assert _Scratched.tries <= 4

    def test_a_large_one_is_crossed_in_a_few_steps(self, scratched) -> None:
        found = everything(scratched(6000, 7000), HELPING)
        assert len(found) == self.SECTORS * SECTOR
        lost = self.lost(found)
        assert set(range(6000, 7001)) <= set(lost)
        assert len(lost) < 2500
        assert _Scratched.tries <= 6

    def test_a_disc_that_reads_no_more_is_the_end_and_soon(self, scratched) -> None:
        pieces = scratched(3000, self.SECTORS)
        assert pieces.open()
        while pieces.read(HELPING):
            pass
        assert pieces.read(HELPING) is None
        assert pieces._place < 10_000 * SECTOR
        assert _Scratched.tries <= MOST_MISSES + 5

    def test_nor_is_a_disc_that_is_gone_guessed_at(self, scratched) -> None:
        pieces = scratched(3000, self.SECTORS)
        assert pieces.open()
        assert pieces.seek(2990 * SECTOR)
        if sys.platform == "win32":
            # Windows keeps a file that is open. A disc that is taken out there
            # fails as this does: at the next read, with nothing at the path.
            pieces._let_go()
        pieces.paths[0].unlink()
        while found := pieces.read(SECTOR):
            assert found != PADDING_SECTOR
        assert found is None

    def test_nobody_waits_for_a_second_try(self, scratched) -> None:
        """Each one can take a drive many seconds, and Stop waits for it."""
        pieces = scratched(0, 200)
        assert pieces.open()
        real = pieces._ask

        def ask(*asked):
            pieces.unwanted = True  # Stop is pressed while the drive tries.
            return real(*asked)

        pieces._ask = ask
        _Scratched.tries = 0
        assert pieces.read(1 << 20) is None
        assert _Scratched.tries == 1
        assert pieces.read(1 << 20) is None
        assert _Scratched.tries == 1
        pieces._ask = real
        assert pieces.open()  # And Play again.
        assert pieces.read(1 << 20)

    def test_a_jump_tries_the_place_again(self, scratched) -> None:
        pieces = scratched(3000, 3001)
        assert pieces.open()
        for _ in range(3):
            tries = _Scratched.tries
            assert pieces.seek(3000 * SECTOR)
            assert pieces.read(SECTOR) == PADDING_SECTOR
            assert _Scratched.tries > tries

    def test_near_its_beginning_the_film_opens(self, tmp_path, monkeypatch, scratched) -> None:
        head = b"\x00\x00\x01\xba" + bytes(9) + b"\xf8"
        sound = head + b"\x00\x00\x01\xbd" + (SECTOR - 20).to_bytes(2, "big") + b"\x81\0\0\x80"
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(sound.ljust(SECTOR, b"\0") * 600)
        for first, opens in ((300, True), (40, True), (0, False)):
            pieces = scratched(first, first)
            pieces.streams = (0x80,)
            assert pieces.open() is opens
            assert pieces.introduced == ((0x80,) if opens else ())
            pieces.close()

    def test_a_helping_is_more_than_a_patch(self) -> None:
        assert HELPING > PATCH
        assert PATCH % SECTOR == HELPING % SECTOR == 0
        assert pieces_module.LOOK_AHEAD > HELPING


class TestATitlesTarget:
    def test_one_whole_file_is_the_engines_to_read(self, vob) -> None:
        assert MediaTarget.dvd_title([vob]).files == ()

    def test_anything_else_is_ours(self, vob, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        assert MediaTarget.dvd_title([vob, vob]).files == (vob, vob)
        target = MediaTarget.dvd_title([vob], sectors=((1, 2),), streams=(0x20,), places=((0, 0), (9, 2)))
        assert (target.files, target.sectors, target.streams) == ((vob,), ((1, 2),), (0x20,))
        assert target.places == ((0, 0), (9, 2))
        assert target.reader_options == (":demux=ps",)

    def test_with_the_repairs_off_it_is_as_it_was(self, vob, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        target = MediaTarget.dvd_title([vob, vob], sectors=((1, 2),), streams=(0x20,))
        assert target.mrl == "concat://"
        assert target.files == target.sectors == target.streams == ()
