"""From page to page through a DVD's menus.

A menu is not one picture. "Chapters" is a page of its own, and so is every
"next" behind it. Each page is a program chain: some commands that run before
it is shown, the video, and some more for when the video is over. A button
says which chain to go to, and the commands there may send the viewer straight
on to another one.

This follows them. It starts from a menu, a button or the end of a film, and
goes on until there is a page to show or something for the player to do. It
reads the disc's tables and nothing else: no video, no engine, no window.

A disc whose commands make no sense gets an honest "not supported" rather than
a guess, and one that goes round in circles is let go of.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..formats import dvd_run, ifo
from ..formats import dvd_vm as vm
from ..formats.dvd_vm import Instruction, Op
from . import navigator as nav
from .navigator import Action

#: How many times in a row a disc may send the viewer on without showing
#: anything. An honest one needs a handful.
MOST_TURNS = 500

#: A cell whose last picture stands until somebody presses something.
FOR_EVER = 255

#: The menus that stand in for a main menu on a disc without one, in order.
MAIN_MENUS = ("root", "title", "chapter")


@dataclass(frozen=True)
class Place:
    """A chain of the disc's menus."""

    #: Zero for the disc's own menus.
    title_set: int
    unit: ifo.MenuUnit
    number: int

    @property
    def chain(self) -> ifo.ProgramChain:
        return self.unit.chains[self.number]

    @property
    def kind(self) -> str:
        return self.unit.kinds.get(self.number, "")


@dataclass(frozen=True)
class Page:
    """Something to show: some cells of a chain, one after another."""

    place: Place
    #: Counted from 1, and the last one is part of it.
    first: int
    last: int

    @property
    def key(self) -> tuple[int, str, int, int]:
        """What tells this page from every other one on the disc."""
        return self.place.title_set, self.place.unit.language, self.place.number, self.first

    @property
    def cells(self) -> tuple[ifo.Cell, ...]:
        return self.place.chain.cells[self.first - 1 : self.last]

    @property
    def still_seconds(self) -> int:
        """How long the last picture stands before the page goes on."""
        return self.cells[-1].still_seconds

    @property
    def stays(self) -> bool:
        return self.still_seconds >= FOR_EVER

    @property
    def sectors(self) -> tuple[tuple[int, int], ...]:
        """The page's own part of the menus' file, as runs of sectors."""
        runs: list[tuple[int, int]] = []
        for cell in self.cells:
            if runs and runs[-1][1] + 1 == cell.first_sector:
                runs[-1] = (runs[-1][0], cell.last_sector)
            else:
                runs.append((cell.first_sector, cell.last_sector))
        return tuple(runs)

    def up_to(self, last: int) -> Page:
        return replace(self, last=last)


class _Lost(Exception):
    """The disc names a page that it does not have."""


