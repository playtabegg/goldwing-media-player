"""A DVD whose menu has pages, written the way dvdauthor writes one.

Everything in it is what a finished disc of ours has and the first sample menu
had not: a wide picture with its buttons kept twice, a picture for the buttons
that is clear until one is lit, pages without a name, small programs before a
page and after a film, and a page that opens with a scene.

    root       PLAY, CHAPTERS, SUBTITLES, PLAY ALL, CLIPS
    chapters   three chapters, and back
    subtitles  a page for "off" and one for "on", behind a chain that only
               decides between them
    clips      an opening scene, then buttons over a picture that goes round

Every program in it is byte for byte what dvdauthor 0.7.2 makes of the lines
that are quoted beside the commands.
"""

from __future__ import annotations

from pathlib import Path

from . import spu, videots
from .videots import ButtonSpec, CellSpec, TitleSpec

# The chains of the menu, by the numbers the commands use.
ROOT, CHAPTERS, SUBTITLES, OFF, ON, CLIPS = range(1, 7)
#: The chain behind "Play all": no picture, only the way to the first clip.
PLAY_ALL = 7
#: The titles: the film, and two clips that "play all" plays in a row.
FILM, FIRST_CLIP, SECOND_CLIP = 1, 2, 3

BUTTON = 1024
SPRM = 0x80
SUBTITLE, LIT = SPRM | 2, SPRM | 8
#: Which title is on: by its number on the disc, and in its set.
TITLE, SET_TITLE = SPRM | 4, SPRM | 5


# -- the commands ----------------------------------------------------------


def _command(*parts: int) -> bytes:
    return bytes(parts).ljust(8, b"\x00")


#: Does nothing. dvdauthor puts one where a ``goto`` leads past the last line.
NOTHING = _command()


def _two(number: int) -> tuple[int, int]:
    return number >> 8, number & 0xFF


def put(register: int, number: int) -> bytes:
    """``g1 = 1024;``"""
    return _command(0x71, 0, 0, register, *_two(number))


def put_and_link(register: int, number: int, chain: int) -> bytes:
    """``g1 = 1024; jump menu 2;``"""
    return _command(0x71, 0x04, 0, register, *_two(number), *_two(chain))


def copy(register: int, other: int) -> bytes:
    """``g3 = subtitle;``"""
    return _command(0x61, 0, 0, register, 0, other)


def add(register: int, number: int) -> bytes:
    """``g1 += 1;``"""
    return _command(0x73, 0, 0, register, *_two(number))


def light(number: int) -> bytes:
    """``button = 1024;``"""
    return _command(0x56, 0, 0, 0, *_two(number))


def light_from(register: int) -> bytes:
    """``button = g1;``"""
    return _command(0x46, 0, 0, 0, 0, register)


def choose_subtitle(number: int) -> bytes:
    """``subtitle = 64;``"""
    return _command(0x51, 0, 0, 0, 0x80 | number)


#: The comparisons, by the numbers a command has for them.
EQUAL, NOT_EQUAL, AT_MOST = 2, 3, 6


def go_to(line: int, *, when: tuple[int, int, int] | None = None) -> bytes:
    """``goto l4;``, or ``if (g4 != 0) goto l4;`` for ``(4, NOT_EQUAL, 0)``."""
    if when is None:
        return _command(0, 0x01, 0, 0, 0, 0, 0, line)
    register, comparison, number = when
    return _command(0, 0x81 | comparison << 4, 0, register, *_two(number), 0, line)


def link(chain: int, *, when: tuple[int, int] | None = None) -> bytes:
    """``jump menu 2;``, or ``if (g3 == 64) jump menu 5;`` for ``(3, 64)``."""
    if when is None:
        return _command(0x20, 0x04, 0, 0, 0, 0, *_two(chain))
    register, number = when
    return _command(0x20, 0xA4, 0, register, *_two(number), *_two(chain))


#: "Go on with the commands after this chain", and "with the chain that follows".
TO_THE_END, TO_THE_NEXT = _command(0x20, 0x01, 0, 0, 0, 0, 0, 13), _command(0x20, 0x01, 0, 0, 0, 0, 0, 10)


def link_chapter(chapter: int) -> bytes:
    """``jump chapter 2;``, of the same title."""
    return _command(0x20, 0x05, 0, 0, 0, 0, *_two(chapter))


