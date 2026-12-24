"""Everything a DVD menu needs, gathered in one place.

Six pieces were built separately, each complete and tested on its own:

    formats/ifo         which chains are menus, and the sixteen colours
                        each one is drawn in
    formats/dvd_nav     the NAV pack: where the buttons are, what they run,
                        and how they are coloured when lit
    formats/dvd_spu     the subpicture decoder: the words on the buttons
    formats/dvd_vm      what a button's eight bytes of command mean
    dvd/menu_stream     getting the subpicture out of the VOB
    dvd/navigator       which button is lit, and what pressing it means

This is the seventh: it reads a disc and hands back a menu ready to put on
screen. An eighth, dvd/walker, goes from one page of a menu to the next, by the
disc's own commands (formats/dvd_run). This is the only place that knows they
all exist, and it touches no engine and no widget. Give it a folder and it gives you a :class:`DiscMenu`,
which makes the navigation layer testable without a disc drive or a window.

Nothing here raises for a bad disc. A disc whose menu cannot be read still
plays its titles.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .. import repairs
from ..formats import dvd_nav, dvd_spu, ifo
from ..formats import dvd_vm as vm
from . import menu_stream
from .navigator import FOLLOW, PLAY_CHAPTER, PLAY_TITLE, UNSUPPORTED, Action, Navigator
from .walker import Page, Walker

#: A DVD's picture, and the coordinate space its buttons are in.
DVD_WIDTH = 720
DVD_HEIGHT = 480

#: What to fall back to when a disc's chain carries no palette. Sixteen
#: greys: a menu drawn in these is legible, which is the whole requirement.
#: Sixteen, counted rather than assumed. ``range(16, 256, 16)`` looks like
#: sixteen greys and is fifteen, and the entry it leaves out is index 15 —
#: which by convention is the white a menu's text is drawn in. A disc with no
#: palette of its own then got black text on a black ground: a menu nobody
#: can see, which is worse than a menu drawn in the wrong colours.
#:
#: 16 to 235 is the video-legal range for luma; outside it a television
#: clips.
_FALLBACK_PALETTE = tuple(
    (round(16 + step * (235 - 16) / 15) << 16) | (0x80 << 8) | 0x80
    for step in range(16)
)


#: What :func:`read` is told when nobody has chosen a sound or subtitles yet.
NOTHING_CHOSEN: Mapping[int, int | None] = {}

#: One page as it was read: the page, its buttons, and what they are drawn in.
_Kept = tuple[Page, dvd_nav.Highlight | None, dvd_spu.Subpicture | None]


@dataclass(frozen=True)
class DiscMenu:
    """One menu, read off a disc and ready to draw.

    ``navigator`` holds the selection and turns a press into an action.
    ``subpicture`` is the picture the buttons are drawn in. ``palette`` is
    the sixteen colours both of those index into.
    """

    navigator: Navigator
    subpicture: dvd_spu.Subpicture | None
    palette: tuple[int, ...]
    #: Which menu this is: root, title, chapter, audio…
    kind: str
    #: The VOB its video is in, for the engine to open.
    vob: Path
    #: Where the chain's first cell starts, in sectors.
    first_sector: int = 0
    #: What the menu's own entry forced (an activated button on arrival), if
    #: anything. Computed when the menu is read; the window carries it out
    #: once the menu is on screen. It used to be thrown away.
    entry_action: Action | None = None
    #: The page this is, and the one who knows the way from it. ``None`` for a
    #: menu that was read without its commands: its whole file is one page.
    page: Page | None = None
    walker: Walker | None = None
    #: How the picture is shown: 16 to 9 or 4 to 3, and in how many lines.
    widescreen: bool = False
    lines: int = DVD_HEIGHT

    @property
    def drawable(self) -> bool:
        """Is there anything to put on screen beyond the video?"""
        if self.subpicture is None:
            return False
        if repairs.ON and self.colours(lit=True) is not None:
            return True  # The picture may be clear until a button is lit.
        return not self.subpicture.is_blank

    @property
    def name(self) -> str:
        return {
            "root": "Main menu",
            "title": "Title menu",
            "chapter": "Chapter menu",
            "audio": "Audio menu",
            "subtitle": "Subtitle menu",
            "angle": "Angle menu",
        }.get(self.kind, self.kind.title() or "Menu page")

    def colours(self, *, lit: bool = False) -> tuple[tuple[int, int, int, int], ...] | None:
        """The four RGBA colours the subpicture is painted in.

        ``lit`` asks for the ones the selected button uses instead, which is
        how a DVD highlight works: the same pixels, four different palette
        entries.
        """
        highlight = self.navigator.highlight
        if highlight is None:
            return None
        if not lit:
            return None
        colours = highlight.colours_for(self.navigator.selected_button)
        if colours is None:
            return None
        return dvd_spu.resolve_palette(
            list(self.palette), colours.selected_palette, colours.selected_alpha
        )


@dataclass(frozen=True)
class Detour:
    """The disc's commands led to something else than a page of a menu."""

    action: Action
    #: What the disc remembers now.
    registers: vm.Registers


