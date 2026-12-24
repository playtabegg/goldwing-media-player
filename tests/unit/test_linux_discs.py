"""Discs, albums and images on Linux: how they are spelled, read, opened and let go of.

udisks is played by a stand-in here, and the drive by the bytes a drive answers
with. Where a test needs the real udisks it says so, and it runs on a Linux with
a person logged in at the computer: udisks says no to everybody else.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from wti_player import litter, shelf, strings
from wti_player.engine.base import MediaTarget
from wti_player.optical import identify as identify_module
from wti_player.optical import (
    linux_ask,
    linux_audio_cd,
    linux_drives,
    linux_images,
    opened,
    win_images,
)
from wti_player.optical.identify import DiscKind, identify
from wti_player.optical.inspect import inspect_bdmv

from .test_mac_cd_text import answer, packs
from .test_win_images import an_image

LINUX = SimpleNamespace(platform="linux")

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="asks Linux itself")


# -- names ----------------------------------------------------------------------


def as_linux_shows(disc: Path, to: Path, spelled) -> Path:
    """The same disc with every name on it spelled another way."""
    for path in sorted(disc.rglob("*")):
        target = to.joinpath(*map(spelled, path.relative_to(disc).parts))
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    return to


def numbered(name: str) -> str:
    return f"{name.upper()};1" if "." in name else name.upper()


@linux_only
@pytest.mark.parametrize("spelled", [str.lower, str.upper, numbered])
class TestNames:
    """The plainest discs come up in small letters on Linux, or all in capitals."""

    def test_a_dvd(self, tmp_path, dvd_disc, spelled) -> None:
        there = identify(as_linux_shows(dvd_disc, tmp_path / "disc", spelled), label="x")
        here = identify(dvd_disc, label="x")
        assert there.kind is DiscKind.DVD_VIDEO
        assert (there.titles, there.has_menu, there.problem) == (here.titles, here.has_menu, here.problem)

    def test_a_dvds_menu(self, tmp_path, generated_dir, spelled) -> None:
        disc = generated_dir / "dvd_menu_disc"
        if not disc.is_dir():
            pytest.skip("run: python tools/make_fixtures.py")
        assert identify(as_linux_shows(disc, tmp_path / "disc", spelled)).has_menu

    def test_a_blu_ray(self, tmp_path, menu_disc, spelled) -> None:
        disc = as_linux_shows(menu_disc, tmp_path / "disc", spelled)
        there, here = identify(disc, label="x"), identify(menu_disc, label="x")
        assert there.kind is DiscKind.BLU_RAY
        assert (there.titles, there.plays, there.refuses) == (here.titles, here.plays, here.refuses)
        assert inspect_bdmv(disc).problems == inspect_bdmv(menu_disc).problems

    def test_a_lock(self, tmp_path, menu_disc, spelled) -> None:
        disc = as_linux_shows(menu_disc, tmp_path / "disc", spelled)
        lock = disc / spelled("AACS")
        lock.mkdir()
        (lock / spelled("MKB_RO.inf")).write_bytes(b"\0")
        assert identify(disc).protection == "aacs"
        # And when the folder inside the disc is the one that was picked.
        assert identify(disc / spelled("BDMV")).protection == "aacs"

    def test_a_game_of_ours(self, tmp_path, game_disc, spelled) -> None:
        disc = as_linux_shows(game_disc, tmp_path / "disc", spelled)
        there, here = identify(disc), identify(game_disc)
        assert there.kind is DiscKind.GAME_DISC
        assert there.ours
        assert there.display_name == here.display_name or there.meta is None
        assert shelf.menu_executable(disc) is not None


def test_a_number_is_not_part_of_a_name(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(litter, "sys", LINUX)
    (tmp_path / "VIDEO_TS").mkdir()
    (tmp_path / "VIDEO_TS" / "VTS_01_1.VOB;1").write_bytes(b"")
    (tmp_path / "VIDEO_TS" / "README.;1").write_bytes(b"")
    assert litter.spelled(tmp_path, "video_ts", "vts_01_1.vob").name == "VTS_01_1.VOB;1"
    assert litter.spelled(tmp_path, "VIDEO_TS", "readme").name == "README.;1"
    assert [path.name for path in litter.matching(tmp_path / "VIDEO_TS", "*.vob")] == ["VTS_01_1.VOB;1"]


@pytest.mark.parametrize("system", ["win32", "darwin"])
def test_windows_and_a_mac_are_given_the_name_that_was_asked_for(tmp_path, monkeypatch, system) -> None:
    monkeypatch.setattr(litter, "sys", SimpleNamespace(platform=system))
    (tmp_path / "bdmv;1").mkdir()
    assert litter.spelled(tmp_path, "BDMV") == tmp_path / "BDMV"


def test_being_refused_is_not_called_a_dirty_disc(monkeypatch) -> None:
    monkeypatch.setattr(identify_module, "sys", LINUX)
    assert identify_module._read_failure_text(PermissionError(13, "")) == strings.LINUX_NOT_ALLOWED
    assert "scratched" in identify_module._read_failure_text(OSError(5, ""))


@linux_only
def test_a_folder_of_somebody_elses(tmp_path, dvd_disc) -> None:
    if os.geteuid() == 0:
        pytest.skip("root may look everywhere")
    disc = tmp_path / "theirs" / "disc"
    shutil.copytree(dvd_disc, disc)
    for closed in (disc / "VIDEO_TS", disc.parent):
        closed.chmod(0)
        try:
            found = identify(disc)
        finally:
            closed.chmod(0o700)
        assert (found.kind, found.problem) == (DiscKind.UNREADABLE, strings.LINUX_NOT_ALLOWED)


@linux_only
@pytest.mark.parametrize("closed", [".", "menu"])
def test_a_folder_of_somebody_elses_does_not_empty_the_shelf(tmp_path, closed) -> None:
    if os.geteuid() == 0:
        pytest.skip("root may look everywhere")
    for name in ("Good", "Theirs"):
        (tmp_path / name / "menu").mkdir(parents=True)
        (tmp_path / name / "menu" / ".wti_meta.json").write_text(
            json.dumps({"schema": 1, "title": name, "kind": "movie"})
        )
    theirs = tmp_path / "Theirs" / closed
    theirs.chmod(0)
    try:
        assert [entry.title for entry in shelf.scan([tmp_path / "Good", tmp_path / "Theirs"])] == ["Good"]
    finally:
        theirs.chmod(0o700)


def test_a_name_in_a_closed_folder_is_the_name_that_was_asked_for(tmp_path, monkeypatch) -> None:
    def closed(_path: Path) -> bool:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(litter, "sys", LINUX)
    monkeypatch.setattr(Path, "exists", closed)
    assert litter.spelled(tmp_path, "BDMV", "index.bdmv") == tmp_path / "BDMV" / "index.bdmv"


@linux_only
def test_an_image_of_somebody_elses(tmp_path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root may look everywhere")
    (tmp_path / "theirs").mkdir()
    image = an_image(tmp_path / "theirs" / "film.iso", b"\x09VIDEO_TS")
    for closed in (image, image.parent):
        closed.chmod(0)
        try:
            found = linux_images.identify_anything(image)
        finally:
            closed.chmod(0o700)
        assert (found.kind, found.problem) == (DiscKind.UNREADABLE, strings.LINUX_NOT_ALLOWED)
        assert not found.playable


# -- albums ---------------------------------------------------------------------


def toc(*marks: tuple[int, int, bool]) -> bytes:
    """READ TOC's answer: number, first block and is-it-data for each track and the end."""
    body = b"".join(
        bytes([0, 0x14 if data else 0x10, number, 0]) + start.to_bytes(4, "big")
        for number, start, data in marks
    )
    numbers = [number for number, _start, _data in marks if number != 0xAA]
    return (len(body) + 2).to_bytes(2, "big") + bytes([numbers[0], numbers[-1]]) + body


