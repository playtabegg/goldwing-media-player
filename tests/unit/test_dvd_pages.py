"""From page to page through a DVD's menu, by the disc's own programs.

The disc is ``authoring/pages``: what dvdauthor writes, and so what a finished
disc of ours has. No engine, no window and no video; only what the tables say.
"""

from __future__ import annotations

import pytest

from tests.fixtures.authoring import pages, videots
from tests.fixtures.authoring.pages import commands, disc_with, film
from wti_player import repairs
from wti_player.dvd import menu, walker
from wti_player.dvd.menu import Detour, DiscMenu
from wti_player.dvd.navigator import FOLLOW, PLAY_CHAPTER, PLAY_TITLE, UNSUPPORTED, Action
from wti_player.formats import dvd_nav, ifo
from wti_player.formats import dvd_vm as vm

#: The disc's subtitles are on, in the first language or in the second.
FIRST_LANGUAGE = 64


@pytest.fixture(autouse=True)
def _repairs_on(monkeypatch):
    monkeypatch.setattr(repairs, "ON", True)


@pytest.fixture
def disc(tmp_path):
    return pages.write(tmp_path / "disc")


@pytest.fixture
def main(disc) -> DiscMenu:
    found = menu.read(disc)
    assert isinstance(found, DiscMenu)
    return found


def press(shown: DiscMenu, button: int) -> DiscMenu | Detour:
    """Click a button, by its number, and go where it leads."""
    wanted = shown.navigator.highlight.button(button) if shown.navigator.active else None
    done = shown.navigator.click_at(wanted.x_start + 5, wanted.y_start + 5) if wanted else Action()
    if done.kind != FOLLOW:
        return Detour(done, shown.navigator.registers)
    return menu.follow(shown, done.link, shown.navigator.registers.copy())


def chain(shown: DiscMenu | Detour | None) -> int:
    assert isinstance(shown, DiscMenu), shown
    return shown.page.place.number


class TestTheMainMenu:
    def test_play_is_lit(self, main) -> None:
        assert chain(main) == pages.ROOT
        assert main.navigator.selected == 1
        assert main.name == "Main menu"

    def test_it_can_be_seen_that_it_is(self, main) -> None:
        """The picture is clear, and the button brings colors of its own."""
        assert main.subpicture.is_blank
        assert main.drawable
        assert any(colour[3] == 255 for colour in main.colours(lit=True))

    def test_only_the_buttons_of_the_wide_picture_are_there(self, main) -> None:
        tops = [button.y_start for button in main.navigator.highlight.buttons]
        assert tops == [100, 160, 220, 280, 340]
        assert main.subpicture.area.y_end == 100 + 4 * 60 + pages.HEIGHT - 1
        assert main.widescreen

    def test_the_disc_has_said_which_subtitles_it_wants(self, main) -> None:
        assert main.navigator.registers.system[vm.SPRM_SUBTITLE_STREAM] == FIRST_LANGUAGE

    def test_play_plays_the_film(self, main) -> None:
        done = press(main, 1)
        assert (done.action.kind, done.action.title) == (PLAY_TITLE, pages.FILM)

    def test_its_picture_stays(self, main) -> None:
        assert main.page.stays


