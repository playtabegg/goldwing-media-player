"""A DVD's sounds, subtitles and sectors, as its tables give them.

What the numbers mean was read off a disc that dvdauthor made: ``0100656e`` is
a subtitle in English, and ``80020300`` one that is stream 2 on a wide screen
and stream 3 between two bars.
"""

from __future__ import annotations

import dataclasses
import struct

import pytest

from tests.fixtures.authoring import pages, videots
from wti_player.engine.base import Track
from wti_player.formats import dvd_vm as vm
from wti_player.formats import ifo

names = pytest.importorskip("wti_player.ui.track_names")


@pytest.fixture
def disc(tmp_path):
    return pages.write(tmp_path / "disc")


def rewritten(disc, *changes: tuple[int, bytes]) -> ifo.Disc:
    """The disc again, with these bytes of its title set's table changed."""
    path = disc / "VIDEO_TS" / "VTS_01_0.IFO"
    data = bytearray(path.read_bytes())
    for place, new in changes:
        data[place : place + len(new)] = new
    path.write_bytes(data)
    return ifo.read(disc)


def chain_at(disc, number: int) -> int:
    """Where in the file one of the title chains is."""
    data = (disc / "VIDEO_TS" / "VTS_01_0.IFO").read_bytes()
    table = struct.unpack_from(">I", data, 0xCC)[0] * videots.SECTOR
    return table + struct.unpack_from(">I", data, table + 8 + (number - 1) * 8 + 4)[0]


class TestStreams:
    def test_a_wide_film_has_every_subtitle_twice(self, disc) -> None:
        film = ifo.read(disc).title(pages.FILM)
        assert [(line.language, line.stream, line.copies) for line in film.subtitles] == [
            ("en", 0x20, (0x21,)), ("ja", 0x22, (0x23,)),
        ]
        assert [(sound.language, sound.stream) for sound in film.audio] == [("en", 0x80)]

    def test_and_one_in_the_old_shape_has_each_once(self, disc) -> None:
        read = rewritten(
            disc,
            (0x200, struct.pack(">H", videots.NTSC_NARROW)),
            (chain_at(disc, 1) + 0x1C, struct.pack(">II", 0x8300_0000, 0x8400_0000)),
        )
        lines = read.title(pages.FILM).subtitles
        assert [(line.stream, line.copies) for line in lines] == [(0x23, ()), (0x24, ())]

    def test_what_the_title_does_not_have_has_no_number(self, disc) -> None:
        read = rewritten(disc, (chain_at(disc, 1) + 0x0C, b"\0\0"), (chain_at(disc, 1) + 0x20, b"\0"))
        film = read.title(pages.FILM)
        assert film.audio[0].stream is None
        assert [line.stream for line in film.subtitles] == [0x20, None]

    @pytest.mark.parametrize(
        ("coding", "word", "stream"),
        [(0, 0x8200, 0x82), (6, 0x8100, 0x89), (4, 0x8000, 0xA0), (2, 0x8300, 0xC3), (1, 0x8000, None)],
    )
    def test_a_sounds_number_goes_by_how_it_is_coded(self, disc, coding, word, stream) -> None:
        read = rewritten(
            disc,
            (0x204, bytes([coding << 5 | 1 << 2])),
            (chain_at(disc, 1) + 0x0C, struct.pack(">H", word)),
        )
        assert read.title(pages.FILM).audio[0].stream == stream

    def test_what_they_are_for(self, disc) -> None:
        read = rewritten(disc, (0x204 + 5, b"\x03"), (0x256 + 5, b"\x05"), (0x25C + 5, b"\x09"))
        film = read.title(pages.FILM)
        assert film.audio[0].purpose == ifo.COMMENTARY
        assert [line.purpose for line in film.subtitles] == [ifo.CAPTIONS, ifo.FORCED]