def link_cell(cell: int) -> bytes:
    """``jump cell 2;``"""
    return _command(0x20, 0x07, 0, 0, 0, 0, 0, cell)


def play(title: int, *, when: tuple[int, int] | None = None) -> bytes:
    """``jump title 1;`` inside a title set. With ``when``, if two registers are the same."""
    if when is None:
        return _command(0x30, 0x03, 0, 0, 0, title)
    return _command(0x30, 0x23, 0, 0, 0, title, *when)


def play_chapter(title: int, chapter: int) -> bytes:
    """``jump title 1 chapter 2;``"""
    return _command(0x30, 0x05, *_two(chapter), 0, title)


def call_root() -> bytes:
    """``call menu entry root;``, from a title."""
    return _command(0x30, 0x08, 0, 0, 1, 0x83)


def jump_root(title_set: int = 1) -> bytes:
    """``jump titleset 1 menu entry root;``"""
    return _command(0x30, 0x06, 0, 1, title_set, 0x83)


LEAVE = _command(0x30, 0x01)

#: Before a page: light the button that g1 names, once.
ARRIVAL = (go_to(4, when=(1, AT_MOST, 0)), light_from(1), put(1, 0), NOTHING)


# -- the pages -------------------------------------------------------------

#: Subpicture 0 is there: in stream 0 for a wide screen, in 1 between two bars.
WIDE_AND_LETTERBOX = 0x8000_0100
#: Two groups of buttons: the wide ones, and then the ones between the bars.
TWO_GROUPS = 0x2120
#: The last color of the palette, and solid only where the picture has its
#: lines: the first of the three sets. dvdauthor leaves the other two empty.
LIT_COLOURS = ((0x00F0_00F0, 0x00E0_00F0),)

WIDTH, HEIGHT = 160, 40


def _buttons(commands: list[bytes], *, squeezed: bool = False) -> tuple[ButtonSpec, ...]:
    """A column of buttons. ``squeezed`` is where they are between two bars."""
    made = []
    for index, command in enumerate(commands):
        top = 100 + index * 60
        if squeezed:
            top = 60 + top * 3 // 4
        made.append(
            ButtonSpec(
                x_start=80, y_start=top, x_end=80 + WIDTH, y_end=top + HEIGHT,
                command=command, up=index, down=(index + 2) % (len(commands) + 1),
                colour_set=1,
            )
        )
    return tuple(made)


def _picture(count: int, stream: int, *, squeezed: bool) -> bytes:
    """A line under each button, clear in every color until it is lit."""
    rows: list[list[int]] = []
    for button in _buttons([b""] * count, squeezed=squeezed):
        rows += [[0] * WIDTH for _ in range(button.y_start - 100 - len(rows))]
        rows += [[0] * WIDTH for _ in range(HEIGHT - 6)]
        rows += [[1] * WIDTH for _ in range(6)]
    unit = spu.build_subpicture(
        spu.SpuSpec(x_start=80, y_start=100, rows=rows, alpha=(0, 0, 0, 0))
    )
    return spu.sector_with(spu.spu_pes_packets(unit, stream=stream))


def cell(commands: list[bytes], video: bytes, *, seconds: float = 1.0) -> bytes:
    """The sectors of one cell: its buttons, its pictures, and then its video."""
    pictures = b""
    if commands:
        # The one between the bars comes first, as it does on a disc of ours.
        pictures = _picture(len(commands), 1, squeezed=True)
        pictures += _picture(len(commands), 0, squeezed=False)
    squeezed = _buttons(commands, squeezed=True)
    nav = videots.build_nav_pack(
        sector=0,
        start_pts=0,
        end_pts=int(seconds * 90_000),
        vobu_sectors=1 + (len(pictures) + len(video)) // videots.SECTOR,
        buttons=_buttons(commands),
        selected=0,
        colour_sets=LIT_COLOURS,
        groups=TWO_GROUPS,
        other_buttons={18 + index: button for index, button in enumerate(squeezed)},
    )
    return nav + pictures + video