class TestOtherPages:
    def test_chapters_is_a_page_with_its_own_buttons(self, main) -> None:
        chapters = press(main, 2)
        assert chain(chapters) == pages.CHAPTERS
        assert chapters.navigator.selected == 1
        assert len(chapters.navigator.highlight.buttons) == 4
        done = press(chapters, 2)
        assert (done.action.kind, done.action.title, done.action.chapter) == (
            PLAY_CHAPTER, pages.FILM, 2,
        )

    def test_back_lights_the_button_that_led_there(self, main) -> None:
        back = press(press(main, 2), 4)
        assert chain(back) == pages.ROOT
        assert back.navigator.selected == 2

    def test_a_page_that_only_decides_is_never_shown(self, main) -> None:
        """The subtitles are on, so "Subtitles" is the page that says so."""
        found = press(main, 3)
        assert chain(found) == pages.ON
        assert found.navigator.selected == 2

    def test_a_choice_is_remembered(self, main) -> None:
        off = press(press(main, 3), 1)
        assert chain(off) == pages.OFF
        assert off.navigator.registers.system[vm.SPRM_SUBTITLE_STREAM] == 0
        # And after going back and in again it is that page at once.
        back = press(off, 3)
        assert chain(back) == pages.ROOT and back.navigator.selected == 3
        assert chain(press(back, 3)) == pages.OFF

    def test_each_page_has_its_own_part_of_the_file(self, main) -> None:
        seen = [main.page.sectors, press(main, 2).page.sectors, press(main, 3).page.sectors]
        assert len(set(seen)) == 3
        assert seen[0][0][1] < seen[1][0][0]

    def test_reading_a_page_twice_reads_the_disc_once(self, main, monkeypatch) -> None:
        chapters = press(main, 2)
        monkeypatch.setattr(menu, "_read_off", lambda *_: pytest.fail("read again"))
        assert chain(press(press(chapters, 4), 2)) == pages.CHAPTERS


class TestAScratch:
    def test_on_a_pages_buttons_is_said_and_not_kept(self, main, monkeypatch) -> None:
        real = dvd_nav._nav_packs

        def scratched(*_a, **_k):
            raise OSError(5, "Input/output error")
            yield

        monkeypatch.setattr(dvd_nav, "_nav_packs", scratched)
        found = press(main, 2)
        assert isinstance(found, Detour)
        assert found.action.kind == UNSUPPORTED
        # The disc has been wiped.
        monkeypatch.setattr(dvd_nav, "_nav_packs", real)
        assert press(main, 2).navigator.active


class TestAPressOnPlay:
    def test_does_not_read_the_disc(self, main, monkeypatch) -> None:
        """It runs in the window, and a disc in a drive can take its time."""
        chapters = press(main, 2)
        monkeypatch.setattr(ifo, "read", lambda _root: pytest.fail("the disc was read"))
        assert press(main, 1).action.kind == PLAY_TITLE
        assert press(chapters, 2).action.kind == PLAY_CHAPTER


class TestTheLanguageOfTheSound:
    def test_a_disc_that_asks_for_it_gets_the_same_answer_each_time(self) -> None:
        memory = vm.Registers.of_a_player()
        memory.system[vm.SPRM_PARENTAL_LEVEL] = 3
        memory.general[7] = 9
        assert memory.copy() == memory
        assert memory.copy().system[vm.SPRM_AUDIO_LANGUAGE] == int.from_bytes(b"en", "big")
        assert memory.copy().system is not memory.system


class TestAnOpeningScene:
    def test_there_are_no_buttons_until_it_is_over(self, main) -> None:
        scene = press(main, 5)
        assert chain(scene) == pages.CLIPS
        assert not scene.navigator.active
        clips = menu.carry_on(scene, scene.navigator.registers.copy())
        assert clips.page.first == 2
        assert len(clips.navigator.highlight.buttons) == 3
        assert clips.navigator.selected == 1

    def test_and_what_goes_round_goes_round_without_it(self, main) -> None:
        scene = press(main, 5)
        clips = menu.carry_on(scene, scene.navigator.registers.copy())
        again = menu.carry_on(clips, clips.navigator.registers.copy())
        assert again.page.key == clips.page.key


def next_title(found) -> int:
    assert found.action.kind == PLAY_TITLE
    return found.action.title