def read(
    root: Path | str,
    *,
    title_set: int = 1,
    kind: str = "",
    registers: vm.Registers | None = None,
    chosen: Mapping[int, int | None] = NOTHING_CHOSEN,
    on: tuple[int, int] | None = None,
) -> DiscMenu | Detour | None:
    """The menu a viewer means when they press the menu button.

    ``kind`` asks for a particular one — "root", "chapter", "audio". Left
    empty, the disc's root menu is used, falling back to the title menu and
    then the chapter menu, which is the order every player uses and the order
    a disc's own tables imply.

    Returns ``None`` when the disc has no menu, or has one we cannot read. A
    menu that sends the viewer straight to a film is a :class:`Detour`.

    ``registers`` is what the disc remembers. Left out, the disc has just been
    put in, and it is given the chance to say what it does then. What the viewer
    has ``chosen`` by then, by its register, goes over what the disc says. So
    does the title that is ``on``: its title set, and its number in there.
    """
    if repairs.ON:
        found = _or_nothing(
            lambda: _read_the_page(Path(root), title_set, kind, registers, chosen, on)
        )
        if found is not None:
            return found
    try:
        return _read(Path(root), title_set, kind)
    except (OSError, ValueError, IndexError):
        # A disc with a bad sector should degrade to "no menu", never to an
        # exception in front of somebody holding a remote.
        return None


def follow(menu: DiscMenu, link: vm.Instruction, registers: vm.Registers) -> DiscMenu | Detour:
    """Where a button of ``menu`` leads. ``registers`` is a copy, to be written in."""
    assert menu.walker is not None
    walker = menu.walker.with_memory(registers)
    return _or_nothing(lambda: _arrive(walker, walker.follow(link, menu.page))) or Detour(
        Action(kind=UNSUPPORTED, reason="That page of the menu could not be read."), registers
    )


def carry_on(menu: DiscMenu, registers: vm.Registers) -> DiscMenu | Detour | None:
    """What comes after ``menu`` has been shown to its end. Often the same again."""
    if menu.walker is None or menu.page is None:
        return None
    page, walker = menu.page, menu.walker.with_memory(registers)
    return _or_nothing(lambda: _arrive(walker, walker.over(page)))


def after_title(
    root: Path | str,
    *,
    title_set: int,
    title: int,
    registers: vm.Registers | None = None,
    chosen: Mapping[int, int | None] = NOTHING_CHOSEN,
) -> DiscMenu | Detour | None:
    """What the disc wants after a title: the next one, a page of its menu, or nothing.

    ``title`` is the title's number in its own set. ``chosen`` is as for :func:`read`.
    """

    def find() -> DiscMenu | Detour | None:
        walker = _set_out(Path(root), title_set, registers, chosen)
        return _arrive(walker, walker.after_title(title_set, title))

    return _or_nothing(find)


def _or_nothing(find: Callable[[], DiscMenu | Detour | None]) -> DiscMenu | Detour | None:
    try:
        return find()
    except (OSError, ValueError, IndexError):
        return None


def _set_out(
    root: Path,
    title_set: int,
    registers: vm.Registers | None,
    chosen: Mapping[int, int | None],
) -> Walker:
    walker = Walker(root, registers, title_set=title_set)
    if registers is None:
        walker.put_in()
        vm.choose(walker.registers.system, chosen)
    return walker


def _read_the_page(
    root: Path,
    title_set: int,
    kind: str,
    registers: vm.Registers | None,
    chosen: Mapping[int, int | None],
    on: tuple[int, int] | None,
) -> DiscMenu | Detour | None:
    walker = _set_out(root, title_set, registers, chosen)
    if on is not None:
        walker.is_on(*on)
    found = _arrive(walker, walker.menu(kind))
    if isinstance(found, Detour):
        return None if found.action.kind == UNSUPPORTED or found.action.is_nothing else found
    if found is None or found.navigator.active or _leads_on(found):
        return found
    return None  # A picture that nothing can be done with is no menu.


def _leads_on(scene: DiscMenu) -> bool:
    """Does a page without a button come to anything, once it has been shown?"""
    if scene.page is None or scene.page.stays:
        return False
    after = carry_on(scene, scene.navigator.registers.copy())
    if isinstance(after, Detour):
        return after.action.kind != UNSUPPORTED and not after.action.is_nothing
    return after is not None and after.page is not None and after.page.key != scene.page.key