ALBUM = toc((1, 0, False), (2, 15000, False), (3, 33000, False), (0xAA, 45000, False))


class TestTheTableOfContents:
    def test_lengths(self) -> None:
        table = linux_audio_cd.understand_table(ALBUM)
        assert table is not None
        assert table.is_an_album
        assert [track.duration_ms for track in table.music] == [200_000, 240_000, 160_000]

    def test_extras_for_a_computer_are_no_track(self) -> None:
        # The files are a second session, and the last song ends well before it.
        sessions = bytes([0, 10, 1, 2, 0, 0x14, 3, 0]) + (44400).to_bytes(4, "big")
        table = linux_audio_cd.understand_table(
            toc((1, 0, False), (2, 15000, False), (3, 44400, True), (0xAA, 60000, False)), sessions
        )
        assert table is not None
        assert table.is_an_album
        assert [track.number for track in table.music] == [1, 2]
        assert table.music[1].duration_ms == (44400 - 11400 - 15000) * 1000 // 75

    def test_a_game_with_its_music_behind_it_is_a_game(self) -> None:
        table = linux_audio_cd.understand_table(
            toc((1, 0, True), (2, 15000, False), (0xAA, 30000, False))
        )
        assert table is not None
        assert not table.is_an_album

    def test_what_a_real_drive_says_of_a_disc_of_files(self) -> None:
        # VirtualBox's drive, asked on Ubuntu 24.04.
        said = bytes.fromhex("001201010014010000000000" "0014aa00000000b2")
        table = linux_audio_cd.understand_table(said)
        assert table is not None
        assert not table.is_an_album

    def test_what_a_real_drive_says_of_an_album(self) -> None:
        # The same drive with a disc of 6, 8 and 5 seconds in it.
        said = bytes.fromhex(
            "00220103" "0010010000000000" "00100200000001c2" "001003000000041a" "0014aa0000000591"
        )
        table = linux_audio_cd.understand_table(said, bytes.fromhex("000a01010010010000000000"))
        assert table is not None
        assert table.is_an_album
        assert [track.duration_ms for track in table.music] == [6000, 8000, 5000]

    @pytest.mark.parametrize("said", [b"", b"\0\x02\1\1", ALBUM[:12], b"\xff" * 40])
    def test_an_answer_that_makes_no_sense(self, said: bytes) -> None:
        assert linux_audio_cd.understand_table(said) is None