class TestAfterATitle:
    def after(self, disc, title: int, registers=None):
        return menu.after_title(disc, title_set=1, title=title, registers=registers)

    def test_the_menu_comes_with_play_lit(self, disc, main) -> None:
        memory = main.navigator.registers.copy()
        memory.system[vm.SPRM_HIGHLIGHTED_BUTTON] = 3 * vm.SPRM_BUTTON_SCALE
        found = self.after(disc, pages.FILM, memory)
        assert chain(found) == pages.ROOT
        assert found.navigator.selected == 1

    def test_play_all_goes_on_to_the_next_one(self, disc, main) -> None:
        first = press(main, 4)
        assert (first.action.kind, first.action.title) == (PLAY_TITLE, pages.FIRST_CLIP)
        second = self.after(disc, pages.FIRST_CLIP, first.registers)
        assert (second.action.kind, second.action.title) == (PLAY_TITLE, pages.SECOND_CLIP)
        last = self.after(disc, pages.SECOND_CLIP, second.registers)
        assert chain(last) == pages.ROOT
        assert last.navigator.selected == 4

    def test_one_clip_by_itself_comes_back_to_the_menu(self, disc, main) -> None:
        found = self.after(disc, pages.FIRST_CLIP, main.navigator.registers.copy())
        assert chain(found) == pages.ROOT
        assert found.navigator.selected == 5

    def test_a_film_that_was_started_without_the_menu(self, disc) -> None:
        assert self.after(disc, pages.FILM).navigator.selected == 1

    def test_a_film_that_goes_on_in_another_by_its_chain(self, tmp_path) -> None:
        root = pages.write_one_page(tmp_path / "disc")
        spec = videots.TitleSpec
        cell = (videots.CellSpec(1000, 0, 0),)
        vts = videots.build_vts([spec(cells=cell, after=(pages.link(2),)), spec(cells=cell)])
        (root / "VIDEO_TS" / "VTS_01_0.IFO").write_bytes(vts)
        vmg = videots.build_vmg([(1, 1, 1), (1, 2, 1)], title_set_count=1)
        (root / "VIDEO_TS" / "VIDEO_TS.IFO").write_bytes(vmg)
        found = menu.after_title(root, title_set=1, title=1)
        assert (found.action.kind, found.action.title) == (PLAY_TITLE, 2)

    def test_all_titles_can_end_in_the_same_commands(self, tmp_path) -> None:
        """Each leaves word of which one it is, and those say what comes next."""
        first, second = (film(before=(pages.put(3, n),), after=(pages.link(3),)) for n in (1, 2))
        ending = commands(pages.link(2, when=(3, 1)), pages.link(4))
        last = videots.TitleSpec(cells=(), chapter_cells=(), after=(pages.call_root(),))
        disc = disc_with(tmp_path / "disc", first, second, ending, last, named=2)
        assert next_title(self.after(disc, 1)) == 2
        assert chain(self.after(disc, 2)) == 1

    @pytest.mark.parametrize("register", [pages.TITLE, pages.SET_TITLE])
    @pytest.mark.parametrize("remembers", [False, True])
    def test_or_they_ask_the_player_which_one_it_was(self, tmp_path, register, remembers) -> None:
        ending = commands(
            pages.link(2, when=(register, 1)), pages.link(3, when=(register, 2)), pages.call_root()
        )
        one = film(after=(pages.link(4),))
        disc = disc_with(tmp_path / "disc", one, one, one, ending, named=3)

        def after(title: int):
            return self.after(disc, title, vm.Registers.of_a_player() if remembers else None)

        assert [next_title(after(1)), next_title(after(2))] == [2, 3]
        assert chain(after(3)) == 1

    def test_a_chain_after_a_title_can_be_the_way_out(self, tmp_path) -> None:
        disc = disc_with(
            tmp_path / "disc", film(neighbours=(3, 0, 0)), film(), commands(following=2), named=2
        )
        assert next_title(self.after(disc, 1)) == 2

    def test_commands_that_go_round_in_circles(self, tmp_path) -> None:
        for circle in (commands(pages.link(2)), commands(pages.play(2))):
            disc = disc_with(tmp_path / "disc", film(after=(pages.link(2),)), circle, named=2)
            assert self.after(disc, 1).action.kind == UNSUPPORTED

    @pytest.mark.parametrize(
        "ending",
        [{"after": (pages.link(2),)}, {"after": (pages.play(2),)}, {"neighbours": (2, 0, 0)}],
        ids=["link", "jump", "next"],
    )
    def test_a_title_with_only_commands_is_gone_through(self, tmp_path, ending) -> None:
        """It has no picture. As a film it would be all of its set, once more."""
        disc = disc_with(tmp_path / "disc", film(**ending), commands(pages.call_root()), named=2)
        assert chain(self.after(disc, 1)) == 1
        disc = disc_with(tmp_path / "disc", film(**ending), commands(pages.play(3)), film(), named=3)
        assert next_title(self.after(disc, 1)) == 3
        disc = disc_with(tmp_path / "disc", film(**ending), commands(), named=2)
        assert self.after(disc, 1).action.is_nothing

    def test_so_is_one_behind_a_button(self, tmp_path) -> None:
        """"Play all" is often a title that only writes that down."""
        play_all = commands(pages.put(5, 1), pages.play(2))
        disc = disc_with(
            tmp_path / "disc", play_all, film(after=(pages.link(3, when=(5, 1)),)), film(), named=3
        )
        shown = menu.read(disc)
        assert shown.navigator.activate().kind == FOLLOW
        started = press(shown, 1)
        assert next_title(started) == 2
        assert started.registers.general[5] == 1
        assert next_title(self.after(disc, 2, started.registers)) == 3

    @pytest.mark.parametrize(
        "play_all",
        [
            commands(pages.put(5, 1), pages.TO_THE_END, after=(pages.play(2),)),
            commands(pages.put(5, 1), pages.TO_THE_NEXT, following=2),
            commands(pages.put(5, 1), pages.TO_THE_END, following=2),
        ],
        ids=["end", "next", "end and next"],
    )
    def test_which_can_say_so_in_other_words(self, tmp_path, play_all) -> None:
        disc = disc_with(tmp_path / "disc", play_all, film(), named=2)
        started = press(menu.read(disc), 1)
        assert next_title(started) == 2
        assert started.registers.general[5] == 1

    def test_so_can_a_film(self, tmp_path) -> None:
        for more in ({"after": (pages.TO_THE_NEXT,)}, {"after": (), "before": (pages.TO_THE_END,)}):
            one = film(neighbours=(3, 0, 0), **more)
            disc = disc_with(tmp_path / "disc", one, film(), commands(pages.play(2)), named=2)
            assert next_title(self.after(disc, 1)) == 2

    @pytest.mark.parametrize(
        "first",
        [
            commands(pages.put(5, 1), following=3),
            commands(pages.link(3, when=(5, 1)), pages.link(3)),
            commands(following=0),
        ],
        ids=["the film follows", "one of two", "damaged"],
    )
    def test_one_whose_film_has_no_name_is_that_film(self, tmp_path, first) -> None:
        """Nobody can tell which sectors those are, so its files are played, as ever."""
        disc = disc_with(tmp_path / "disc", first, film(after=(pages.play(1),)), film(), named=2)
        titles = ifo.read(disc).titles
        assert not titles[0].only_commands
        assert not titles[0].sectors
        assert next_title(press(menu.read(disc), 1)) == 1
        # After another title that would be all of its set once more.
        assert self.after(disc, 2).action.is_nothing

    #: A title that finds the episode that is wanted, and may also end with a
    #: closing card, which is a film that no title starts with.
    EPISODES = (*(film(after=(pages.play(1),)) for _ in range(3)), film())

    def test_what_counts_is_where_the_commands_lead_now(self, tmp_path) -> None:
        find = commands(
            pages.link(5, when=(7, 1)), pages.link(2, when=(2, 1)),
            pages.link(3, when=(2, 2)), pages.link(4),
        )
        disc = disc_with(tmp_path / "disc", find, *self.EPISODES, named=4)
        for wanted, title in ((1, 2), (2, 3), (3, 4)):
            shown = menu.read(disc)
            shown.navigator.registers.general[2] = wanted
            assert next_title(press(shown, 1)) == title

    def test_they_can_ask_which_title_they_are(self, tmp_path) -> None:
        which = commands(pages.link(3, when=(pages.SET_TITLE, 2)), pages.link(1))
        disc = disc_with(
            tmp_path / "disc", film(), which, film(), named=3, buttons=(pages.play(2),)
        )
        assert next_title(press(menu.read(disc), 1)) == 3

    def test_one_in_another_title_set(self, tmp_path) -> None:
        disc = disc_with(tmp_path / "disc", film(), named=1)
        folder = disc / "VIDEO_TS"
        (folder / "VTS_02_0.IFO").write_bytes(
            videots.build_vts([commands(pages.link(3)), film(), film()], named=3)
        )
        vmg = videots.build_vmg([(1, 1, 1), (2, 1, 1), (2, 2, 1), (2, 3, 1)], title_set_count=2)
        (folder / "VIDEO_TS.IFO").write_bytes(vmg)
        to_the_second = vm.Instruction(op=vm.Op.JUMP_TITLE, target=2)
        found = walker.Walker(disc).follow(to_the_second, None)
        assert (found.kind, found.title) == (PLAY_TITLE, 4)

    def test_play_all_with_a_closing_card(self, tmp_path) -> None:
        play_all = commands(
            pages.add(2, 1), pages.link(2, when=(2, 1)), pages.link(3, when=(2, 2)),
            pages.link(4, when=(2, 3)), pages.link(5),
        )
        disc = disc_with(tmp_path / "disc", play_all, *self.EPISODES, named=4)
        found, played = press(menu.read(disc), 1), []
        while not found.action.is_nothing:
            played.append(next_title(found))
            found = self.after(disc, played[-1], found.registers)
        assert played == [2, 3, 4]

    def test_a_chapter_of_such_a_film(self, tmp_path) -> None:
        intro = commands(pages.put(5, 1), following=2)
        disc = disc_with(
            tmp_path / "disc", intro, film(), named=1, buttons=(pages.play_chapter(1, 3),)
        )
        assert menu.read(disc).navigator.activate() == Action(kind=PLAY_CHAPTER, title=1, chapter=3)

    def test_a_neighbour_that_is_not_there(self, tmp_path) -> None:
        """Its number is 0, and so is that of a title's chain that nobody could find."""
        disc = disc_with(tmp_path / "disc", film(after=(pages.TO_THE_NEXT,)), film(), named=1)
        vmg = videots.build_vmg([(1, 1, 1), (1, 9, 1)], title_set_count=1)
        (disc / "VIDEO_TS" / "VIDEO_TS.IFO").write_bytes(vmg)
        assert ifo.read(disc).titles[1].chain == 0
        assert self.after(disc, 1).action.is_nothing

    @pytest.mark.parametrize("second", [pages.play(1), pages.play(2)], ids=["commands", "film"])
    def test_a_page_that_waits_for_a_choice_does_not_press(self, tmp_path, second) -> None:
        way = commands(pages.play(2))
        disc = disc_with(
            tmp_path / "disc", way, film(), named=2, activated=2, buttons=(pages.LEAVE, second)
        )
        shown = menu.read(disc)
        assert shown.entry_action is None
        assert shown.navigator.selected == 1
        assert next_title(press(shown, 2)) == 2

    #: Commands, and then the film: no title starts with that chain, but the
    #: chapters of this title name it.
    AND_ITS_FILM = videots.TitleSpec(
        cells=(videots.CellSpec(60_000, 0, 9), videots.CellSpec(30_000, 10, 19)),
        chapter_cells=(1, 2),
    )

    @pytest.mark.parametrize("following", [0, 2])
    @pytest.mark.parametrize(
        ("way", "chapter"),
        [
            (pages.link_chapter(1), 1),
            (pages.link_chapter(2), 1),
            (pages.link_chapter(3), 2),
            (pages.play_chapter(1, 2), 1),
            (pages.play_chapter(1, 3), 2),
        ],
    )
    def test_its_own_chapters_can_name_its_film(self, tmp_path, following, way, chapter) -> None:
        first = commands(pages.put(5, 1), way, following=following)
        disc = disc_with(tmp_path / "disc", first, self.AND_ITS_FILM, film(), named=1)
        self.with_chapters(disc, [(1, 1), (2, 1), (2, 2)])
        found = ifo.read(disc)
        title = found.titles[0]
        assert found.main_feature is title
        assert (title.duration_ms, title.chapters_ms) == (90_000, (0, 60_000))
        assert title.sectors == (((0, 19),) if not following else ())
        started = press(menu.read(disc), 1)
        assert started.action == Action(kind=PLAY_CHAPTER, title=1, chapter=chapter)
        assert started.registers.general[5] == 1

    def with_chapters(self, disc, *chapters: list[tuple[int, int]]) -> None:
        vts = disc / "VIDEO_TS" / "VTS_01_0.IFO"
        vts.write_bytes(videots.with_chapters(vts.read_bytes(), list(chapters)))

    def test_wherever_that_film_lies(self, tmp_path) -> None:
        disc = disc_with(
            tmp_path / "disc", self.AND_ITS_FILM, commands(pages.link_chapter(2)), named=1
        )
        self.with_chapters(disc, [(2, 1), (1, 1), (1, 2)])
        title = ifo.read(disc).titles[0]
        assert (title.start_ms, title.chapters_ms) == (0, (0, 60_000))

    def test_and_after_another_title(self, tmp_path) -> None:
        way = commands(pages.link_chapter(2))
        disc = disc_with(
            tmp_path / "disc", way, self.AND_ITS_FILM, film(after=(pages.play(1),)), named=2
        )
        self.with_chapters(disc, [(1, 1), (2, 1), (2, 2)], [(3, 1)])
        assert self.after(disc, 2).action == Action(kind=PLAY_CHAPTER, title=1, chapter=1)

    def test_chapters_that_are_other_titles(self, tmp_path) -> None:
        """"Play all" may list its episodes, and is no film for that."""
        way = commands(pages.play(2))
        disc = disc_with(tmp_path / "disc", way, film(), film(), named=3)
        self.with_chapters(disc, [(1, 1), (2, 1), (3, 1)], [(2, 1)], [(3, 1)])
        assert ifo.read(disc).titles[0].only_commands
        assert next_title(press(menu.read(disc), 1)) == 2

    def test_a_button_that_a_menu_presses_itself(self, tmp_path) -> None:
        way = commands(pages.put(5, 1), pages.play(2))
        shown = menu.read(disc_with(tmp_path / "disc", way, film(), named=2, activated=1))
        assert shown.entry_action == Action(kind=PLAY_TITLE, title=2)
        assert shown.navigator.registers.general[5] == 1
        # Round and round, or straight to the end. So the window declines.
        for leads in (pages.call_root(), pages.LEAVE):
            back = commands(pages.put(5, 1), leads)
            shown = menu.read(disc_with(tmp_path / "disc", back, film(), named=2, activated=1))
            assert shown.entry_action.kind == FOLLOW
            assert shown.navigator.registers.general[5] == 0

    def test_what_was_chosen_during_a_film_stays(self, tmp_path) -> None:
        """Its own commands came before that, though we run them after."""
        one = film(before=(pages.choose_subtitle(0), pages.put(6, 1)), after=(pages.play(2),))
        disc = disc_with(tmp_path / "disc", one, film(), named=2)
        memory = vm.Registers.of_a_player()
        vm.choose(memory.system, {vm.SPRM_SUBTITLE_STREAM: 1})
        found = self.after(disc, 1, memory)
        assert vm.chosen_subtitles(found.registers.system) == 1
        assert found.registers.general[6] == 1

    def test_a_disc_without_lengths_begins_with_a_film(self, tmp_path) -> None:
        nothing_said = videots.TitleSpec(cells=(videots.CellSpec(0, 0, 0),))
        disc = disc_with(tmp_path / "disc", commands(pages.play(2)), nothing_said, named=2)
        assert ifo.read(disc).main_feature.number == 2

    def test_what_was_seen_with_a_title_does_not_come_again(self, tmp_path) -> None:
        """Nobody can tell which sectors are a title's when it may go on in a film without a name.

        So all of the files were played, from there to their end.
        """
        def episode(n: int, following: int) -> videots.TitleSpec:
            return videots.TitleSpec(
                cells=(videots.CellSpec(60_000, n * 10, n * 10 + 9),),
                after=(pages.link(4, when=(5, 1)), pages.link(following)),
            )

        logo = videots.TitleSpec(cells=(videots.CellSpec(5000, 30, 39),))
        disc = disc_with(tmp_path / "disc", episode(0, 2), episode(1, 3), episode(2, 1), logo, named=3)
        assert not any(title.sectors for title in ifo.read(disc).titles)
        assert self.after(disc, 1).action.is_nothing
        assert self.after(disc, 2).action.is_nothing
        assert next_title(self.after(disc, 3)) == 1  # That one was before it.

    def test_a_menu_is_told_which_title_is_on(self, tmp_path) -> None:
        disc = disc_with(tmp_path / "disc", film(), film(), film(), named=3)
        shown = menu.read(disc, on=(1, 3))
        assert shown.navigator.registers.system[vm.SPRM_VTS_TITLE] == 3
        assert shown.navigator.registers.system[vm.SPRM_TITLE] == 3

    def test_a_title_the_disc_does_not_have(self, disc) -> None:
        found = self.after(disc, 9)
        assert found is None or found.action.is_nothing