def _arrive(walker: Walker, found: Page | Action) -> DiscMenu | Detour | None:
    """What the walk came to, read off the disc and ready to be shown."""
    if isinstance(found, Action):
        return Detour(found, walker.registers)
    place = found.place
    table = walker.table(place.title_set)
    if table.vob is None:
        return None
    if found.key not in walker.kept:
        walker.kept[found.key] = _read_off(found, table)
    kept: _Kept | None = walker.kept[found.key]
    if kept is None:
        return None
    page, highlight, subpicture = kept
    if highlight is not None:
        walker.titles()  # Now, on this thread: a press on Play asks for them.

    navigator = Navigator(
        registers=walker.registers,
        title_set=place.title_set or walker.title_set,
        guide=lambda link: walker.as_action(link, place.title_set),
    )
    forced = navigator.show(highlight, waits=found.stays)
    if forced.kind == FOLLOW and forced.link is not None:
        # Commands that lead on to a film are as good as that film. To a menu
        # would be round and round.
        onward = walker.with_memory(navigator.registers.copy())
        film = onward.follow(forced.link, found)
        if isinstance(film, Action) and film.kind in (PLAY_TITLE, PLAY_CHAPTER):
            forced = film
            walker.registers = navigator.registers = onward.registers
    return DiscMenu(
        navigator=navigator,
        subpicture=subpicture,
        palette=tuple(place.chain.palette or _FALLBACK_PALETTE),
        kind=place.kind,
        vob=table.vob,
        first_sector=page.sectors[0][0],
        entry_action=None if forced.is_nothing else forced,
        page=page,
        walker=walker,
        widescreen=table.widescreen,
        lines=table.lines,
    )


def _read_off(page: Page, table: ifo.MenuTable) -> _Kept | None:
    """The page's buttons and their picture. ``None`` when its video is not there.

    An opening scene that runs into the menu is a page of its own, up to the
    first cell with buttons: they are not to be seen, or pressed, before that.
    """
    assert table.vob is not None
    length = table.vob.stat().st_size // ifo.SECTOR
    if any(first > last or last >= length for first, last in page.sectors):
        return None
    highlight = None
    for number, cell in enumerate(page.cells, page.first):
        highlight = dvd_nav.menu_between(table.vob, cell.first_sector, cell.last_sector)
        if highlight is not None:
            if number > page.first:
                page, highlight = page.up_to(number - 1), None
            break
    if highlight is None:
        return page, None, None
    stream = page.place.chain.subpicture_stream(0, widescreen=table.widescreen)
    picture = menu_stream.read_page_picture(table.vob, page.sectors, stream)
    return page, highlight, picture.subpicture if picture is not None else None


def _read(root: Path, title_set: int, kind: str) -> DiscMenu | None:
    menus = ifo.read_menus(root, title_set)
    if not menus.has_menus or not menus.vob_files:
        return None

    chosen = menus.of_kind(kind) if kind else menus.root
    if chosen is None:
        return None

    palette = chosen.chain.palette or _FALLBACK_PALETTE

    # The menu's video is in the title set's own VOB, or the disc's. Both are
    # tried, in that order, because a disc can put its root menu in either.
    for vob in menus.vob_files:
        highlight = dvd_nav.first_menu(vob)
        if highlight is None or not highlight.has_buttons:
            continue
        picture = menu_stream.read_menu_picture(vob)
        navigator = Navigator(title_set=title_set)
        forced = navigator.show(highlight)
        return DiscMenu(
            navigator=navigator,
            subpicture=picture.subpicture if picture is not None else None,
            palette=tuple(palette),
            kind=chosen.kind,
            vob=vob,
            first_sector=chosen.chain.first_sector,
            entry_action=None if forced.is_nothing else forced,
        )
    return None


def describe(root: Path | str, *, title_set: int = 1) -> list[str]:
    """What this disc's menus look like from outside, for the inspector.

    Reads and says; changes nothing. Written for the moment somebody puts in
    a disc whose menu does not come up and wants to know which of the six
    pieces above found nothing.
    """
    root = Path(root)
    lines: list[str] = []
    try:
        menus = ifo.read_menus(root, title_set)
    except (OSError, ValueError):
        return ["The disc's menu tables could not be read."]

    if not menus.has_menus:
        lines.append("No menu tables on this disc.")
        return lines

    lines.append(f"{len(menus.menus)} menu chain(s):")
    for menu in menus.menus:
        palette = "with a palette" if menu.chain.palette else "NO PALETTE"
        lines.append(
            f"  {menu.name:<14} {menu.domain:<10} language {menu.language or '?':<3} {palette}"
        )

    if not menus.vob_files:
        lines.append("No menu VOB — the tables point at video that is not there.")
        return lines

    for vob in menus.vob_files:
        size = vob.stat().st_size if vob.is_file() else 0
        lines.append(f"  {vob.name} ({size / 1e6:,.1f} MB)")
        highlight = dvd_nav.first_menu(vob)
        if highlight is None:
            lines.append("    no NAV pack carrying a highlight")
            continue
        real = [button for button in highlight.buttons if button.is_real]
        lines.append(f"    {len(real)} button(s), {highlight.selected_button} selected first")
        picture = menu_stream.read_menu_picture(vob)
        if picture is None:
            lines.append("    NO SUBPICTURE — the buttons would be invisible")
        else:
            lines.append(
                f"    subpicture {picture.subpicture.width}x{picture.subpicture.height}"
                f" from stream {picture.stream - menu_stream.SPU_FIRST}"
            )
    return lines


__all__ = [
    "DVD_HEIGHT",
    "DVD_WIDTH",
    "Detour",
    "DiscMenu",
    "after_title",
    "carry_on",
    "describe",
    "follow",
    "read",
]
