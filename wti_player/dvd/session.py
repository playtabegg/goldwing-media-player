"""Showing a DVD menu: the engine, the surface and the navigator, joined.

:mod:`dvd.menu` reads a menu off a disc. This puts one on screen and takes
presses for it, and it is the only place in the Player where those three
things meet.

The shape of it, and why:

* **The menu's video goes through a buffer we own, not a window.** The
  subpicture and the highlight have to be composited over the picture, and
  nothing can be composited over video the graphics card is painting straight
  to a window. So a menu takes the slow path, deliberately, and a film does
  not — a film keeps its native window and its hardware decoding.
* **Nothing here touches the path films play on.** Starting a menu swaps
  which widget is on screen and which sink the engine is writing to; leaving
  one puts both back. If this whole path has a bad day, titles still play.
* **The engine is held at arm's length.** Everything it is asked for goes
  through :class:`MenuHost`, which is four methods a fake can implement — so
  the whole of this is testable with no libvlc, no disc and no window.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from .. import repairs
from ..engine.base import MediaTarget, NavAction
from ..formats import dvd_vm as vm
from . import menu as menu_reader
from .menu import DVD_HEIGHT, DVD_WIDTH, DiscMenu
from .navigator import Action
from .walker import Page

#: A menu's video that is over sooner than this is one picture, held.
A_STILL_SECONDS = 1.0


class MenuHost(Protocol):
    """What showing a menu needs from the engine.

    Four methods. ``VlcEngine`` has all of them already; a test double needs
    nothing else.
    """

    def open(self, target: MediaTarget) -> None: ...

    def play(self) -> None: ...

    def stop(self) -> None: ...

    def use_memory_output(
        self, width: int, height: int, on_frame: Callable[[], None]
    ) -> memoryview: ...


class _Frames:
    """Who is told when a picture lands. It outlives a page: the engine has it."""

    def __init__(self) -> None:
        self.tell: Callable[[], None] = _nobody

    def landed(self) -> None:
        self.tell()


def _nobody() -> None:
    pass


class MenuSession:
    """One menu, up on screen, taking presses.

    Create it, :meth:`start` it, feed it presses, and read the
    :class:`~wti_player.dvd.navigator.Action` each one produces. The window
    decides what to do with the action; this decides nothing about playback.
    """

    def __init__(
        self,
        engine: MenuHost,
        *,
        width: int = DVD_WIDTH,
        height: int = DVD_HEIGHT,
    ) -> None:
        self.engine = engine
        self.width = width
        self.height = height
        self.menu: DiscMenu | None = None
        self._buffer: memoryview | None = None
        self._began = 0.0
        self._frames = _Frames()

    # -- coming and going --------------------------------------------------

    def start(
        self,
        root: Path | str,
        *,
        title_set: int = 1,
        kind: str = "",
        on_frame: Callable[[], None] | None = None,
    ) -> DiscMenu | None:
        """Read the disc's menu and start its video. ``None`` if it has none.

        ``on_frame`` is called from libvlc's own thread every time a frame
        lands, so it must do nothing but wake the interface up — a queued
        signal, and no more.
        """
        found = menu_reader.read(root, title_set=title_set, kind=kind)
        if not isinstance(found, DiscMenu):
            return None
        return self.start_with(found, on_frame=on_frame)

    def start_with(
        self, found: DiscMenu, *, on_frame: Callable[[], None] | None = None
    ) -> DiscMenu:
        """Start a menu somebody else already read (off the interface's thread)."""
        self.menu = found
        if repairs.ON:
            self.height = found.lines
        self._frames.tell = on_frame or _nobody
        self._buffer = self.engine.use_memory_output(
            self.width, self.height, self._frames.landed
        )
        self._play()
        return found

    def can_turn_to(self, found: DiscMenu) -> bool:
        """Can ``found`` be shown in the buffer that is there already?"""
        return self.menu is not None and self._buffer is not None and self.height == found.lines

    def turned_to(self, found: DiscMenu) -> MenuSession:
        """Another page of the same menus, in a session of its own.

        It takes the engine and the buffer over, and this one is done. The
        picture that is up stays there until the first new one lands.
        """
        after = MenuSession(self.engine, width=self.width, height=self.height)
        after._buffer, self._buffer = self._buffer, None
        after._frames, self._frames = self._frames, after._frames
        after.menu, self.menu = found, None
        after._play()
        return after

    def _play(self) -> None:
        assert self.menu is not None
        self._began = time.monotonic()
        page = self.menu.page
        self.engine.open(
            MediaTarget.dvd_title([self.menu.vob])
            if page is None
            else MediaTarget.dvd_page(self.menu.vob, page.sectors)
        )
        self.engine.play()

    def go_round(self) -> None:
        """The menu's own video ran out. Start it again, with the same button lit.

        A video that is over in no time is a still picture. The surface has it
        already, and it is left there.
        """
        if self.menu is not None and time.monotonic() - self._began > A_STILL_SECONDS:
            self._play()

    @property
    def page(self) -> Page | None:
        """The page that is up, when the disc's tables were followed to it."""
        return self.menu.page if self.menu is not None else None

    @property
    def memory(self) -> vm.Registers | None:
        """What the disc remembers. A copy of it, to be written in."""
        if self.menu is None or self.menu.page is None:
            return None
        return self.menu.navigator.registers.copy()

    def remember(self, registers: vm.Registers, *, since: vm.Registers | None = None) -> None:
        """The disc's commands have run, and this is what they wrote down.

        ``since`` is what they started from. The button may have been moved
        meanwhile, and then it stays where it is unless they named one, or the
        page itself says which is lit each time it begins.
        """
        if self.menu is None:
            return
        navigator, button = self.menu.navigator, vm.SPRM_HIGHLIGHTED_BUTTON
        named = since is None or registers.system[button] != since.system[button]
        lit = navigator.registers.system[button]
        navigator.registers.general[:] = registers.general
        navigator.registers.system[:] = registers.system
        if named:
            navigator.light_what_is_remembered()
        else:
            navigator.registers.system[button] = lit

    def stop(self) -> None:
        """Take the menu down. Whatever plays next gets a clean engine."""
        self.menu = None
        self._buffer = None
        self._frames.tell = _nobody
        self.engine.stop()

    @property
    def active(self) -> bool:
        return self.menu is not None

    @property
    def has_its_picture(self) -> bool:
        """Is what the buffer holds this page's own, and not the last one's still?"""
        return getattr(self.engine, "picture_is_new", True)

    @property
    def buffer(self) -> memoryview | None:
        """The frame the surface should paint from."""
        return self._buffer

    # -- being pressed -----------------------------------------------------

    def press(self, action: NavAction) -> Action:
        """A direction or an activation, from the keyboard, a pad or a remote."""
        if self.menu is None:
            return Action(kind="nothing")
        return self.menu.navigator.press(action)

    def point_at(self, x: int, y: int) -> bool:
        """The pointer moved. True when it changed which button is lit."""
        if self.menu is None:
            return False
        return self.menu.navigator.point_at(x, y)

    def click_at(self, x: int, y: int) -> Action:
        if self.menu is None:
            return Action(kind="nothing")
        return self.menu.navigator.click_at(x, y)

    # -- what the surface needs to draw ------------------------------------

    def presentation(self) -> dict:
        """Everything :class:`~wti_player.ui.menu_surface.MenuSurface` needs.

        Kept as a plain dictionary rather than a widget call so that this
        module never imports Qt, which is what keeps it testable.
        """
        if self.menu is None:
            return {}
        highlight = self.menu.navigator.highlight
        colours = (
            highlight.colours_for(self.menu.navigator.selected_button)
            if highlight is not None
            else None
        )
        shown: dict[str, object] = {
            "navigator": self.menu.navigator,
            "subpicture": self.menu.subpicture,
            "chain_palette": list(self.menu.palette),
            "highlight_palette": colours.selected_palette if colours else None,
            "highlight_alpha": colours.selected_alpha if colours else None,
        }
        if self.menu.page is not None:
            shown["shape"] = 16 / 9 if self.menu.widescreen else 4 / 3
        return shown


__all__ = ["MenuHost", "MenuSession"]
