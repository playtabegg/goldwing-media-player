"""Carrying out a DVD's small programs.

Nearly every program here was written as text, compiled by dvdauthor 0.7.2, and
is kept as the bytes it made. So what is checked is another tool's idea of each
command, and not this one's idea of itself. The two kinds dvdauthor never
writes were read back with its disassembler.
"""

from __future__ import annotations

import pytest

from wti_player.formats import dvd_run
from wti_player.formats import dvd_vm as vm
from wti_player.formats.dvd_vm import Op, Registers


def program(text: str) -> list[bytes]:
    return [bytes.fromhex(word) for word in text.split()]


def ran(text: str) -> tuple[Registers, vm.Instruction | None]:
    registers = Registers.of_a_player()
    return registers, dvd_run.run(program(text), registers)


COMPILED = [
    pytest.param(
        # g1 = 5; g2 = g1; g2 += 7; g3 = g2; g3 *= 3; g4 = g3; g4 /= 5; g5 = g3; g5 %= 5;
        # g6 = g3; g6 -= 100; g7 = 60000; g7 += 60000; g8 = 12; g8 &= 10; g9 = 12; g9 |= 3;
        # g10 = 12; g10 ^= 10;
        "7100000100050000 6100000200010000 7300000200070000 6100000300020000 7500000300030000"
        " 6100000400030000 7600000400050000 6100000500030000 7700000500050000 6100000600030000"
        " 7400000600640000 71000007ea600000 73000007ea600000 71000008000c0000 79000008000a0000"
        " 71000009000c0000 7a00000900030000 7100000a000c0000 7b00000a000a0000",
        {1: 5, 2: 12, 3: 36, 4: 7, 5: 1, 6: 0, 7: 0xFFFF, 8: 8, 9: 15, 10: 6},
        id="sums, which stop at nothing and at the largest number",
    ),
    pytest.param(
        # g1 = 3; if (g1 eq 3) { g2 = 1; } else { g2 = 2; } if (g1 ne 3) { g3 = 1; }
        # else { g3 = 2; } if (g1 gt 2) g4 = 1; if (g1 ge 3) g5 = 1; if (g1 lt 3) g6 = 1;
        # if (g1 le 3) g7 = 1; if ((g1 & 2) != 0) g8 = 1; if ((g1 & 4) != 0) g9 = 1;
        "7100000100030000 00b1000100030005 7100000200010000 0001000000000006 7100000200020000"
        " 00a1000100030009 7100000300010000 000100000000000a 7100000300020000 71d0010400010002"
        " 71c0010500010003 71f0010600010003 71e0010700010003 6100000d00010000 7900000d00020000"
        " 71b00d0800010000 6100000d00010000 7900000d00040000 71b00d0900010000",
        {1: 3, 2: 1, 3: 2, 4: 1, 5: 1, 6: 0, 7: 1, 8: 1, 9: 0},
        id="every comparison with a number",
    ),
    pytest.param(
        # g1 = 3; g2 = 4; if (g1 eq g2) g3 = 1; if (g1 lt g2) g4 = 1;
        # if ((g1 lt g2) and (g2 gt 3)) g5 = 1; if ((g1 gt g2) or (g2 gt 3)) g6 = 1;
        # if (not (g1 eq 3)) g7 = 1;
        "7100000100030000 7100000200040000 7120010300010002 7170010400010002 0041000100020007"
        " 71d0020500010003 0051000100020009 00e100020003000a 7100000600010000 71b0010700010003",
        {3: 0, 4: 1, 5: 1, 6: 1, 7: 0},
        id="comparisons with another register",
    ),
    pytest.param(
        # audio = 2; subtitle = 65; angle = 3; button = 3072;
        # g1 = audio; g2 = subtitle; g3 = angle; g4 = button;
        "51000082c1830000 560000000c000000 6100000100810000 6100000200820000 6100000300830000"
        " 6100000400880000",
        {1: 2, 2: 65, 3: 3, 4: 3072},
        id="the player's own registers, from numbers",
    ),
    pytest.param(
        # g1 = 5; subtitle = g1; g2 = 2; audio = g2; g3 = 2048; button = g3;
        "7100000100050000 4100000081000000 7100000200020000 4100008200000000 7100000308000000"
        " 4600000000030000 6100000400810000 6100000500820000 6100000600880000",
        {4: 2, 5: 5, 6: 2048},
        id="the player's own registers, from others",
    ),
    pytest.param(
        # g1 = 1; if (g1 eq 1) { button = 2048; } if (g1 eq 2) { button = 4096; }
        # if (button eq 2048) g2 = 9;
        "7100000100010000 00b1000100010004 5600000008000000 00b1000100020006 5600000010000000"
        " 71a0880200090800",
        {2: 9},
        id="lines that are left out",
    ),
    pytest.param(
        # g1 = 7; g2 = 9; g1 = g2 - g1; g3 = (g1 + 3) * 4;
        "7100000100070000 7100000200090000 6100000d00020000 6400000d00010000 61000001000d0000"
        " 6100000300010000 7300000300030000 7500000300040000",
        {1: 2, 3: 20},
        id="longer sums",
    ),
    pytest.param(
        # g1 = 100; g2 = random(g1); if (g2 ge 1) { if (g2 le 100) g3 = 1; }
        "7100000100640000 6800000200010000 00f1000200010005 71e0020300010064 0000000000000000",
        {3: 1},
        id="a number by chance",
    ),
]