class TestOddDiscs:
    @pytest.mark.parametrize(
        ("video", "wide", "lines"),
        [
            (videots.NTSC_WIDE, True, 480),
            (videots.NTSC_NARROW, False, 480),
            (videots.PAL_WIDE, True, 576),
            (videots.PAL_NARROW, False, 576),
        ],
    )
    def test_the_shape_of_the_picture(self, tmp_path, video, wide, lines) -> None:
        found = menu.read(pages.write_one_page(tmp_path / "one", commands=(pages.play(1),), menu_video=video))
        assert (found.widescreen, found.lines) == (wide, lines)

    def test_a_title_is_counted_in_the_set_whose_menu_names_it(self, tmp_path) -> None:
        """"jump title 1" in the second set's menu is the disc's third title here."""
        root = pages.write_one_page(tmp_path / "disc", commands=(pages.play(1),))
        folder = root / "VIDEO_TS"
        for name in ("0.IFO", "0.VOB", "1.VOB"):
            (folder / f"VTS_02_{name}").write_bytes((folder / f"VTS_01_{name}").read_bytes())
        vmg = videots.build_vmg([(1, 1, 1), (1, 2, 1), (2, 1, 1)], title_set_count=2)
        (folder / "VIDEO_TS.IFO").write_bytes(vmg)
        for title_set, number in ((1, 1), (2, 3)):
            found = press(menu.read(root, title_set=title_set), 1)
            assert (found.action.kind, found.action.title) == (PLAY_TITLE, number)

    def test_a_menu_that_goes_round_in_circles_is_let_go_of(self, tmp_path) -> None:
        circle = videots.TitleSpec(cells=(), chapter_cells=(), before=(pages.link(2),))
        shown = menu.read(pages.write_one_page(tmp_path / "one", commands=(pages.link(2),), chains=(("", circle),)))
        done = press(shown, 1)
        assert done.action.kind == UNSUPPORTED
        assert "circles" in done.action.reason

    def test_a_button_to_a_page_that_is_not_there(self, tmp_path) -> None:
        done = press(menu.read(pages.write_one_page(tmp_path / "one", commands=(pages.link(40),))), 1)
        assert done.action.kind == UNSUPPORTED

    def test_a_page_whose_video_is_missing(self, tmp_path) -> None:
        gone = videots.TitleSpec(cells=(videots.CellSpec(1000, 500, 600),))
        shown = menu.read(pages.write_one_page(tmp_path / "one", commands=(pages.link(2),), chains=(("", gone),)))
        done = press(shown, 1)
        assert done.action.kind == UNSUPPORTED

    def test_a_menu_that_is_only_a_way_to_the_film(self, tmp_path) -> None:
        found = menu.read(pages.write_one_page(tmp_path / "one", before=(pages.play(1),)))
        assert isinstance(found, Detour)
        assert (found.action.kind, found.action.title) == (PLAY_TITLE, 1)

    def test_a_picture_with_no_buttons_that_stays_is_no_menu(self, tmp_path) -> None:
        assert menu.read(pages.write_one_page(tmp_path / "one")) is None

    def test_nor_is_a_scene_that_leads_nowhere(self, tmp_path) -> None:
        assert menu.read(pages.write_one_page(tmp_path / "one", still=0)) is None

    def test_a_scene_that_leads_to_the_film_is(self, tmp_path) -> None:
        scene = menu.read(pages.write_one_page(tmp_path / "one", still=0, after=(pages.play(1),)))
        assert isinstance(scene, DiscMenu)
        done = menu.carry_on(scene, scene.navigator.registers.copy())
        assert (done.action.kind, done.action.title) == (PLAY_TITLE, 1)

    def test_the_button_a_disc_insists_on_is_the_lit_one(self, tmp_path) -> None:
        """The number in the video comes before what the disc remembers."""
        root = pages.write_one_page(
            tmp_path / "one", before=(pages.light(1024),), commands=(pages.play(1),) * 3, selected=3
        )
        assert menu.read(root).navigator.selected == 3

    def test_a_button_that_is_not_there_is_not_lit(self, tmp_path) -> None:
        root = pages.write_one_page(tmp_path / "one", before=(pages.light(9 * 1024),), commands=(pages.play(1),) * 2)
        assert menu.read(root).navigator.selected == 1

    def test_tables_that_are_cut_short(self, tmp_path) -> None:
        """Wherever the file ends: a menu, or none, and never an exception."""
        root = pages.write(tmp_path / "cut")
        table = root / "VIDEO_TS" / "VTS_01_0.IFO"
        whole = table.read_bytes()
        for length in range(0, len(whole), 257):
            table.write_bytes(whole[:length])
            menu.read(root)
            menu.after_title(root, title_set=1, title=1)

    def test_tables_that_are_nonsense_in_places(self, tmp_path) -> None:
        import random

        root = pages.write(tmp_path / "torn")
        table = root / "VIDEO_TS" / "VTS_01_0.IFO"
        whole, dice = table.read_bytes(), random.Random(1995)
        for _ in range(150):
            torn = bytearray(whole)
            for _ in range(12):
                torn[dice.randrange(0xC0, len(torn))] = dice.randrange(256)
            table.write_bytes(torn)
            found = menu.read(root)
            if isinstance(found, DiscMenu) and found.page is not None:
                for button in range(1, 6):
                    press(found, button)
                menu.carry_on(found, found.navigator.registers.copy())
            menu.after_title(root, title_set=1, title=1)