class TestAnAlbum:
    @pytest.fixture
    def drive(self, monkeypatch):
        """A drive with an album in it, on any computer."""
        parts = {linux_ask.TRACKS: ALBUM, linux_ask.SESSIONS: b""}

        def table_of_contents(_device: str, part: int) -> bytes:
            if part not in parts:
                raise OSError(5, "the drive said no")
            return parts[part]

        monkeypatch.setattr(linux_ask, "table_of_contents", table_of_contents)
        monkeypatch.setattr(identify_module, "sys", LINUX)
        monkeypatch.setattr(linux_drives, "drive_of", lambda path: path.as_posix())
        return parts

    def test_one_with_names(self, drive) -> None:
        titles = packs(0x80, ["Harbour Lights", "One", "Two", "Three"], first=0)
        drive[linux_ask.CD_TEXT] = answer(*titles, *packs(0x81, ["Ana Ruiz"], first=len(titles)))
        disc = identify("/dev/sr0", label="Audio CD")
        assert (disc.kind, disc.album, disc.artist) == (DiscKind.AUDIO_CD, "Harbour Lights", "Ana Ruiz")
        assert [title.name for title in disc.titles] == ["One", "Two", "Three"]

    def test_one_without_opens_all_the_same(self, drive) -> None:
        disc = identify("/dev/sr0")
        assert (disc.label, disc.album) == ("Audio CD", "")
        assert [(t.name, t.duration_ms) for t in disc.titles] == [
            ("Track 1", 200_000), ("Track 2", 240_000), ("Track 3", 160_000),
        ]
        assert disc.playable

    def test_the_engine_is_given_the_drive_and_the_track(self) -> None:
        target = MediaTarget.audio_cd("/dev/sr0", track=1)
        assert (target.mrl, target.options) == ("cdda:///dev/sr0", (":cdda-track=2",))

    def test_the_window_shows_what_the_drive_said_and_asks_no_more(self, drive, qapp) -> None:
        from .test_mac_discs import a_window

        window, engine = a_window()
        engine.audio_cd_info = lambda *_asked: pytest.fail("the drive has been asked already")
        window.open_path(Path("/dev/sr0"))
        assert window.stack.currentWidget() is window.audio_cd
        assert engine.opened[-1].options == (":cdda-track=1",)
        window.close()


# -- images ---------------------------------------------------------------------


class StandIn:
    """udisks, putting each image somewhere. The disc on it is a folder of ours."""

    def __init__(self, discs: dict[Path, Path]) -> None:
        self.discs = discs
        self.open: dict[int, Path] = {}
        self.let_go_of: list[int] = []
        self.why: type[Exception] | None = None

    def attach(self, image: Path):
        if image not in self.discs:
            self.why = self.why or linux_ask.WouldNot
            return None
        number = len(self.open) + len(self.let_go_of)
        self.open[number] = self.discs[image]
        return number, f"loop{number}"

    def volume_in(self, name: str) -> Path | None:
        return self.open.get(int(name[4:]))

    def label(self, _root: Path) -> str:
        return "ITS_NAME"

    def let_go(self, number: int) -> None:
        del self.open[number]
        self.let_go_of.append(number)