class Walker:
    """One disc's menus, and what the disc remembers while they are used."""

    def __init__(
        self, root: Path, registers: vm.Registers | None = None, *, title_set: int = 1
    ) -> None:
        self.root = root
        self.registers = registers if registers is not None else vm.Registers.of_a_player()
        #: The title set of the film, for a command that does not name one.
        self.title_set = title_set or 1
        self._tables: dict[int, ifo.MenuTable] = {}
        self._titles: tuple[ifo.Title, ...] | None = None
        #: A title set's chains, and the ones each of its titles is made of.
        self._films: dict[int, tuple[dict[int, ifo.ProgramChain], list[list[int]]]] = {}
        #: What was read of the pages shown so far. A page that goes round is
        #: asked for every few seconds.
        self.kept: dict[tuple[int, str, int, int], Any] = {}

    def with_memory(self, registers: vm.Registers) -> Walker:
        """The same disc, with its tables read already, and a memory of its own."""
        other = Walker(self.root, registers, title_set=self.title_set)
        other._tables, other._titles, other.kept = self._tables, self._titles, self.kept
        other._films = self._films
        return other

    # -- the disc's tables -------------------------------------------------

    def table(self, title_set: int) -> ifo.MenuTable:
        if title_set not in self._tables:
            self._tables[title_set] = ifo.read_menu_table(self.root, title_set)
        return self._tables[title_set]

    def titles(self) -> tuple[ifo.Title, ...]:
        """The disc's titles. Read once, and on the way to a page rather than at a press."""
        if self._titles is None:
            try:
                self._titles = ifo.read(self.root).titles
            except (OSError, ValueError):
                self._titles = ()
        return self._titles

    def films(self, title_set: int) -> tuple[dict[int, ifo.ProgramChain], list[list[int]]]:
        if title_set not in self._films:
            self._films[title_set] = ifo.read_chains(self.root, title_set)
        return self._films[title_set]

    def title_number(self, title_set: int, title: int) -> int:
        """The disc's number for a title that is known by its number in a set."""
        return next(
            (
                one.number
                for one in self.titles()
                if (one.title_set, one.title_set_title) == (title_set, title)
            ),
            0,
        )

    def _title_of_chain(self, title_set: int, chain: int) -> int:
        """The disc's number for the title that starts with this chain of a set."""
        return next(
            (
                one.number
                for one in self.titles()
                if (one.title_set, one.chain) == (title_set, chain)
            ),
            0,
        )

    # -- setting out -------------------------------------------------------

    def put_in(self) -> None:
        """Run what the disc runs when it is put in, for what it remembers of it.

        Goldwing starts the film itself. The menus still count on the disc
        having had its say: which page comes first, which subtitles are on.
        """
        first = ifo.read_first_play(self.root)
        link = dvd_run.run(first.before, self.registers) if first is not None else None
        if link is not None:
            films = self.title_set
            self.follow(link, None)
            self.title_set = films

    def menu(self, kind: str = "") -> Page | Action:
        """The menu of that kind; the main one, or the nearest to it, for none."""
        for wanted in (kind,) if kind else MAIN_MENUS:
            for title_set in (self.title_set, 0):
                found = self.table(title_set).of_kind(wanted)
                if found is not None:
                    return self._walk(Place(title_set, *found))
        return Action()

    def is_on(self, title_set: int, title: int) -> None:
        """This title plays, or has just played. The disc's commands may ask."""
        self.registers.system[vm.SPRM_VTS_TITLE] = title
        self.registers.system[vm.SPRM_TITLE] = self.title_number(title_set, title)

    def after_title(self, title_set: int, title: int) -> Page | Action:
        """What the disc wants once this title has played to its end."""
        chains, titles = self.films(title_set)
        if not 1 <= title <= len(titles) or not titles[title - 1]:
            return Action()
        self.title_set = title_set
        self.is_on(title_set, title)
        system = self.registers.system
        streams = slice(vm.SPRM_AUDIO_STREAM, vm.SPRM_ANGLE + 1)
        chosen = system[streams]
        for number in titles[title - 1]:
            # Goldwing started the film without them. They can leave word of
            # which one it was, for the commands at its end. It has been
            # shown, so where they lead themselves does not matter now.
            chain = chains[number]
            dvd_run.run(chain.before, self.registers)
        # What was chosen during the film came after those.
        system[streams] = chosen
        last = _command_of(chain, chain.cells[-1]) if chain.cells else ()
        link = self._out_of(chain, chains, dvd_run.run(last, self.registers))
        found = Action() if link is None else self.follow(link, None)
        if isinstance(found, Action) and self._is_no_news(title_set, title, found):
            return Action()
        return found

    def _is_no_news(self, title_set: int, title: int, after: Action) -> bool:
        """Was what comes next seen already, with the title that has just played?

        One whose own sectors nobody can tell is played as it lies in the
        files, and so is all that comes after it in its set. One without a
        picture of its own would even be all of its set, from the beginning.
        """
        if after.kind not in (nav.PLAY_TITLE, nav.PLAY_CHAPTER):
            return False
        by_number = {one.number: one for one in self.titles()}
        ended = by_number.get(self.title_number(title_set, title))
        later = by_number.get(after.title)
        if later is None:
            return False
        chain = self.films(later.title_set)[0].get(later.chain)
        if chain is not None and not chain.cells and not later.sectors:
            return True  # We went through it already, or it could not be read.
        return (
            ended is not None
            and not ended.sectors
            and later.title_set == ended.title_set
            and later.start_ms > ended.start_ms
        )

    def _out_of(
        self,
        chain: ifo.ProgramChain,
        chains: dict[int, ifo.ProgramChain],
        link: Instruction | None,
    ) -> Instruction | None:
        """Where a title set's chain leads when it is through, or when it says ``link``."""
        if link is None or link.op is Op.LINK_TAIL_PGC:
            link = dvd_run.run(chain.after, self.registers)
        following = chains.get(chain.next_chain)
        # Two films in a row are played as they lie in the files.
        if link is None and following is not None and not (chain.cells and following.cells):
            return Instruction(op=Op.LINK_PGCN, target=chain.next_chain)
        # The rest of the way does not know which chain it was.
        beside = {
            Op.LINK_TOP_PGC: chain.number,
            Op.LINK_NEXT_PGC: chain.next_chain,
            Op.LINK_PREV_PGC: chain.previous_chain,
            Op.LINK_GO_UP_PGC: chain.parent_chain,
        }
        if link is not None and link.op in beside:
            number = beside[link.op]
            return Instruction(op=Op.LINK_PGCN, target=number) if number else None
        return link

    def _title_meant(self, link: Instruction, here: int) -> ifo.Title | None:
        """The title that a jump in title set ``here`` names."""
        if link.op is Op.JUMP_TITLE:
            number = link.target
        elif link.op in (Op.JUMP_VTS_TITLE, Op.JUMP_VTS_PTT):
            number = self.title_number(here, link.target)
        else:
            return None
        return next((title for title in self.titles() if title.number == number), None)

    def _leading_on(self, link: Instruction, here: int) -> ifo.Title | None:
        """The title that this jumps to, if that one has to be gone through first.

        Many discs have a title for "Play all", or for all of their episodes,
        that only says which one it is now.
        """
        title = self._title_meant(link, here)
        if title is None or not title.starts_with_commands:
            return None
        if link.op is Op.JUMP_VTS_PTT and link.second > 1 and not title.only_commands:
            return None  # Straight to a chapter of its film.
        return title

    # -- on the way --------------------------------------------------------

    def follow(self, link: Instruction, page: Page | None) -> Page | Action:
        """Where a command leads: a button's on ``page``, or a title's for ``None``."""
        if page is None:
            return self._walk(None, 0, link=link)
        return self._walk(page.place, page.last, link=link)

    def over(self, page: Page) -> Page | Action:
        """The page has been shown to its end, and its last picture stood its time."""
        return self._walk(page.place, page.last, over=True)

    def as_action(self, link: Instruction, title_set: int | None = None) -> Action | None:
        """What a command means when it leads out of the menus. ``None`` when not.

        ``title_set`` is where the command was given.
        """
        here = title_set or self.title_set
        op = link.op
        if self._leading_on(link, here) is not None:
            return None
        if op is Op.JUMP_TITLE:
            return Action(kind=nav.PLAY_TITLE, title=link.target)
        if op in (Op.JUMP_VTS_TITLE, Op.JUMP_VTS_PTT):
            title = self._title_meant(link, here)
            if title is None:
                return _unsupported(link)
            if op is Op.JUMP_VTS_TITLE:
                return Action(kind=nav.PLAY_TITLE, title=title.number)
            return _from_a_chapter(title, link.second)
        if op is Op.LINK_RSM:
            return Action(kind=nav.RESUME)
        if op is Op.EXIT:
            return Action(kind=nav.STOP)
        if op is Op.LINK_NO_LINK:
            self._light(link)
            return Action()
        if op in (Op.UNKNOWN, Op.LINK_PTTN):
            return _unsupported(link)
        return None

    # -- the walk itself ---------------------------------------------------

    def _light(self, link: Instruction) -> None:
        """A link can say which button is lit where it leads."""
        if link.button:
            self.registers.system[vm.SPRM_HIGHLIGHTED_BUTTON] = (
                link.button * vm.SPRM_BUTTON_SCALE
            )

    def _walk(
        self,
        place: Place | None,
        cell: int = 0,
        *,
        over: bool = False,
        link: Instruction | None = None,
    ) -> Page | Action:
        """Go on until there is something to show, or something to do.

        From the start of ``place``, from one of its cells, or from the end of
        that cell when it is ``over``. Or first of all along a ``link``.
        """
        way: ifo.Title | None = None
        for _ in range(MOST_TURNS):
            if link is None:
                if place is None:
                    return Action()
                link, cell = self._until_a_link(place, cell, over)
                if link is None:
                    if cell:
                        return self._page(place, cell)
                    return Action()  # The end of the road, with nothing to show.
            try:
                link = self._past_first_play(link)
                here = place.title_set if place is not None else self.title_set
                chain = None
                if title := self._leading_on(link, here or self.title_set):
                    way, place = title, None
                    self.title_set = title.title_set
                    self.is_on(title.title_set, title.title_set_title)
                    chain = self.films(title.title_set)[0].get(title.chain)
                elif place is None and link.op is Op.LINK_PGCN:
                    chain = self.films(self.title_set)[0].get(link.target)
                    if chain is not None and chain.cells:
                        # A film of the set, named by the chain it starts with.
                        # One without a name is that of the title that led there.
                        number = self._title_of_chain(self.title_set, link.target)
                        if not number and way is not None and not way.only_commands:
                            number = way.number
                        if number:
                            return Action(kind=nav.PLAY_TITLE, title=number)
                        raise _Lost
                if chain is not None:
                    link = self._out_of(
                        chain,
                        self.films(self.title_set)[0],
                        dvd_run.run(chain.before, self.registers),
                    )
                    cell, over = 0, False
                    continue
                if link.op is Op.LINK_PTTN and place is None and way and not way.only_commands:
                    return _from_a_chapter(way, link.target)
                done = self.as_action(link, place.title_set if place is not None else None)
                if done is not None:
                    if done.is_nothing and place is not None and 0 < cell <= len(place.chain.cells):
                        return self._page(place, cell)
                    return done
                place, cell = self._step(link, place, cell)
            except _Lost:
                return _unsupported(link)
            link, over = None, False
        return Action(kind=nav.UNSUPPORTED, reason="This disc's menu goes round in circles.")

    def _until_a_link(
        self, place: Place, cell: int, over: bool
    ) -> tuple[Instruction | None, int]:
        """Run the chain's own commands. A link, or a cell to show, or neither."""
        chain, registers = place.chain, self.registers
        if over:
            if cell <= len(chain.cells):
                link = dvd_run.run(_command_of(chain, chain.cells[cell - 1]), registers)
                if link is not None:
                    return link, cell
            cell += 1
        elif not cell:
            link = dvd_run.run(chain.before, registers)
            cell = 1
            if link is not None:
                return link, cell
        if cell <= len(chain.cells):
            return None, cell
        link = dvd_run.run(chain.after, registers)
        if link is None and chain.next_chain in place.unit.chains:
            link = Instruction(op=Op.LINK_NEXT_PGC)
        return link, 0

    def _past_first_play(self, link: Instruction) -> Instruction:
        """The disc's first program has no picture: it is where that one leads."""
        for _ in range(2):
            if link.op not in (Op.JUMP_SS_FP, Op.CALL_SS_FP):
                return link
            first = ifo.read_first_play(self.root)
            onward = dvd_run.run(first.before, self.registers) if first is not None else None
            if onward is None:
                break
            link = onward
        raise _Lost

    def _step(self, link: Instruction, place: Place | None, cell: int) -> tuple[Place, int]:
        """Where one link leads: the chain, and a cell in it or none for its start."""
        op = link.op
        if op in (Op.JUMP_SS_VMGM_MENU, Op.CALL_SS_VMGM_MENU):
            return self._named(0, link.menu), 0
        if op in (Op.JUMP_SS_VTSM, Op.CALL_SS_VTSM):
            return self._set_menu(link, place)
        if op in (Op.JUMP_SS_VMGM_PGC, Op.CALL_SS_VMGM_PGC):
            units = self.table(0).units
            if not units:
                raise _Lost
            unit = place.unit if place is not None and place.title_set == 0 else units[0]
            return self._chain(Place(0, unit, link.target)), 0
        if place is None:
            raise _Lost  # A link inside a title. The menus have no such chain.

        self._light(link)
        chain = place.chain
        if op is Op.LINK_PGCN:
            return self._chain(replace(place, number=link.target)), 0
        if op is Op.LINK_TOP_PGC:
            return place, 0
        beside = {
            Op.LINK_NEXT_PGC: chain.next_chain,
            Op.LINK_PREV_PGC: chain.previous_chain,
            Op.LINK_GO_UP_PGC: chain.parent_chain,
        }
        if op in beside:
            return self._chain(replace(place, number=beside[op])), 0
        if op is Op.LINK_TAIL_PGC:
            return place, len(chain.cells) + 1

        programs = chain.program_cells
        program = max((n for n, first in enumerate(programs, 1) if first <= cell), default=1)
        to_program = {
            Op.LINK_PGN: link.target,
            Op.LINK_TOP_PROGRAM: program,
            Op.LINK_NEXT_PROGRAM: program + 1,
            Op.LINK_PREV_PROGRAM: max(1, program - 1),
        }
        if op in to_program:
            number = to_program[op]
            if number > len(programs):
                return place, len(chain.cells) + 1
            return place, max(1, programs[max(1, number) - 1])
        to_cell = {
            Op.LINK_CN: link.target,
            Op.LINK_TOP_CELL: cell,
            Op.LINK_NEXT_CELL: cell + 1,
            Op.LINK_PREV_CELL: cell - 1,
        }
        if op in to_cell:
            return place, max(1, to_cell[op])
        raise _Lost

    def _set_menu(self, link: Instruction, place: Place | None) -> tuple[Place, int]:
        here = place.title_set if place is not None else 0
        title_set = link.title_set or here or self.title_set
        if link.op is Op.JUMP_SS_VTSM and link.second:
            self.registers.system[vm.SPRM_VTS_TITLE] = link.second
        found = self._named(title_set, link.menu)
        self.title_set = title_set
        return found, 0

    def _named(self, title_set: int, kind: str) -> Place:
        found = self.table(title_set).of_kind(kind or "root")
        if found is None:
            raise _Lost
        return Place(title_set, *found)

    @staticmethod
    def _chain(place: Place) -> Place:
        if place.number not in place.unit.chains:
            raise _Lost
        return place

    @staticmethod
    def _page(place: Place, first: int) -> Page:
        """The cells from here on that play without the disc wanting a word."""
        cells = place.chain.cells
        last = first
        while last < len(cells) and not cells[last - 1].still_seconds and not cells[last - 1].command:
            last += 1
        return Page(place, first, last)


def _command_of(chain: ifo.ProgramChain, cell: ifo.Cell) -> tuple[bytes, ...]:
    """The command that runs after a cell, as a program of one line or none."""
    return chain.cell_commands[cell.command - 1 : cell.command] if cell.command else ()


def _from_a_chapter(title: ifo.Title, number: int) -> Action:
    return Action(kind=nav.PLAY_CHAPTER, title=title.number, chapter=title.chapter(number))


def _unsupported(link: Instruction) -> Action:
    return Action(
        kind=nav.UNSUPPORTED,
        reason=(
            "This disc's menu does something Goldwing does not follow yet"
            f" ({link.describe()})."
        ),
    )


__all__ = ["FOR_EVER", "Page", "Place", "Walker"]
