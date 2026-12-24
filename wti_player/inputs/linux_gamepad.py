"""A controller on Linux, read from the kernel's own joystick device.

The rest of the Player knows one shape of controller, XInput's, and the
bindings are written against it. ``/dev/input/js*`` gives one for whatever the
kernel knows how to talk to, and anybody may read it, so nothing has to be
installed or allowed. It says which button is which, and that is also how a
drawing tablet or a mouse, which can turn up under the same name, is told from
a controller.

Plugging one in half way through is ordinary: while there is none, the folder
is looked at again once a second.
"""

from __future__ import annotations

import array
import os
import struct
import time
from collections.abc import Callable
from pathlib import Path

from . import gamepad as pad

DEVICES = Path("/dev/input")
#: Where the kernel says who made it.
MAKERS = Path("/sys/class/input")

#: ``struct js_event``: when, how much, what, and which one.
_EVENT = struct.Struct("=IhBB")
_BUTTON, _AXIS, _AS_IT_WAS = 0x01, 0x02, 0x80
_AT_ONCE = 64

# From linux/joystick.h: how many there are, and what each of them is.
_HOW_MANY_AXES, _HOW_MANY_BUTTONS = 0x80016A11, 0x80016A12
_WHICH_AXES, _WHICH_BUTTONS = 0x80406A32, 0x84006A34

# From linux/input-event-codes.h.
_SOUTH, _EAST, _NORTH, _WEST = 0x130, 0x131, 0x133, 0x134
_STICK_X, _STICK_Y, _HAT_X, _HAT_Y = 0x00, 0x01, 0x10, 0x11

_BUTTONS = {
    _SOUTH: pad.BUTTON_A,
    _EAST: pad.BUTTON_B,
    _NORTH: pad.BUTTON_X,
    _WEST: pad.BUTTON_Y,
    0x136: pad.SHOULDER_LEFT,
    0x137: pad.SHOULDER_RIGHT,
    0x13A: pad.BACK,
    0x13B: pad.START,
    0x220: pad.DPAD_UP,
    0x221: pad.DPAD_DOWN,
    0x222: pad.DPAD_LEFT,
    0x223: pad.DPAD_RIGHT,
}
#: The kernel names two buttons by where they sit, and most drivers go by the
#: letter printed on them instead. Sony's and Nintendo's go by the place.
_BY_PLACE = {**_BUTTONS, _NORTH: pad.BUTTON_Y, _WEST: pad.BUTTON_X}
_MAKERS_BY_PLACE = frozenset({"054c", "057e"})

LOOK_AGAIN = 1.0


class NotAController(OSError):
    """A joystick, a wheel or a tablet: nothing the Player's bindings fit."""


class Joystick:
    """One device, open. Raises ``OSError`` when it is no controller or cannot be read."""

    def __init__(self, device: Path, makers: Path = MAKERS) -> None:
        self._file = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
        try:
            self._axes = self._map(_HOW_MANY_AXES, _WHICH_AXES, array.array("B", bytes(64)))
            self._buttons = self._map(_HOW_MANY_BUTTONS, _WHICH_BUTTONS, array.array("H", bytes(1024)))
            if _SOUTH not in self._buttons:
                raise NotAController(f"{device} is not a controller")
        except OSError:
            self.close()
            raise
        self._means = _BY_PLACE if self._maker(device.name, makers) in _MAKERS_BY_PLACE else _BUTTONS
        self._down: set[int] = set()
        self._at: dict[int, int] = {}

    def _map(self, how_many: int, which: int, names: array.array[int]) -> list[int]:
        import fcntl

        count = array.array("B", [0])
        fcntl.ioctl(self._file, how_many, count, True)
        fcntl.ioctl(self._file, which, names, True)
        return list(names[: count[0]])

    @staticmethod
    def _maker(name: str, makers: Path) -> str:
        try:
            return (makers / name / "device" / "id" / "vendor").read_text(encoding="ascii").strip().lower()
        except (OSError, UnicodeDecodeError):
            return ""

    def read(self) -> pad.PadState:
        """Everything that happened since last time, and how it stands now.

        The kernel tells how each button stands when the device is opened.
        Raises ``OSError`` once the controller has gone.
        """
        while True:
            try:
                heard = os.read(self._file, _EVENT.size * _AT_ONCE)
            except BlockingIOError:
                break
            for _when, value, kind, number in _EVENT.iter_unpack(heard):
                self._take(kind & ~_AS_IT_WAS, number, value)
            if len(heard) < _EVENT.size * _AT_ONCE:
                break
        return self._state()

    def _take(self, kind: int, number: int, value: int) -> None:
        if kind == _BUTTON and number < len(self._buttons):
            code = self._buttons[number]
            self._down.add(code) if value else self._down.discard(code)
        elif kind == _AXIS and number < len(self._axes):
            self._at[self._axes[number]] = value

    def _state(self) -> pad.PadState:
        buttons = 0
        for code in self._down:
            buttons |= self._means.get(code, 0)
        for axis, before, after in (
            (_HAT_X, pad.DPAD_LEFT, pad.DPAD_RIGHT),
            (_HAT_Y, pad.DPAD_UP, pad.DPAD_DOWN),
        ):
            place = self._at.get(axis, 0)
            buttons |= before if place < 0 else after if place > 0 else 0
        # The kernel counts downwards, XInput upwards.
        return pad.PadState(
            buttons=buttons, stick_x=self._at.get(_STICK_X, 0), stick_y=-self._at.get(_STICK_Y, 0)
        )

    def close(self) -> None:
        os.close(self._file)


class LinuxPads:
    """The first controller connected to this computer."""

    #: Nothing has to be there for one to be plugged in later.
    available = True

    def __init__(
        self,
        devices: Path = DEVICES,
        opener: Callable[[Path], Joystick] = Joystick,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._devices, self._opener, self._clock = devices, opener, clock
        self._open: Joystick | None = None
        self._look_at = clock()
        #: What was opened and was no controller, by name and by which one it was.
        self._refused: dict[Path, tuple[int, int]] = {}

    def read(self) -> pad.PadState | None:
        if self._open is None:
            self._look()
        if self._open is None:
            return None
        try:
            return self._open.read()
        except OSError:
            self._open.close()
            self._open = None
            return None

    def _look(self) -> None:
        now = self._clock()
        if now < self._look_at:
            return
        self._look_at = now + LOOK_AGAIN
        for device in sorted(self._devices.glob("js*"), key=lambda path: (len(path.name), path.name)):
            try:
                found = device.stat()
                # Another device under the same name is a new file to the kernel.
                this_one = found.st_ino, found.st_ctime_ns
                if self._refused.get(device) == this_one:
                    continue
                self._open = self._opener(device)
                return
            except NotAController:
                self._refused[device] = this_one
            except OSError:
                continue


__all__ = ["Joystick", "LinuxPads"]
