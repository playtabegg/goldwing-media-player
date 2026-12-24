"""Keyboard and gamepad, reduced to actions.

Both are pure functions of what was pressed, so both are tested without a
window, a controller, or a disc.
"""

from __future__ import annotations

import os
import struct
import sys
import time
from pathlib import Path

import pytest

from wti_player.inputs import linux_gamepad
from wti_player.inputs.actions import PlayerAction
from wti_player.inputs.gamepad import (
    BUTTON_A,
    BUTTON_B,
    BUTTON_X,
    BUTTON_Y,
    DPAD_DOWN,
    DPAD_LEFT,
    DPAD_RIGHT,
    DPAD_UP,
    REPEAT_DELAY_MS,
    REPEAT_RATE_MS,
    SHOULDER_RIGHT,
    START,
    STICK_DEADZONE,
    GamepadSource,
    PadState,
    XInputReader,
)
from wti_player.inputs.keymap import (
    KEY_DOWN,
    KEY_LEFT,
    KEY_RETURN,
    KEY_RIGHT,
    KEY_SPACE,
    KEY_UP,
    action_for,
)


class TestKeymap:
    def test_arrows_move_the_highlight_inside_a_menu(self) -> None:
        assert action_for(KEY_UP, in_menu=True) is PlayerAction.UP
        assert action_for(KEY_DOWN, in_menu=True) is PlayerAction.DOWN
        assert action_for(KEY_LEFT, in_menu=True) is PlayerAction.LEFT
        assert action_for(KEY_RIGHT, in_menu=True) is PlayerAction.RIGHT

    def test_arrows_seek_and_change_volume_outside_one(self) -> None:
        # Left and right seeking during a film, and moving a highlight in a
        # menu, is what every disc player does. Getting it backwards is the
        # difference between a menu that works and one that feels broken.
        assert action_for(KEY_LEFT, in_menu=False) is PlayerAction.SKIP_BACK
        assert action_for(KEY_RIGHT, in_menu=False) is PlayerAction.SKIP_FORWARD
        assert action_for(KEY_UP, in_menu=False) is PlayerAction.VOLUME_UP
        assert action_for(KEY_DOWN, in_menu=False) is PlayerAction.VOLUME_DOWN

    def test_enter_and_space_mean_the_same_thing_everywhere(self) -> None:
        assert action_for(KEY_RETURN, in_menu=True) is PlayerAction.ACTIVATE
        assert action_for(KEY_RETURN, in_menu=False) is PlayerAction.ACTIVATE
        assert action_for(KEY_SPACE, in_menu=True) is PlayerAction.PLAY_PAUSE

    def test_an_unmapped_key_is_nothing(self) -> None:
        assert action_for(0x5A, in_menu=True) is None


class TestGamepad:
    def test_a_button_fires_once_when_pressed(self) -> None:
        reader = XInputReader()
        assert reader.poll(PadState(buttons=BUTTON_A), 0) == [PlayerAction.ACTIVATE]
        assert reader.poll(PadState(buttons=BUTTON_A), 16) == []
        assert reader.poll(PadState(buttons=BUTTON_A), 32) == []

    def test_releasing_and_pressing_again_fires_again(self) -> None:
        reader = XInputReader()
        reader.poll(PadState(buttons=BUTTON_A), 0)
        reader.poll(PadState(), 16)
        assert reader.poll(PadState(buttons=BUTTON_A), 32) == [PlayerAction.ACTIVATE]

    def test_a_held_direction_repeats_after_a_delay(self) -> None:
        reader = XInputReader()
        assert reader.poll(PadState(buttons=DPAD_DOWN), 0) == [PlayerAction.DOWN]
        assert reader.poll(PadState(buttons=DPAD_DOWN), REPEAT_DELAY_MS - 50) == []
        assert reader.poll(PadState(buttons=DPAD_DOWN), REPEAT_DELAY_MS) == [PlayerAction.DOWN]
        assert reader.poll(PadState(buttons=DPAD_DOWN), REPEAT_DELAY_MS + 10) == []
        assert reader.poll(
            PadState(buttons=DPAD_DOWN), REPEAT_DELAY_MS + REPEAT_RATE_MS
        ) == [PlayerAction.DOWN]

    def test_a_held_action_button_never_repeats(self) -> None:
        reader = XInputReader()
        reader.poll(PadState(buttons=BUTTON_A), 0)
        assert reader.poll(PadState(buttons=BUTTON_A), 5000) == []

    def test_the_left_stick_works_as_a_d_pad(self) -> None:
        reader = XInputReader()
        assert reader.poll(PadState(stick_x=-STICK_DEADZONE - 1), 0) == [PlayerAction.LEFT]

    def test_a_stick_inside_the_dead_zone_is_still(self) -> None:
        reader = XInputReader()
        assert reader.poll(PadState(stick_x=STICK_DEADZONE - 1, stick_y=100), 0) == []

    def test_the_face_buttons_reach_the_menu(self) -> None:
        reader = XInputReader()
        fired = reader.poll(PadState(buttons=BUTTON_B | START), 0)
        assert PlayerAction.TOP_MENU in fired
        assert PlayerAction.PLAY_PAUSE in fired

    def test_unplugging_forgets_what_was_held(self) -> None:
        reader = XInputReader()
        reader.poll(PadState(buttons=DPAD_LEFT), 0)
        reader.release_all()
        assert reader.poll(PadState(buttons=DPAD_LEFT), 10) == [PlayerAction.LEFT]