#: What the buttons of each page do.
BUTTONS: dict[int, list[bytes]] = {
    ROOT: [
        play(FILM),
        put_and_link(1, BUTTON, CHAPTERS),
        link(SUBTITLES),
        # It leaves a word for the end of the first clip.
        put_and_link(2, 1, PLAY_ALL),
        put_and_link(2, 0, CLIPS),
    ],
    CHAPTERS: [
        play_chapter(FILM, 1),
        play_chapter(FILM, 2),
        play_chapter(FILM, 3),
        put_and_link(1, 2 * BUTTON, ROOT),
    ],
    OFF: [link(OFF), link(ON), put_and_link(1, 3 * BUTTON, ROOT)],
    ON: [link(OFF), link(ON), put_and_link(1, 3 * BUTTON, ROOT)],
    CLIPS: [play(FIRST_CLIP), play(SECOND_CLIP), put_and_link(1, 5 * BUTTON, ROOT)],
}

def _menus(
    places: dict[str, tuple[int, int]], seconds: dict[str, float]
) -> list[tuple[str, TitleSpec]]:
    def length(name: str) -> int:
        return int(seconds.get(name, 1.0) * 1000)

    def page(name: str, before: tuple[bytes, ...], still: int = 255) -> TitleSpec:
        return TitleSpec(
            cells=(CellSpec(length(name), *places[name], still_seconds=still),),
            before=before,
            after=(LEAVE,),
            subpictures=(WIDE_AND_LETTERBOX,),
        )

    return [
        (
            "root",
            page(
                "root",
                (
                    # The first time: the subtitles its maker wants are on.
                    go_to(4, when=(4, NOT_EQUAL, 0)),
                    put(4, 1),
                    choose_subtitle(64),
                    go_to(8, when=(1, AT_MOST, 0)),
                    light_from(1),
                    put(1, 0),
                    go_to(10),
                    # The button that was lit on another page may not be one here.
                    go_to(10, when=(LIT, AT_MOST, 5 * BUTTON)),
                    light(BUTTON),
                    NOTHING,
                ),
            ),
        ),
        ("chapter", page("chapters", ARRIVAL)),
        (
            "subtitle",
            TitleSpec(
                cells=(),
                chapter_cells=(),
                before=(copy(3, SUBTITLE), link(ON, when=(3, 64)), link(OFF)),
                after=(LEAVE,),
            ),
        ),
        ("", page("off", (choose_subtitle(0), light(BUTTON)))),
        ("", page("on", (choose_subtitle(64), light(2 * BUTTON)))),
        (
            "",
            TitleSpec(
                cells=(
                    CellSpec(length("scene"), *places["scene"]),
                    CellSpec(length("clips"), *places["clips"]),
                ),
                chapter_cells=(1, 2),
                before=ARRIVAL,
                after=(link_cell(2),),
                subpictures=(WIDE_AND_LETTERBOX,),
            ),
        ),
        ("", TitleSpec(cells=(), chapter_cells=(), before=(play(FIRST_CLIP),))),
    ]


