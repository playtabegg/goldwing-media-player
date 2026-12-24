"""A controller on a Mac, read through Apple's own GameController.

The rest of the Player knows one shape of controller, XInput's, and the
bindings are written against it. This reads whatever the Mac knows how to talk
to (Xbox, PlayStation, Nintendo, and the ones made for a Mac) and answers in
that shape, so the bindings, the repeat and the dead zone are shared.

Plugging one in half way through is ordinary: the list is asked for each time.
"""

from __future__ import annotations

from typing import Any

from . import gamepad as pad


class MacPads:
    """The first controller connected to this Mac."""

    def __init__(self, framework: Any = None) -> None:
        if framework is None:
            try:
                import GameController as framework
            except ImportError:
                # A checkout without the Mac extras. No controller is not an error.
                framework = None
        self._framework = framework

    @property
    def available(self) -> bool:
        return self._framework is not None

    def read(self) -> pad.PadState | None:
        if self._framework is None:
            return None
        for controller in self._framework.GCController.controllers() or ():
            found = controller.extendedGamepad()
            if found is not None:
                return state_of(found)
        return None


def _down(button: Any) -> bool:
    # A pad without a button of that name answers None for it.
    return button is not None and bool(button.isPressed())


def _axis(value: float) -> int:
    return max(-pad.STICK_MAX, min(pad.STICK_MAX, int(value * pad.STICK_MAX)))


def state_of(found: Any) -> pad.PadState:
    """One sample, in XInput's bits."""
    cross, stick = found.dpad(), found.leftThumbstick()
    buttons = 0
    for bit, button in (
        (pad.DPAD_UP, cross.up()),
        (pad.DPAD_DOWN, cross.down()),
        (pad.DPAD_LEFT, cross.left()),
        (pad.DPAD_RIGHT, cross.right()),
        (pad.BUTTON_A, found.buttonA()),
        (pad.BUTTON_B, found.buttonB()),
        (pad.BUTTON_X, found.buttonX()),
        (pad.BUTTON_Y, found.buttonY()),
        (pad.SHOULDER_LEFT, found.leftShoulder()),
        (pad.SHOULDER_RIGHT, found.rightShoulder()),
        (pad.START, found.buttonMenu()),
        (pad.BACK, found.buttonOptions()),
    ):
        if _down(button):
            buttons |= bit
    return pad.PadState(
        buttons=buttons,
        stick_x=_axis(stick.xAxis().value()),
        stick_y=_axis(stick.yAxis().value()),
    )


__all__ = ["MacPads", "state_of"]