def images(system: StandIn) -> linux_images.LinuxImages:
    return linux_images.LinuxImages(system, aside=lambda work: work())


class TestImages:
    def test_a_dvd_is_the_disc_it_is(self, tmp_path, dvd_disc) -> None:
        image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
        disc = images(StandIn({image: dvd_disc})).identify(image)
        assert (disc.kind, disc.root, disc.image, disc.label) == (
            DiscKind.DVD_VIDEO, dvd_disc, image, "ITS_NAME",
        )
        assert disc.titles

    def test_the_engine_gets_the_blu_ray_that_was_looked_at(self, tmp_path, feature_disc) -> None:
        image = an_image(tmp_path / "film.iso", b"\x08BDMV")
        disc = images(StandIn({image: feature_disc})).identify(image)
        assert (disc.root, disc.refuses) == (feature_disc, False)

    def test_a_locked_one_is_refused(self, tmp_path, feature_disc) -> None:
        locked = tmp_path / "disc"
        shutil.copytree(feature_disc, locked)
        (locked / "AACS").mkdir()
        (locked / "AACS" / "MKB_RO.inf").write_bytes(b"\0")
        image = an_image(tmp_path / "film.iso", b"\x08BDMV")
        disc = images(StandIn({image: locked})).identify(image)
        assert (disc.protection, disc.refuses, disc.playable) == ("aacs", True, False)

    def test_a_game_shows_its_files(self, tmp_path, game_disc) -> None:
        image = an_image(tmp_path / "game.iso", b"AUTORUN.INF")
        disc = images(StandIn({image: game_disc})).identify(image)
        assert (disc.kind, disc.root) == (DiscKind.GAME_DISC, game_disc)
        assert disc.file_count

    def test_leaving_lets_it_go_and_a_folder_on_it_keeps_it(self, tmp_path, dvd_disc) -> None:
        image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
        system = StandIn({image: dvd_disc})
        held = images(system)
        disc = held.identify(image)
        held.keep_only(disc.root, disc.image)
        held.keep_only(None, disc.root / "VIDEO_TS")
        assert system.let_go_of == []
        held.keep_only(None)
        assert system.let_go_of == [0]

    def test_one_built_again_under_the_same_name_is_the_new_one(self, tmp_path, dvd_disc) -> None:
        image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
        system = StandIn({image: dvd_disc})
        held = images(system)
        held.identify(image)
        held.identify(image)
        assert len(system.open) == 1
        an_image(image, b"\x09VIDEO_TS", b"and more")
        held.identify(image)
        assert len(system.open) == 2


class TestAnImageThatWillNotOpen:
    @pytest.mark.parametrize(("why", "said"), [
        (linux_ask.NoUdisks, strings.LINUX_NO_UDISKS),
        (linux_ask.NotAllowed, strings.LINUX_NO_IMAGES_FOR_YOU),
        (linux_ask.WouldNot, strings.IMAGE_DID_NOT_OPEN),
    ])
    @pytest.mark.parametrize("name", ["film.iso", "film.img"])
    def test_a_dvd_says_why(self, tmp_path, why, said, name) -> None:
        system = StandIn({})
        system.why = why
        disc = images(system).identify(an_image(tmp_path / name, b"\x09VIDEO_TS"))
        assert (disc.problem, disc.refuses, disc.playable) == (said, True, False)

    def test_a_blu_ray_goes_to_the_engine_only_when_it_names_no_lock(self, tmp_path) -> None:
        held = images(StandIn({}))
        clear = held.identify(an_image(tmp_path / "a.iso", b"\x04BDMV"))
        assert (clear.kind, clear.refuses, clear.playable) == (DiscKind.BLU_RAY, False, True)
        locked = held.identify(an_image(tmp_path / "b.iso", b"\x04BDMV", b"\x04AACS"))
        assert (locked.protection, locked.refuses) == ("aacs", True)
        nobody_knows = held.identify(an_image(tmp_path / "c.iso", b"INDEX.BDMV"))
        assert (nobody_knows.refuses, nobody_knows.playable) == (True, False)

    def test_a_game_still_says_what_it_is(self, tmp_path) -> None:
        disc = images(StandIn({})).identify(an_image(tmp_path / "game.iso", b"AUTORUN.INF"))
        assert (disc.kind, disc.refuses) == (DiscKind.GAME_DISC, False)