def write(
    root: Path,
    *,
    videos: dict[str, bytes] | None = None,
    films: tuple[bytes, bytes, bytes] | None = None,
    seconds: dict[str, float] | None = None,
    menu_video: int = videots.NTSC_WIDE,
) -> Path:
    """The whole disc. Without ``videos`` there is nothing to see on it, only to read.

    ``videos`` is what is shown behind each page: root, chapters, off, on,
    scene and clips. ``films`` is the film and the two clips. ``seconds`` says
    how long each of them is, by those names, where that is not one second.
    """
    videos, seconds = videos or {}, seconds or {}
    contents = {
        "root": BUTTONS[ROOT],
        "chapters": BUTTONS[CHAPTERS],
        "off": BUTTONS[OFF],
        "on": BUTTONS[ON],
        "scene": [],
        "clips": BUTTONS[CLIPS],
    }
    vob, places = b"", {}
    for name, commands in contents.items():
        made = cell(commands, videos.get(name, b""), seconds=seconds.get(name, 1.0))
        first = len(vob) // videots.SECTOR
        vob += made
        places[name] = (first, len(vob) // videots.SECTOR - 1)

    empty = cell([], b"")
    film, *clips = films or (empty * 3, empty, empty)
    stream, titles = film, []
    thirds = len(film) // videots.SECTOR // 3
    ends = [thirds - 1, 2 * thirds - 1, len(film) // videots.SECTOR - 1]
    titles.append(
        TitleSpec(
            cells=tuple(
                CellSpec(int(seconds.get("film", 3.0) * 1000) // 3, first, last)
                for first, last in zip([0, *(end + 1 for end in ends)], ends, strict=False)
            ),
            chapter_cells=(1, 2, 3),
            # The film is over: its menu, with PLAY lit.
            after=(put(1, BUTTON), call_root()),
            subpictures=(0x8000_0100, 0x8002_0300),
        )
    )
    onward = {
        # After the first clip: the second one, when all are to be played.
        0: (put(3, 1), play(SECOND_CLIP, when=(2, 3)), put(1, 5 * BUTTON), call_root()),
        1: (put(2, 0), put(1, 4 * BUTTON), call_root()),
    }
    for index, (name, clip) in enumerate(zip(("first clip", "second clip"), clips, strict=True)):
        first = len(stream) // videots.SECTOR
        stream += clip
        titles.append(
            TitleSpec(
                cells=(
                    CellSpec(
                        int(seconds.get(name, 1.0) * 1000), first, len(stream) // videots.SECTOR - 1
                    ),
                ),
                after=onward[index],
            )
        )

    folder = root / "VIDEO_TS"
    folder.mkdir(parents=True, exist_ok=True)
    vmg = videots.build_vmg(
        [(1, number, len(title.chapter_cells)) for number, title in enumerate(titles, 1)],
        title_set_count=1,
        first_play=TitleSpec(cells=(), chapter_cells=(), before=(put(4, 0), jump_root())),
        menus=[("title", TitleSpec(cells=(), chapter_cells=(), before=(jump_root(),)))],
    )
    vts = videots.build_vts(
        titles,
        subtitle_languages=("en", "ja"),
        menus=_menus(places, seconds),
        menu_video=menu_video,
    )
    for ending in ("IFO", "BUP"):
        (folder / f"VIDEO_TS.{ending}").write_bytes(vmg)
        (folder / f"VTS_01_0.{ending}").write_bytes(vts)
    (folder / "VTS_01_0.VOB").write_bytes(vob)
    (folder / "VTS_01_1.VOB").write_bytes(stream)
    return root


def write_one_page(
    root: Path,
    *,
    before: tuple[bytes, ...] = (),
    after: tuple[bytes, ...] = (),
    commands: tuple[bytes, ...] = (),
    still: int = 255,
    menu_video: int = videots.NTSC_WIDE,
    chains: tuple[tuple[str, TitleSpec], ...] = (),
    selected: int = 0,
    activated: int = 0,
) -> Path:
    """A disc with one page in its menu, and whatever other chains a test wants."""
    write(root, menu_video=menu_video)
    buttons = tuple(
        ButtonSpec(80, 100 + at * 60, 240, 140 + at * 60, command=command)
        for at, command in enumerate(commands)
    )
    vob = videots.build_nav_pack(
        sector=0, start_pts=0, end_pts=90_000, vobu_sectors=1, buttons=buttons,
        selected=selected, activated=activated, colour_sets=LIT_COLOURS,
    )
    (root / "VIDEO_TS" / "VTS_01_0.VOB").write_bytes(vob)
    page = TitleSpec(
        cells=(CellSpec(1000, 0, 0, still_seconds=still),), before=before, after=after
    )
    vts = videots.build_vts(
        [TitleSpec(cells=(CellSpec(1000, 0, 0),))],
        menus=[("root", page), *chains],
        menu_video=menu_video,
    )
    (root / "VIDEO_TS" / "VTS_01_0.IFO").write_bytes(vts)
    return root


def film(**more) -> TitleSpec:
    return TitleSpec(cells=(CellSpec(1000, 0, 0),), **more)


def commands(*before: bytes, following: int = 0, after: tuple[bytes, ...] = ()) -> TitleSpec:
    """A chain that has no picture."""
    return TitleSpec(cells=(), before=before, after=after, neighbours=(following, 0, 0))


def disc_with(
    root: Path,
    *chains: TitleSpec,
    named: int,
    activated: int = 0,
    buttons: tuple[bytes, ...] = (play(1),),
) -> Path:
    """A disc with a page, by default with "jump title 1", and these chains, of which so many are titles."""
    write_one_page(root, commands=buttons, activated=activated)
    folder = root / "VIDEO_TS"
    page = TitleSpec(cells=(CellSpec(1000, 0, 0, still_seconds=255),))
    vts = videots.build_vts(list(chains), menus=[("root", page)], named=named)
    (folder / "VTS_01_0.IFO").write_bytes(vts)
    vmg = videots.build_vmg([(1, n, 1) for n in range(1, named + 1)], title_set_count=1)
    (folder / "VIDEO_TS.IFO").write_bytes(vmg)
    return root
