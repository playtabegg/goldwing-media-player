"""Carrying out a DVD's commands.

:mod:`dvd_vm` says what eight bytes of command mean, and refuses the ones that
depend on what the disc has remembered. This has the disc's memory at hand, its
registers, so it carries every command out: the comparisons, the sums, and the
jumps that only happen when a comparison holds.

A menu of more than one page needs that. Before a page is shown the disc runs
a small program that says which button is lit, and which page it really is.

The layouts follow libdvdnav, as in :mod:`dvd_vm`. They were checked against
dvdauthor's own disassembler, which reads them in the same places.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from . import dvd_vm as vm
from .dvd_vm import Instruction, Op, Registers, getbits

#: The largest number a register holds.
TOP = 0xFFFF

#: How many commands one program may carry out. The longest has 128, and one
#: that goes on for longer than this is going round in circles.
MOST_STEPS = 10_000


@dataclass(frozen=True)
class Step:
    """What one command came to. Nothing set means: go on with the next one."""

    #: The line to go on from, counted from 1.
    line: int = 0
    #: The rest of the program is to be left.
    over: bool = False
    #: Somewhere else to go: a link, a jump, or a command nobody knows.
    go: Instruction | None = None


_NEXT = Step()


def _holds(comparison: int, one: int, other: int) -> bool:
    if comparison == 1:
        return bool(one & other)
    if comparison == 2:
        return one == other
    if comparison == 3:
        return one != other
    if comparison == 4:
        return one >= other
    if comparison == 5:
        return one > other
    if comparison == 6:
        return one <= other
    if comparison == 7:
        return one < other
    return True


class _Command:
    """One command, with the registers it reads."""

    def __init__(self, raw: bytes, registers: Registers) -> None:
        self.raw = bytes(raw[:8]).ljust(8, b"\x00")
        self.word = int.from_bytes(self.raw, "big")
        self.registers = registers

    def bits(self, start: int, count: int) -> int:
        return getbits(self.word, start, count)

    def register(self, name: int) -> int:
        """A register by its name in a command: the top bit says a system one."""
        if name & 0x80:
            return self.registers.get(vm.GPRM_COUNT + (name & 0x7F))
        return self.registers.general[name & 0x0F]

    def value(self, immediate: int, start: int) -> int:
        """Sixteen bits: a number, or the register that the lower eight name."""
        if immediate:
            return self.bits(start, 16)
        return self.register(self.bits(start - 8, 8))

    # The four places a comparison is written in, by the kind of command.

    @property
    def comparison(self) -> int:
        return self.bits(54, 3)

    def test_1(self) -> bool:
        return _holds(
            self.comparison,
            self.register(self.bits(39, 8)),
            self.value(self.bits(55, 1), 31),
        )

    def test_2(self) -> bool:
        return _holds(
            self.comparison, self.register(self.bits(15, 8)), self.register(self.bits(7, 8))
        )

    def test_3(self) -> bool:
        return _holds(
            self.comparison,
            self.register(self.bits(47, 8)),
            self.value(self.bits(55, 1), 15),
        )

    def test_4(self) -> bool:
        return _holds(
            self.comparison,
            self.registers.general[self.bits(51, 4)],
            self.value(self.bits(55, 1), 31),
        )

    def test_5(self) -> bool:
        return _holds(
            self.comparison, self.register(self.bits(31, 8)), self.register(self.bits(23, 8))
        )

    # What a command does to the registers.

    def set_general(self, target: int, other: int, value: int) -> None:
        """One sum. A register stops at its largest number and at nothing."""
        general = self.registers.general
        now = general[target]
        what = self.bits(59, 4)
        if what == 1:
            now = value
        elif what == 2:  # the two change places
            general[other], now = now, value
        elif what == 3:
            now = min(TOP, now + value)
        elif what == 4:
            now = max(0, now - value)
        elif what == 5:
            now = min(TOP, now * value)
        elif what == 6:
            now = now // value if value else TOP
        elif what == 7:
            now = now % value if value else TOP
        elif what == 8:
            now = random.randint(1, value) if value else 0
        elif what == 9:
            now &= value
        elif what == 10:
            now |= value
        elif what == 11:
            now ^= value
        general[target] = now & TOP

    def set_system(self) -> bool:
        """The player's own registers. False for one that is not known."""
        system, immediate = self.registers.system, self.bits(60, 1)
        what = self.bits(59, 4)
        if what == 1:  # the sound, the subtitles and the angle, any of them
            for which in (vm.SPRM_AUDIO_STREAM, vm.SPRM_SUBTITLE_STREAM, vm.SPRM_ANGLE):
                place = 47 - 8 * which
                if self.bits(place, 1):
                    system[which] = (
                        self.bits(place - 1, 7)
                        if immediate
                        else self.registers.general[self.bits(place - 4, 4)]
                    )
        elif what == 2:  # a timer, and the chain to go to when it runs out
            system[vm.SPRM_NAV_TIMER] = self.value(immediate, 47)
            system[vm.SPRM_NAV_TIMER + 1] = self.bits(23, 8)
        elif what == 3:  # a register, and whether it counts seconds by itself
            self.registers.general[self.bits(19, 4)] = self.value(immediate, 47)
        elif what == 6:
            system[vm.SPRM_HIGHLIGHTED_BUTTON] = self.value(immediate, 31)
        elif what:
            return False
        return True

    # Where a command leads.

    def link(self) -> Step:
        if not self.bits(51, 4):
            return _NEXT
        return _gone(vm._decode_link(self.word, self.raw))

    def link_by_number(self) -> Step:
        """The link in the last two bytes, of the kinds that always have one."""
        number = self.bits(4, 5)
        op = vm._LINK_SUB.get(number, Op.UNKNOWN)
        note = "" if op is not Op.UNKNOWN else f"link sub-instruction {number}"
        return _gone(Instruction(op=op, button=self.bits(15, 6), raw=self.raw, note=note))

    def unknown(self, note: str) -> Step:
        return Step(go=Instruction(op=Op.UNKNOWN, raw=self.raw, note=note))