@pytest.mark.parametrize(("text", "wanted"), COMPILED)
def test_what_a_program_leaves_in_the_registers(text: str, wanted: dict[int, int]) -> None:
    registers, link = ran(text)
    assert link is None
    assert {number: registers.general[number] for number in wanted} == wanted


@pytest.mark.parametrize(
    ("text", "op", "target"),
    [
        # g1 = 4; if (g1 eq 4) jump menu 2; g2 = 1;
        ("7100000100040000 20a4000100040002 7100000200010000", Op.LINK_PGCN, 2),
        # g1 = 4; if (g1 eq 5) jump menu 2; g2 = 1; jump title 1 chapter 1;
        (
            "7100000100040000 20a4000100050002 7100000200010000 3005000100010000",
            Op.JUMP_VTS_PTT,
            1,
        ),
        # if (g1 eq 0) jump title 1; jump menu 2;
        ("00b1000100000003 3003000000010000 2004000000000002", Op.JUMP_VTS_TITLE, 1),
        # g3 = subtitle; if (g3 eq 62) jump vmgm menu entry title; jump menu 2;
        (
            "6100000300820000 00b10003003e0004 3006000000420000 2004000000000002",
            Op.JUMP_SS_VMGM_MENU,
            2,
        ),
    ],
)
def test_where_a_program_leads(text: str, op: Op, target: int) -> None:
    _registers, link = ran(text)
    assert link is not None
    assert (link.op, link.target) == (op, target)


def test_a_link_can_set_a_register_on_its_way() -> None:
    # g1 = 4; button = 2048; if (g1 gt 3) { g1 = 0; jump menu 2; } jump title 1;
    registers, link = ran(
        "7100000100040000 5600000008000000 00e1000100030005 7104000100000002 3003000000010000"
    )
    assert link is not None and (link.op, link.target) == (Op.LINK_PGCN, 2)
    assert registers.general[1] == 0
    assert registers.system[vm.SPRM_HIGHLIGHTED_BUTTON] == 2048


@pytest.mark.parametrize(
    ("command", "before", "g1", "goes"),
    [
        # g1 = 5; if (g1 == 5) { button = 1k; jump pgc top; }
        ("91a1000500050409", {1: 0, 2: 5}, 5, True),
        # g1 = g2; if (g1 == 5) { button = 1k; jump pgc top; }
        ("81a1000200050409", {1: 0, 2: 5}, 5, True),
        ("81a1000200050409", {1: 0, 2: 9}, 9, False),
        # if (g3 == 7) { g1 = g2; button = 1k; jump pgc top; }
        ("a1a1020300070409", {2: 5, 3: 7}, 5, True),
        ("a1a1020300070409", {2: 9, 3: 1}, 0, False),
        # if (g3 == 7) { g1 = g2; } button = 1k; jump pgc top;
        ("c1a1020300070409", {2: 5, 3: 7}, 5, True),
        ("c1a1020300070409", {2: 9, 3: 1}, 0, True),
    ],
)
def test_the_three_kinds_that_do_a_sum_and_a_link_in_one(
    command: str, before: dict[int, int], g1: int, goes: bool
) -> None:
    registers = Registers.of_a_player()
    for number, value in before.items():
        registers.general[number] = value
    done = dvd_run.step(bytes.fromhex(command), registers)
    assert registers.general[1] == g1
    assert (done.go is not None) is goes
    if done.go is not None:
        assert (done.go.op, done.go.button) == (Op.LINK_TOP_PGC, 1)


class TestProgramsThatMakeNoSense:
    def test_one_that_never_ends_is_let_go_of(self) -> None:
        _registers, link = ran("0001000000000001")  # goto l1;
        assert link is not None and link.op is Op.UNKNOWN

    def test_a_line_that_is_not_there_is_the_end(self) -> None:
        assert ran("0001000000000063")[1] is None

    def test_a_command_nobody_knows_is_said_to_be_one(self) -> None:
        _registers, link = ran("e000000000000000")
        assert link is not None and link.op is Op.UNKNOWN

    @pytest.mark.parametrize("command", ["7600000100000000", "7700000100000000"])
    def test_a_division_by_nothing(self, command: str) -> None:
        registers, link = ran("7100000100050000 " + command)
        assert link is None and registers.general[1] == 0xFFFF

    def test_no_command_can_raise(self) -> None:
        import random

        dice = random.Random(1951)
        for _ in range(20_000):
            registers = Registers.of_a_player()
            dvd_run.run([dice.randbytes(8) for _ in range(4)], registers)
            assert all(0 <= value <= 0xFFFF for value in registers.general + registers.system)