def test_a_packed_goldwing_does_not_lend_udisks_its_libraries(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_Goldwing/lib")
    assert "LD_LIBRARY_PATH" not in linux_ask.plain_environment()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/theirs")
    assert linux_ask.plain_environment()["LD_LIBRARY_PATH"] == "/opt/theirs"


@pytest.mark.parametrize(("system", "module"), [("linux", linux_images), ("win32", win_images)])
def test_who_opens_images(monkeypatch, system: str, module) -> None:
    monkeypatch.setattr(opened, "sys", SimpleNamespace(platform=system))
    assert opened.here() is module


def _loops(image: Path) -> int:
    said = subprocess.run(["losetup", "-j", str(image)], capture_output=True, check=False)
    return len(said.stdout.splitlines())


def _within(seconds: float, true) -> bool:
    until = time.monotonic() + seconds
    while not true():
        if time.monotonic() > until:
            return False
        time.sleep(0.1)
    return True


@linux_only
class TestUdisksItself:
    @pytest.fixture
    def image(self, tmp_path, generated_dir) -> Path:
        source = generated_dir / "dvd_menu_disc.iso"
        if not source.is_file():
            pytest.skip("run: python tools/make_fixtures.py")
        try:
            linux_ask.udisks("loop-setup", "-r", "-f", str(tmp_path / "nothing.iso"))
        except linux_ask.NoUdisks:
            pytest.skip("no udisks here")
        except linux_ask.WouldNot:
            pass
        image = tmp_path / "film.iso"
        shutil.copyfile(source, image)
        return image

    def test_a_real_image_opens_and_leaves_nothing_behind(self, image) -> None:
        held = linux_images.LinuxImages()
        disc = held.identify(image)
        if disc.problem == strings.LINUX_NO_IMAGES_FOR_YOU:
            pytest.skip("udisks opens images for the person at the computer only")
        assert disc.kind is DiscKind.DVD_VIDEO
        assert disc.titles
        assert disc.root.is_mount()
        held.keep_only(disc.root, image)
        started = time.monotonic()
        held.keep_only(None)
        assert time.monotonic() - started < 0.2
        assert _within(10, lambda: _loops(image) == 0)

    def test_nor_does_a_goldwing_that_is_cut_off(self, image) -> None:
        code = (
            "import os, sys; from pathlib import Path; from wti_player.optical import linux_images\n"
            "disc = linux_images.shared().identify(Path(sys.argv[1])); print(disc.problem or disc.root, flush=True)\n"
            "os.kill(os.getpid(), 9)"
        )
        said = subprocess.run(
            [sys.executable, "-c", code, str(image)], capture_output=True, check=False,
            cwd=Path(__file__).parents[2],
        )
        if strings.LINUX_NO_IMAGES_FOR_YOU in said.stdout.decode():
            pytest.skip("udisks opens images for the person at the computer only")
        assert said.returncode == -9
        assert Path(said.stdout.decode().strip()).name
        assert _within(10, lambda: _loops(image) == 0)

    def test_nor_one_that_is_cut_off_before_it_has_the_device(self, image, tmp_path) -> None:
        # The real udisksctl, and an answer that is slow to come back.
        slow = tmp_path / "bin"
        slow.mkdir()
        (slow / "udisksctl").write_text(
            f'#!/bin/sh\n"{shutil.which("udisksctl")}" "$@"\ncode=$?\n'
            '[ "$1" = loop-setup ] && sleep 2\nexit $code\n'
        )
        (slow / "udisksctl").chmod(0o755)
        code = (
            "import sys; from pathlib import Path; from wti_player.optical import linux_images\n"
            "print(linux_images.shared().identify(Path(sys.argv[1])).problem, flush=True)"
        )
        goldwing = subprocess.Popen(
            [sys.executable, "-c", code, str(image)], stdout=subprocess.PIPE, cwd=Path(__file__).parents[2],
            env=dict(os.environ, PATH=f"{slow}:{os.environ['PATH']}"),
        )
        opened_in_time = _within(20, lambda: _loops(image) or goldwing.poll() is not None)
        goldwing.kill()
        said = goldwing.communicate()[0].decode()
        if strings.LINUX_NO_IMAGES_FOR_YOU in said:
            pytest.skip("udisks opens images for the person at the computer only")
        assert opened_in_time
        assert said == ""
        assert _within(30, lambda: _loops(image) == 0)  # udisks can be slow on a busy computer