class TestATitlesOwnSectors:
    def test_each_title_of_a_shared_file_has_its_own(self, disc) -> None:
        read = ifo.read(disc)
        runs = [title.sectors for title in read.titles]
        assert all(len(run) == 1 for run in runs)
        assert runs[0][0][0] == 0
        assert runs[1][0][0] == runs[0][0][1] + 1
        assert runs[2][0][0] == runs[1][0][1] + 1

    def test_a_chapter_is_where_its_cell_starts(self, disc) -> None:
        film = ifo.read(disc).title(pages.FILM)
        whole = film.sectors[0][1] + 1
        assert film.places == ((0, 0), (1000, whole // 3), (2000, 2 * whole // 3), (3000, whole))

    def test_a_gap_makes_two_runs(self, disc) -> None:
        cells = chain_at(disc, 1)
        data = (disc / "VIDEO_TS" / "VTS_01_0.IFO").read_bytes()
        first = cells + struct.unpack_from(">H", data, cells + 0xE8)[0]
        read = rewritten(disc, (first + 24 + 0x08, struct.pack(">I", 2)), (first + 24 + 0x14, struct.pack(">I", 2)))
        film = read.title(pages.FILM)
        assert len(film.sectors) >= 2
        assert film.places[-1][1] == sum(last - first + 1 for first, last in film.sectors)

    @pytest.mark.parametrize("flags", [0x50, 0x90, 0xD0, 0x04])
    def test_a_choice_of_angles_is_left_the_way_it_lies(self, disc, flags) -> None:
        cells = chain_at(disc, 1)
        data = (disc / "VIDEO_TS" / "VTS_01_0.IFO").read_bytes()
        first = cells + struct.unpack_from(">H", data, cells + 0xE8)[0]
        film = rewritten(disc, (first + 24, bytes([flags]))).title(pages.FILM)
        assert film.sectors == film.places == ()

    def film_with(self, tmp_path, *, count: int = 1, others=(), clock=(), **more) -> ifo.Title:
        """A film of forty sectors in two cells of ten seconds.

        ``others`` are chains of its set that no title starts with.
        """
        root = pages.write_one_page(tmp_path / "film")
        cells = (videots.CellSpec(10_000, 0, 9), videots.CellSpec(10_000, 10, 39))
        titles = [videots.TitleSpec(cells=cells, **more)] * count + list(others)
        # Of these, 5 lies before the cell it is said to be in and 99 behind it.
        clock = clock or (1, 2, 4, 8, 9, 12, 5, 20, 38, 99)
        (root / "VIDEO_TS" / "VTS_01_0.IFO").write_bytes(
            videots.build_vts(titles, clocks={1: (2, clock)}, named=count)
        )
        return ifo.read(root).titles[0]

    def test_a_discs_own_clock_says_more(self, tmp_path) -> None:
        """Every two seconds. What does not go on from the one before is left out."""
        film = self.film_with(tmp_path)
        assert film.sectors == ((0, 39),)
        assert film.places == (
            (0, 0), (2000, 1), (4000, 2), (6000, 4), (8000, 8),
            (10_000, 10), (12_000, 12), (16_000, 20), (18_000, 38), (20_000, 40),
        )

    def test_one_that_stands_still_or_goes_back_is_not_followed(self, tmp_path) -> None:
        film = self.film_with(tmp_path, clock=(3, 6, 6, 5, 9, 12, 12, 11, 30))
        assert film.places == (
            (0, 0), (2000, 3), (4000, 6), (10_000, 10), (12_000, 12), (18_000, 30), (20_000, 40),
        )

    @pytest.mark.parametrize("wrong", [b"\xff\xff\xff\xff", b"\x00\x00\x00\x01", b"\x00\x00\x00\x00"])
    def test_a_clock_that_is_nonsense_is_not_missed(self, disc, wrong) -> None:
        before = ifo.read(disc).title(pages.FILM).places
        assert rewritten(disc, (0xD4, wrong)).title(pages.FILM).places == before

    #: The rest of a film, and a chain that has only commands.
    MORE = videots.TitleSpec(cells=(videots.CellSpec(10_000, 40, 49),))

    @staticmethod
    def only(*commands: bytes, following: int = 0) -> videots.TitleSpec:
        return videots.TitleSpec(
            cells=(), chapter_cells=(), before=commands, neighbours=(following, 0, 0)
        )

    LINKS = (
        pages.link(2),
        pages.link(2, when=(3, 1)),
        pages.put_and_link(3, 1, 2),
        bytes.fromhex("5604000004000002"),  # The lit button is set with it.
    )

    @pytest.mark.parametrize("link", LINKS)
    @pytest.mark.parametrize("where", ["before", "after", "cell_commands"])
    def test_a_command_can_lead_on_to_a_film_no_table_names(self, tmp_path, where, link) -> None:
        film = self.film_with(tmp_path, others=(self.MORE,), **{where: (link,)})
        assert film.sectors == film.places == ()
        # To a chain that is a film of its own it is only what comes next.
        film = self.film_with(tmp_path, count=2, **{where: (link,)})
        assert film.sectors == ((0, 39),)

    @pytest.mark.parametrize("link", LINKS)
    def test_one_that_has_only_commands_is_no_more_of_the_film(self, tmp_path, link) -> None:
        for ending in (
            self.only(pages.call_root()),
            self.only(pages.link(2)),
            self.only(following=1),
            self.only(pages.link(9)),
        ):
            film = self.film_with(tmp_path, others=(ending,), after=(link,))
            assert film.sectors == ((0, 39),)
            assert len(film.places) == 10

    def test_but_what_comes_after_the_commands_can_be(self, tmp_path) -> None:
        for ending in (self.only(pages.link(3)), self.only(following=3)):
            film = self.film_with(tmp_path, others=(ending, self.MORE), after=(pages.link(2),))
            assert film.sectors == film.places == ()

    def test_each_command_is_looked_at_once(self, tmp_path, monkeypatch) -> None:
        """However many titles there are: a table can claim ninety-nine, and this runs at a press."""
        asked = []
        real = ifo.chain_linked_to
        monkeypatch.setattr(ifo, "chain_linked_to", lambda word: asked.append(word) or real(word))
        round_and_round = tuple(self.only(pages.link(n), pages.link(n + 1)) for n in range(41, 60))
        film = self.film_with(tmp_path, count=40, others=round_and_round, after=(pages.link(41),))
        assert film.sectors == ((0, 39),)
        assert len(asked) == 40 + 2 * 19

    def test_a_title_can_have_only_commands(self, tmp_path) -> None:
        film = self.film_with(tmp_path)
        assert not film.only_commands
        way = videots.TitleSpec(cells=(), before=(pages.play(2),))
        (tmp_path / "film" / "VIDEO_TS" / "VTS_01_0.IFO").write_bytes(
            videots.build_vts([way, videots.TitleSpec(cells=(videots.CellSpec(1000, 0, 9),))])
        )
        titles = ifo.read(tmp_path / "film").titles
        assert [title.only_commands for title in titles[:2]] == [True, False]

    def test_nor_is_a_chain_that_is_not_there(self, tmp_path) -> None:
        assert self.film_with(tmp_path, after=(pages.link(7),)).sectors == ((0, 39),)

    def test_a_next_chain_with_only_commands(self, tmp_path) -> None:
        film = self.film_with(
            tmp_path, others=(self.only(pages.call_root()),), neighbours=(2, 0, 0)
        )
        assert film.sectors == ((0, 39),)

    def test_so_is_one_that_goes_on_in_another_chain(self, disc) -> None:
        film = rewritten(disc, (chain_at(disc, 1) + 0x9C, b"\x00\x02")).title(pages.FILM)
        assert film.sectors == film.places == ()

    def test_and_a_cell_that_ends_before_it_begins(self, disc) -> None:
        cells = chain_at(disc, 2)
        data = (disc / "VIDEO_TS" / "VTS_01_0.IFO").read_bytes()
        first = cells + struct.unpack_from(">H", data, cells + 0xE8)[0]
        clip = rewritten(disc, (first + 0x14, b"\0\0\0\0")).title(pages.FIRST_CLIP)
        assert clip.sectors == clip.places == ()


class TestNames:
    @pytest.mark.parametrize(
        ("code", "word"),
        [("en", "English"), ("ja", "Japanese"), ("DE", "German"), ("iw", "Hebrew"),
         ("", ""), ("xx", ""), ("\0\0", ""), ("e", ""), ("é1", "")],
    )
    def test_two_letters_in_words(self, code, word) -> None:
        assert names.language_in_words(code) == word

    def test_a_films_tracks(self, disc) -> None:
        film = ifo.read(disc).title(pages.FILM)
        assert names.streams_of(film) == (0x80, 0x20, 0x22, 0x21, 0x23)
        engines = [
            Track(-1, "Subtitles off"), Track(1, "Track 1", 0x20), Track(2, "Track 2", 0x22),
            Track(3, "Track 3", 0x21), Track(4, "Track 4", 0x23), Track(5, "Track 5"),
        ]
        shown = names.named(engines, film.subtitles)
        assert [(track.identifier, track.name) for track in shown] == [
            (-1, "Subtitles off"), (1, "English"), (2, "Japanese"), (5, "Track 5"),
        ]

    def test_two_in_one_language_are_told_apart(self) -> None:
        sounds = [
            ifo.AudioStream(0, "AC-3", "en", 6, stream=0x80),
            ifo.AudioStream(1, "AC-3", "en", 2, stream=0x81),
            ifo.AudioStream(2, "AC-3", "en", 2, purpose=ifo.COMMENTARY, stream=0x82),
            ifo.AudioStream(3, "AC-3", "", 2, stream=0x83),
        ]
        engines = [Track(n, f"Track {n + 1}", 0x80 + n) for n in range(4)]
        assert [track.name for track in names.named(engines, sounds)] == [
            "English", "English 2", "English (commentary)", "Track 4",
        ]

    def test_an_engine_that_knows_no_numbers_is_left_alone(self, disc) -> None:
        film = ifo.read(disc).title(pages.FILM)
        engines = [Track(-1, "Audio off"), Track(1, "Track 1")]
        assert names.named(engines, film.audio) == engines

    def test_a_title_without_numbers_names_none(self, disc) -> None:
        film = ifo.read(disc).title(pages.FILM)
        bare = dataclasses.replace(
            film,
            audio=tuple(dataclasses.replace(sound, stream=None) for sound in film.audio),
            subtitles=(),
        )
        assert names.streams_of(bare) == ()


class TestTheDiscsMemory:
    def test_nothing_is_chosen_when_a_disc_goes_in(self) -> None:
        system = vm.Registers.of_a_player().system
        assert vm.chosen_sound(system) is None
        assert vm.chosen_subtitles(system) is None

    def test_chosen_and_hidden_again(self) -> None:
        system = vm.Registers.of_a_player().system
        vm.choose_subtitles(system, 1)
        vm.choose_sound(system, 2)
        assert (vm.chosen_sound(system), vm.chosen_subtitles(system)) == (2, 1)
        vm.choose_subtitles(system, None)
        assert vm.chosen_subtitles(system) is None
        assert system[vm.SPRM_SUBTITLE_STREAM] == 1