# -- on Linux --------------------------------------------------------------------

on_linux = pytest.mark.skipif(sys.platform != "linux", reason="asks Linux itself")

SOUTH, EAST, NORTH, WEST, RIGHT_SHOULDER, STARTS = 0x130, 0x131, 0x133, 0x134, 0x137, 0x13B
BUTTON, AXIS, AS_IT_WAS = 1, 2, 0x80


def told(*events: tuple[int, int, int]) -> bytes:
    return b"".join(struct.pack("=IhBB", 0, value, kind, number) for kind, number, value in events)


class PipedJoystick(linux_gamepad.Joystick):
    """The kernel's end is a pipe. The answers about what is where are given."""

    BUTTONS = (SOUTH, EAST, NORTH, WEST, RIGHT_SHOULDER, STARTS)
    AXES = (0x00, 0x01, 0x10, 0x11)

    def _map(self, how_many, which, names):
        return list(self.AXES if which == linux_gamepad._WHICH_AXES else self.BUTTONS)


@pytest.fixture
def joystick(tmp_path: Path, monkeypatch):
    """A joystick and the end of it a test writes to."""
    if sys.platform == "win32":
        pytest.skip("Windows has no named pipes a file name leads to")
    pipe = tmp_path / "js0"
    os.mkfifo(pipe)
    made: list = []

    def make(maker: str = "045e", kind: type = PipedJoystick):
        about = tmp_path / "sys" / "js0" / "device" / "id"
        about.mkdir(parents=True, exist_ok=True)
        (about / "vendor").write_text(maker + "\n", encoding="ascii")
        stick = kind(pipe, tmp_path / "sys")
        made.append((stick, os.open(pipe, os.O_WRONLY)))
        return stick, made[-1][1]

    yield make
    for stick, end in made:
        os.close(end)
        stick.close()


class TestAControllerOnLinux:
    def test_buttons_go_down_and_up_and_the_first_word_counts(self, joystick) -> None:
        stick, end = joystick()
        assert stick.read() == PadState()
        # How things stood when it was opened comes marked, and means the same.
        os.write(end, told((BUTTON | AS_IT_WAS, 0, 1), (BUTTON, 5, 1), (BUTTON, 4, 1)))
        assert stick.read().buttons == BUTTON_A | START | SHOULDER_RIGHT
        os.write(end, told((BUTTON, 0, 0), (BUTTON, 5, 0), (BUTTON, 4, 0)))
        assert stick.read().buttons == 0

    def test_the_cross_and_the_stick(self, joystick) -> None:
        stick, end = joystick()
        os.write(end, told((AXIS, 2, -32767), (AXIS, 3, 32767)))
        assert stick.read().buttons == DPAD_LEFT | DPAD_DOWN
        os.write(end, told((AXIS, 2, 32767), (AXIS, 3, -32767)))
        assert stick.read().buttons == DPAD_RIGHT | DPAD_UP
        # Up is a small number to the kernel and a large one to the rest of the Player.
        os.write(end, told((AXIS, 2, 0), (AXIS, 3, 0), (AXIS, 1, -32767)))
        assert XInputReader().poll(stick.read(), 0) == [PlayerAction.UP]

    @pytest.mark.parametrize(("maker", "top", "left"), [("045e", WEST, NORTH), ("054c", NORTH, WEST)])
    def test_the_two_that_drivers_name_differently(self, joystick, maker: str, top: int, left: int) -> None:
        stick, end = joystick(maker)
        os.write(end, told((BUTTON, PipedJoystick.BUTTONS.index(top), 1)))
        assert stick.read().buttons == BUTTON_Y
        os.write(end, told((BUTTON, PipedJoystick.BUTTONS.index(top), 0), (BUTTON, PipedJoystick.BUTTONS.index(left), 1)))
        assert stick.read().buttons == BUTTON_X

    def test_more_than_one_reading_can_hold(self, joystick) -> None:
        stick, end = joystick()
        many = [(BUTTON, 0, turn % 2) for turn in range(linux_gamepad._AT_ONCE * 3 + 2)]
        os.write(end, told(*many))
        assert stick.read().buttons == BUTTON_A

    def test_a_mouse_is_not_a_controller(self, joystick) -> None:
        class Mouse(PipedJoystick):
            BUTTONS = (0x110, 0x111, 0x112)

        with pytest.raises(linux_gamepad.NotAController):
            joystick(kind=Mouse)


class FakeStick:
    def __init__(self, path: Path) -> None:
        self.path, self.there, self.closed = path, True, False

    def read(self) -> PadState:
        if not self.there:
            raise OSError(19, "No such device")
        return PadState(buttons=BUTTON_A)

    def close(self) -> None:
        self.closed = True