def _gone(link: Instruction) -> Step:
    if link.op is Op.LINK_NO_LINK and not link.button:
        return _NEXT
    return Step(go=link)


def step(raw: bytes, registers: Registers) -> Step:
    """Carry out one command. The registers are changed in place."""
    command = _Command(raw, registers)
    kind = command.bits(63, 3)

    if kind == 0:
        if not command.test_1():
            return _NEXT
        what = command.bits(51, 4)
        if what == 1:
            return Step(line=command.bits(7, 8))
        if what == 2:
            return Step(over=True)
        if what == 3:
            # Nobody is asked for a password here, so the level is given.
            registers.system[vm.SPRM_PARENTAL_LEVEL] = command.bits(11, 4)
            return Step(line=command.bits(7, 8))
        return _NEXT if what == 0 else command.unknown(f"special operation {what}")

    if kind == 1:
        if command.bits(60, 1):
            if not command.test_2():
                return _NEXT
            return Step(go=vm._decode_jump(command.word, command.raw))
        if not command.test_1():
            return _NEXT
        if not command.bits(51, 4):
            return _NEXT
        return command.link()

    if kind == 2:
        if not command.test_2():
            return _NEXT
        if not command.set_system():
            return command.unknown(f"system register set {command.bits(59, 4)}")
        return command.link()

    if kind == 3:
        if not command.test_3():
            return _NEXT
        command.set_general(
            command.bits(35, 4), command.bits(19, 4), command.value(command.bits(60, 1), 31)
        )
        return command.link()

    if kind == 4:  # a sum, and then a link if a comparison holds
        command.set_general(
            command.bits(51, 4), command.bits(35, 4), command.value(command.bits(60, 1), 47)
        )
        return command.link_by_number() if command.test_4() else _NEXT

    if kind in (5, 6):  # a sum if a comparison holds, and a link with it, or always
        immediate = command.bits(60, 1)
        holds = command.test_5() if immediate else command.test_1()
        if holds:
            value = command.bits(47, 16) if immediate else command.register(command.bits(47, 8))
            command.set_general(command.bits(51, 4), command.bits(43, 4), value)
        return command.link_by_number() if holds or kind == 6 else _NEXT

    return command.unknown(f"instruction group {kind}")


def run(commands: Sequence[bytes], registers: Registers) -> Instruction | None:
    """Carry out a whole program. What it leads to, or ``None`` when it ends."""
    place = 0
    for _ in range(MOST_STEPS):
        if not 0 <= place < len(commands):
            return None
        done = step(commands[place], registers)
        if done.go is not None:
            return done.go
        if done.over:
            return None
        place = done.line - 1 if done.line else place + 1
    return Instruction(op=Op.UNKNOWN, note="a program that never ends")


__all__ = ["Step", "run", "step"]
