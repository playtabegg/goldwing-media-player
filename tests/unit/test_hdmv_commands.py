"""The bytes of a Blu-ray menu's commands, held to two programs that are not ours.

Every other test of these commands writes one and reads it back, or compares
one with itself, so all of them passed while four commands were each one too
high. Nothing in the Player reads a command either: it leaves that to libbluray.
So the bytes are written out here, from

- tsMuxeR 2.7.0, whose own ``MovieObject.bdmv`` for a disc with one title and
  three chapters holds the lines marked with its name, and
- libbluray 1.4.0, whose HDMV trace prints a name for each command it runs.
"""

from __future__ import annotations

import pytest

from tests.fixtures.authoring import hdmv


@pytest.mark.parametrize(
    ("command", "raw", "name"),
    [
        (hdmv.cmd_jump_object(2), "21800000 00000002 00000000", "JUMP_OBJECT 2"),
        (hdmv.cmd_jump_title(1), "21810000 00000001 00000000", "JUMP_TITLE 1"),  # tsMuxeR
        (hdmv.cmd_jump_title(0), "21810000 00000000 00000000", "JUMP_TITLE 0"),  # tsMuxeR
        (hdmv.cmd_play_playlist(1), "22800000 00000001 00000000", "PLAY_PL 1"),
        (hdmv.cmd_play_playlist_at_mark(1, 2), "42c20000 00000001 00000002", "PLAY_PL_MK 1, 2"),
        (hdmv.cmd_set_register(0, 0), "50400001 00000000 00000000", "MOVE r0, 0"),  # tsMuxeR
        (hdmv.cmd_copy_register(10, 3), "50000001 0000000a 00000003", "MOVE r10, r3"),  # tsMuxeR
    ],
    ids=lambda value: value if isinstance(value, str) and "_" in value else "",
)
def test_a_command_is_the_one_a_player_knows_by_that_name(command, raw, name) -> None:
    assert command == bytes.fromhex(raw), name


@pytest.mark.parametrize(
    ("ours", "tsmuxers"),
    [
        # tsMuxeR takes the number from a register. Only the two bits that say
        # "this is the number itself" differ from ours, and they are not compared.
        (hdmv.cmd_play_playlist(0), "22000000 0000000a 00000000"),
        (hdmv.cmd_play_playlist_at_mark(0, 0), "42820000 00000000 0000000a"),
        (hdmv.cmd_jump_title(0), "21010000 0000000a 00000000"),
    ],
    ids=["play", "play-at-mark", "jump-title"],
)
def test_a_command_is_the_one_tsmuxer_writes(ours, tsmuxers) -> None:
    theirs = bytes.fromhex(tsmuxers)
    assert ours[0] == theirs[0]
    assert ours[1] & 0x0F == theirs[1] & 0x0F
    assert ours[2:4] == theirs[2:4]


def test_a_chapter_button_leaves_the_mark_and_goes_to_the_title() -> None:
    """A button may not change the playlist itself: libbluray refuses, and nothing happens."""
    assert b"".join(hdmv.button_play_title_at_mark(1, 2)) == bytes.fromhex(
        "50400001 00000000 00000002"  # MOVE r0, 2
        "21810000 00000001 00000000"  # JUMP_TITLE 1
    )


def test_a_feature_plays_from_that_mark_once_and_ends_at_the_top_menu() -> None:
    assert b"".join(hdmv.object_play_from_asked_mark(1)) == bytes.fromhex(
        "50000001 00000001 00000000"  # MOVE r1, r0
        "50400001 00000000 00000000"  # MOVE r0, 0
        "42820000 00000001 00000001"  # PLAY_PL_MK 1, r1
        "21810000 00000000 00000000"  # JUMP_TITLE 0
    )