class TestTheColoursOfAButton:
    def highlight(self, colour_set: int, sets=((0x00F0_00F0, 0), (0x00E0_00F0, 0))):
        button = videots.ButtonSpec(80, 100, 240, 140, colour_set=colour_set)
        pack = videots.build_nav_pack(
            sector=0, start_pts=0, end_pts=1, vobu_sectors=1, buttons=(button,), colour_sets=sets
        )
        return dvd_nav.parse_nav_sector(pack).highlight

    @pytest.mark.parametrize(("number", "colour"), [(1, 15), (2, 14)])
    def test_a_disc_counts_its_sets_from_one(self, number, colour) -> None:
        found = self.highlight(number)
        assert found.colours_for(found.button(1)).selected_palette[1] == colour

    def test_none_is_a_button_that_does_not_change(self) -> None:
        found = self.highlight(0)
        assert found.colours_for(found.button(1)) is None

    def test_as_it_was(self, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        found = self.highlight(0)
        assert found.colours_for(found.button(1)).selected_palette[1] == 15


class TestTheTables:
    def test_the_menus_come_with_their_programs(self, disc) -> None:
        table = ifo.read_menu_table(disc, 1)
        (unit,) = table.units
        assert sorted(unit.chains) == [1, 2, 3, 4, 5, 6, 7]
        assert unit.chains[pages.CHAPTERS].before == pages.ARRIVAL
        assert unit.chains[pages.CLIPS].after == (pages.link_cell(2),)
        assert unit.chains[pages.ROOT].cells[0].still_seconds == walker.FOR_EVER

    def test_the_stream_for_a_wide_screen(self, disc) -> None:
        root = ifo.read_menu_table(disc, 1).units[0].chains[pages.ROOT]
        assert root.subpicture_stream(0, widescreen=True) == 0
        assert root.subpicture_stream(1, widescreen=True) is None

    def test_what_the_disc_starts_with(self, disc) -> None:
        assert ifo.read_first_play(disc).before == (pages.put(4, 0), pages.jump_root())


def test_with_the_repairs_off_it_is_the_menu_of_1_0_3(disc, monkeypatch) -> None:
    monkeypatch.setattr(repairs, "ON", False)
    found = menu.read(disc)
    assert found.page is None and found.walker is None