class TestPluggingOneIn:
    def test_found_later_lost_and_found_again(self, tmp_path: Path) -> None:
        now = [0.0]
        opened: list[FakeStick] = []

        def opener(path: Path) -> FakeStick:
            if path.name == "js0":
                raise PermissionError(13, "not for you")
            opened.append(FakeStick(path))
            return opened[-1]

        pads = linux_gamepad.LinuxPads(tmp_path, opener, clock=lambda: now[0])
        assert pads.available
        assert pads.read() is None
        for name in ("js0", "js10", "js2"):
            (tmp_path / name).write_bytes(b"")
        # Looked for once a second, and not thirty times.
        now[0] = 0.5
        assert pads.read() is None and opened == []
        now[0] = 1.5
        assert pads.read() == PadState(buttons=BUTTON_A)
        assert [stick.path.name for stick in opened] == ["js2"]
        opened[0].there = False
        assert pads.read() is None and opened[0].closed
        now[0] = 3.0
        assert pads.read() == PadState(buttons=BUTTON_A)

    def test_a_wheel_is_opened_once_and_not_once_a_second(self, tmp_path: Path) -> None:
        now = [0.0]
        opened: list[str] = []

        def opener(path: Path) -> FakeStick:
            opened.append(path.name)
            if path.read_bytes() == b"wheel":
                raise linux_gamepad.NotAController("a wheel")
            if path.read_bytes() == b"not yet":
                raise PermissionError(13, "not for you")
            return FakeStick(path)

        pads = linux_gamepad.LinuxPads(tmp_path, opener, clock=lambda: now[0])

        def look() -> PadState | None:
            now[0] += 1.5
            return pads.read()

        (tmp_path / "js0").write_bytes(b"wheel")
        (tmp_path / "js1").write_bytes(b"not yet")
        assert [look() for _ in range(3)] == [None] * 3
        # One that may not be read yet is asked again: the desktop allows it a moment later.
        assert opened == ["js0", "js1", "js1", "js1"]
        # Something else under the same name is another device.
        (tmp_path / "new").write_bytes(b"pad")
        (tmp_path / "new").replace(tmp_path / "js0")
        assert look() == PadState(buttons=BUTTON_A)

    def test_a_computer_with_no_such_folder(self, tmp_path: Path) -> None:
        assert linux_gamepad.LinuxPads(tmp_path / "none").read() is None


@on_linux
class TestTheKernelItself:
    def test_asking_costs_nothing_whatever_is_plugged_in(self) -> None:
        source = GamepadSource()
        assert source.available
        assert source.read() is None or isinstance(source.read(), PadState)

    def test_a_controller_made_for_the_occasion(self) -> None:
        """The kernel can be asked for a controller that is not there, by somebody it trusts."""
        if not os.access("/dev/uinput", os.W_OK):
            pytest.skip("needs /dev/uinput, which is root's")
        before = set(Path("/dev/input").glob("js*"))
        with MadeUp() as made:
            assert wait_for(lambda: set(Path("/dev/input").glob("js*")) - before), "the kernel made no joystick"
            pads = linux_gamepad.LinuxPads()
            assert wait_for(lambda: pads.read() is not None)
            made.press(SOUTH, True)
            made.press(STARTS, True)
            assert wait_for(lambda: pads.read() == PadState(buttons=BUTTON_A | START))
            made.press(SOUTH, False)
            made.press(STARTS, False)
            made.move(0x11, -1)
            assert wait_for(lambda: (pads.read() or PadState()).buttons == DPAD_UP)
        assert wait_for(lambda: pads.read() is None), "it was unplugged"


def wait_for(done, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(0.02)
    return False


class MadeUp:
    """A controller made of nothing, through /dev/uinput."""

    def __enter__(self) -> MadeUp:
        import fcntl

        self._file = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        keys, axes = PipedJoystick.BUTTONS, PipedJoystick.AXES
        for request, values in ((0x40045564, (1, 3)), (0x40045565, keys), (0x40045567, axes)):
            for value in values:
                fcntl.ioctl(self._file, request, value)
        most, least = [0] * 64, [0] * 64
        for axis in axes:
            most[axis], least[axis] = (1, -1) if axis >= 0x10 else (32767, -32768)
        os.write(self._file, struct.pack(
            "80s4HI256i", b"Goldwing test controller", 3, 0x045E, 0x028E, 1, 0,
            *most, *least, *([0] * 128),
        ))
        fcntl.ioctl(self._file, 0x5501)
        return self

    def __exit__(self, *_what: object) -> None:
        os.close(self._file)

    def _say(self, kind: int, code: int, value: int) -> None:
        os.write(self._file, struct.pack("llHHi", 0, 0, kind, code, value) + struct.pack("llHHi", 0, 0, 0, 0, 0))

    def press(self, button: int, down: bool) -> None:
        self._say(1, button, int(down))

    def move(self, axis: int, to: int) -> None:
        self._say(3, axis, to)
