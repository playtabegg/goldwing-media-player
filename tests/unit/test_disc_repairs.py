"""Reading a disc: what is locked, what is on its way out, and what a copy keeps.

A DVD here is written on the spot, sector by sector, so the bits that say a
film is scrambled can be set without a scrambled film. The two tests that open
a real disc image need a Mac and say so.
"""

from __future__ import annotations

import io
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fixtures.authoring import videots
from wti_player import repairs
from wti_player.formats import dvd_nav
from wti_player.optical import identify as identify_module
from wti_player.optical import mac_drives, mac_game, mac_images
from wti_player.optical.identify import DiscKind, identify
from wti_player.optical.mac_drives import DriveEntry, MacScanner, Mount, best_mount

mac_only = pytest.mark.skipif(
    sys.platform != "darwin", reason="the mark on a download is macOS's own"
)

SECTOR = dvd_nav.SECTOR


@pytest.fixture(params=[True, False], ids=["repaired", "as it was"])
def repaired(request, monkeypatch) -> bool:
    monkeypatch.setattr(repairs, "ON", request.param)
    return request.param


@pytest.fixture
def repairs_on(monkeypatch) -> None:
    monkeypatch.setattr(repairs, "ON", True)


# -- a locked DVD ---------------------------------------------------------------


def packet(stream: int, *, scrambled: int = 0, stuffing: int = 0, before: bytes = b"") -> bytes:
    """One sector of a DVD's video: a pack header, then a packet of ``stream``."""
    head = b"\x00\x00\x01\xba\x44" + b"\x00" * 8 + bytes([0xF8 | stuffing]) + b"\xff" * stuffing
    head += before
    room = SECTOR - len(head) - 6
    body = bytes([0x80 | scrambled << 4, 0x80, 0x05]) + b"\x21" * (room - 3)
    return head + b"\x00\x00\x01" + bytes([stream]) + room.to_bytes(2, "big") + body


def nav() -> bytes:
    """A navigation sector, whose bytes happen to look like the bits being set."""
    head = b"\x00\x00\x01\xba\x44" + b"\x00" * 8 + b"\xf8"
    return head + b"\x00\x00\x01\xbf" + (SECTOR - 20).to_bytes(2, "big") + b"\xb0" * (SECTOR - 20)


CLEAR = nav() + packet(0xE0) + packet(0xBD) + packet(0xE0)
LOCKED = nav() + packet(0xE0, scrambled=1) + packet(0xBD) + packet(0xE0, scrambled=3)


def dvd(root: Path, *files: bytes) -> Path:
    """A disc of one film, in these files of video."""
    first = root.parent / "film.vob"
    root.mkdir(parents=True)
    first.write_bytes(files[0])
    title = videots.TitleSpec(cells=(videots.CellSpec(60_000, 0, len(files[0]) // SECTOR - 1),))
    videots.write_video_ts(root, first, title=title)
    for number, video in enumerate(files[1:], 2):
        (root / "VIDEO_TS" / f"VTS_01_{number}.VOB").write_bytes(video)
    return root


class TestTheMarkInTheVideo:
    @pytest.mark.parametrize("stream", [0xE0, 0xC0, 0xBD])
    @pytest.mark.parametrize("scrambled", [1, 2, 3])
    def test_picture_sound_and_subtitles_can_each_say_so(self, stream: int, scrambled: int) -> None:
        assert dvd_nav.is_scrambled(packet(stream, scrambled=scrambled))
        assert not dvd_nav.is_scrambled(packet(stream))

    def test_what_comes_before_the_packet_is_stepped_over(self) -> None:
        system = b"\x00\x00\x01\xbb\x00\x06" + b"\xff" * 6
        assert dvd_nav.is_scrambled(packet(0xE0, scrambled=1, stuffing=5, before=system))
        assert not dvd_nav.is_scrambled(packet(0xE0, stuffing=5, before=system))

    def test_anything_that_is_not_a_packet_of_video_never_does(self) -> None:
        assert not dvd_nav.is_scrambled(nav())
        assert not dvd_nav.is_scrambled(b"\xff" * SECTOR)
        assert not dvd_nav.is_scrambled(b"")
        assert not dvd_nav.is_scrambled(packet(0xE0, scrambled=1)[:-1])
        # The older kind of packet has no such bits, and other things there.
        old = bytearray(packet(0xE0, scrambled=3))
        old[4] = 0x21
        assert not dvd_nav.is_scrambled(bytes(old))


class TestALockedDvd:
    def test_it_is_known_before_anything_plays(self, tmp_path: Path, repaired: bool) -> None:
        read = identify(dvd(tmp_path / "disc", LOCKED * 50), label="A_FILM")
        assert (read.kind, read.label) == (DiscKind.DVD_VIDEO, "A_FILM")
        if repaired:
            assert (read.protection, read.refuses, read.problem) == ("css", True, "")
            assert read.is_encrypted
            assert not read.playable
        else:
            assert (read.protection, read.refuses, read.problem) == ("", False, "")
            assert len(read.titles) == 1

    def test_the_folder_inside_the_disc_says_the_same(self, tmp_path: Path, repairs_on) -> None:
        assert identify(dvd(tmp_path / "disc", LOCKED * 50) / "VIDEO_TS").protection == "css"

    def test_a_film_that_starts_in_the_clear_is_still_caught(
        self, tmp_path: Path, repairs_on
    ) -> None:
        # A logo first, and the lock only in the last of three files.
        disc = dvd(tmp_path / "disc", CLEAR * 100, CLEAR * 100, LOCKED * 100)
        assert identify(disc).protection == "css"

    def test_one_that_is_only_locked_near_its_start_is_caught(
        self, tmp_path: Path, repairs_on
    ) -> None:
        disc = dvd(tmp_path / "disc", CLEAR * 10 + LOCKED * 60 + CLEAR * 330)
        assert identify(disc).protection == "css"

    def test_an_image_is_asked_without_being_opened(self, tmp_path: Path, repaired: bool) -> None:
        for name, video, locked in (("a", LOCKED, "css"), ("b", CLEAR, "")):
            image = tmp_path / f"{name}.iso"
            image.write_bytes(b"VIDEO_TS".ljust(20 * SECTOR, b"\x00") + video * 200)
            read = identify(image)
            assert read.kind is DiscKind.DVD_VIDEO
            assert read.protection == (locked if repaired else "")

    def test_a_disc_nobody_locked_is_never_called_locked(
        self, tmp_path: Path, repairs_on, dvd_disc: Path, generated_dir: Path
    ) -> None:
        read = identify(dvd(tmp_path / "disc", CLEAR * 200))
        assert (read.protection, read.refuses, len(read.titles)) == ("", False, 1)
        for disc in (dvd_disc, generated_dir / "dvd_menu_disc"):
            if disc.is_dir():
                assert identify(disc).protection == ""
                # Every sector, and not only the ones a disc is judged by.
                for vob in (disc / "VIDEO_TS").glob("*.VOB"):
                    video = vob.read_bytes()
                    assert not any(
                        dvd_nav.is_scrambled(video[at : at + SECTOR])
                        for at in range(0, len(video), SECTOR)
                    )

    def test_the_drive_is_asked_for_a_handful_of_short_reads(
        self, tmp_path: Path, repairs_on, monkeypatch
    ) -> None:
        clear, locked = dvd(tmp_path / "a" / "disc", CLEAR * 2000), dvd(tmp_path / "b" / "disc", LOCKED * 2000)
        reads = watch_the_film(monkeypatch)
        identify(clear)
        assert 3 <= len(reads) <= 8
        assert sum(size for _at, size in reads) <= 256 * 1024
        # And one is enough to know a locked film by.
        reads.clear()
        identify(locked)
        assert len(reads) == 1


def watch_the_film(monkeypatch, *, bad=lambda at: False, slow=lambda: None) -> list[tuple[int, int]]:
    """Every read of the film itself, and a drive that cannot do some of them."""
    reads: list[tuple[int, int]] = []
    whole = Path.open

    class Film(io.FileIO):
        def read(self, size: int = -1) -> bytes:
            at = self.tell()
            reads.append((at, size))
            slow()
            if bad(at):
                raise OSError(5, "Input/output error")
            return super().read(size)

    def opened(path: Path, mode: str = "r", *args, **kwargs):
        # Unbuffered, or more is asked of the drive than was meant.
        if path.name == "VTS_01_1.VOB" and kwargs.get("buffering") == 0:
            return Film(path, "r")
        return whole(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    return reads


class TestAScratchedDvd:
    def test_it_is_not_a_locked_one(self, tmp_path: Path, repairs_on, monkeypatch) -> None:
        disc = dvd(tmp_path / "disc", CLEAR * 200)
        whole = identify(disc)
        reads = watch_the_film(monkeypatch, bad=lambda at: True)
        assert identify(disc) == whole
        assert len(reads) > 1

    def test_a_locked_one_with_a_scratch_is_still_locked(
        self, tmp_path: Path, repairs_on, monkeypatch
    ) -> None:
        disc = dvd(tmp_path / "disc", LOCKED * 200)
        middle = 200 * len(LOCKED) // 2
        reads = watch_the_film(monkeypatch, bad=lambda at: at == middle)
        assert identify(disc).protection == "css"
        assert len(reads) == 2

    def test_a_drive_that_struggles_is_not_asked_again(
        self, tmp_path: Path, repairs_on, monkeypatch
    ) -> None:
        now = [100.0]

        class Clock:
            @staticmethod
            def monotonic() -> float:
                return now[0]

        def twenty_seconds() -> None:
            now[0] += 20

        disc = dvd(tmp_path / "disc", CLEAR * 200)
        monkeypatch.setattr(identify_module, "time", Clock)
        reads = watch_the_film(monkeypatch, bad=lambda at: True, slow=twenty_seconds)
        assert identify(disc).protection == ""
        assert len(reads) == 1


# -- the folder inside a Blu-ray --------------------------------------------------


class TestTheBdmvFolderItself:
    def test_it_is_read_as_the_disc_it_is_in(self, feature_disc: Path, repaired: bool) -> None:
        whole, chosen = identify(feature_disc), identify(feature_disc / "BDMV")
        assert chosen.kind is DiscKind.BLU_RAY
        assert chosen.titles == whole.titles
        assert chosen.root == (feature_disc if repaired else feature_disc / "BDMV")

    def test_a_locked_one_is_seen_to_be_locked(
        self, feature_disc: Path, tmp_path: Path, repaired: bool
    ) -> None:
        disc = tmp_path / "A FILM"
        shutil.copytree(feature_disc, disc)
        (disc / "AACS").mkdir()
        (disc / "AACS" / "Unit_Key_RO.inf").write_bytes(b"\x00" * 64)
        read = identify(disc / "BDMV")
        assert (read.protection, read.refuses) == (("aacs", True) if repaired else ("", False))

    def test_a_folder_of_another_name_is_still_its_own_root(
        self, feature_disc: Path, tmp_path: Path, repairs_on
    ) -> None:
        loose = tmp_path / "my menu"
        shutil.copytree(feature_disc / "BDMV", loose)
        assert identify(loose).root == loose


# -- a Mac's disc drives ------------------------------------------------------------


class TestADiscOnItsWayOut:
    def test_a_disc_that_was_read_is_never_called_unreadable(self) -> None:
        now, disc = [100.0], ["disk4"]
        here = [Mount("/dev/disk4", "/Volumes/FOXTAIL", "udf")]
        scanner = MacScanner(
            drives=lambda: [DriveEntry("drive-1", "HL-DT-ST", disc[0])],
            mounts=lambda: list(here),
            look=lambda _folder: ("BDMV",),
            clock=lambda: now[0],
            sleep=lambda _seconds: None,
        )
        assert scanner.scan()[0].has_media
        mounted = here.copy()
        # An hour later Eject is pressed: the folder goes, and then the disc.
        now[0] += 3600
        here.clear()
        (drive,) = scanner.scan()
        assert (drive.has_media, drive.unreadable, drive.settling, drive.leaving) == (
            False, False, False, True,
        )
        assert drive.describe() == "HL-DT-ST · the disc has been let go"
        # The tray stayed shut. That does not make it a bad disc.
        now[0] += 3600
        assert not scanner.scan()[0].unreadable
        here[:] = mounted
        assert scanner.scan()[0].has_media
        here.clear()
        disc[0] = ""
        assert scanner.scan()[0].describe() == "HL-DT-ST · empty"
        # The next disc has its own half minute, even under the same name.
        disc[0] = "disk4"
        assert scanner.scan()[0].settling
        now[0] += mac_drives.SPIN_UP_SECONDS + 1
        assert scanner.scan()[0].unreadable


class TestADiscWithFilesAndMusic:
    def volumes(self, tmp_path: Path, *sessions: list[bool]) -> tuple[Mount, Mount]:
        """The two folders a Mac makes of one, by which of its tracks are files."""
        files, music = tmp_path / "GAME", tmp_path / "Audio CD"
        files.mkdir()
        music.mkdir()
        (files / "autorun.inf").write_text("[autorun]\n", encoding="ascii")
        (files / "SETUP.EXE").write_bytes(b"MZ")
        table, number = [], 0
        for session, tracks in enumerate(sessions, 1):
            array = []
            for data in tracks:
                number += 1
                array.append({"Point": number, "Start Block": number * 20_000, "Data": data})
            table.append(
                {"Session Number": session, "Track Array": array,
                 "Leadout Block": (number + 1) * 20_000}
            )
        (music / ".TOC.plist").write_bytes(plistlib.dumps({"Sessions": table}))
        return Mount("/dev/disk4s1", str(files), "cd9660"), Mount("/dev/disk4", str(music), "cddafs")

    def test_a_game_with_its_music_behind_it_opens_as_the_game(self, tmp_path: Path) -> None:
        files, music = self.volumes(tmp_path, [True, False, False])
        assert best_mount([music, files]) is files
        assert best_mount([files, music]) is files
        assert identify(files.folder).kind is DiscKind.GAME_DISC

    def test_an_album_with_files_behind_it_opens_as_the_album(self, tmp_path: Path) -> None:
        files, music = self.volumes(tmp_path, [False, False], [True])
        assert best_mount([music, files]) is music
        assert best_mount([files, music]) is music

    def test_files_the_mac_did_not_mount_leave_the_music(self, tmp_path: Path) -> None:
        _files, music = self.volumes(tmp_path, [True, False])
        assert best_mount([music]) is music

    @pytest.mark.parametrize("table", [b"", b"not a plist", plistlib.dumps({"Sessions": []})])
    def test_a_table_that_makes_no_sense_changes_nothing(self, tmp_path: Path, table: bytes) -> None:
        files, music = self.volumes(tmp_path, [True, False])
        Path(music.folder, ".TOC.plist").write_bytes(table)
        assert best_mount([files, music]) is music


# -- a game copied off a disc ----------------------------------------------------------

MARK = "com.apple.quarantine"
FROM_THE_INTERNET = "0083;66000000;Safari;11111111-2222-3333-4444-555555555555"


def mark_of(path: Path) -> str:
    """The mark a browser leaves on a download, or "" when there is none."""
    told = subprocess.run(
        ["/usr/bin/xattr", "-p", MARK, str(path)], capture_output=True, text=True, check=False
    )
    return told.stdout.strip()


def mark(path: Path) -> None:
    subprocess.run(["/usr/bin/xattr", "-w", MARK, FROM_THE_INTERNET, str(path)], check=True)


@mac_only
class TestACopiedGameKeepsItsMark:
    def test_from_a_folder(self, tmp_path: Path) -> None:
        archive = tmp_path / "Game.zip"
        archive.write_bytes(b"game" * 1000)
        assert mark_of(mac_game.copy_off_the_disc(archive, tmp_path / "plain")) == ""
        mark(archive)
        copied = mac_game.copy_off_the_disc(archive, tmp_path / "marked")
        assert mark_of(copied).endswith(FROM_THE_INTERNET.rpartition(";")[2])
        assert copied.read_bytes() == archive.read_bytes()

    def test_from_an_image_that_was_downloaded(self, tmp_path: Path) -> None:
        # The mark is on the image. No file in it shows one, and the Mac still
        # holds every one of them to it.
        disc = tmp_path / "disc"
        (disc / "Mac").mkdir(parents=True)
        (disc / "Mac" / "Game.zip").write_bytes(b"game" * 1000)
        image = tmp_path / "game.iso"
        subprocess.run(
            ["/usr/bin/hdiutil", "makehybrid", "-quiet", "-udf", "-iso", "-joliet",
             "-default-volume-name", "GAME", "-o", str(image), str(disc)],
            check=True, capture_output=True,
        )
        mark(image)
        held = mac_images.MacImages(tmp_path / "images")
        root = held.open(image)
        assert root is not None
        try:
            game = mac_game.find(root)
            assert game is not None
            assert mark_of(game.path) == ""
            copied = mac_game.copy_off_the_disc(game.path, tmp_path / "Downloads")
        finally:
            subprocess.run(["/usr/bin/hdiutil", "detach", str(root)], check=False, capture_output=True)
        assert mark_of(copied).endswith(FROM_THE_INTERNET.rpartition(";")[2])

    def test_one_that_cannot_be_marked_is_not_kept(self, tmp_path: Path, monkeypatch) -> None:
        archive = tmp_path / "Game.zip"
        archive.write_bytes(b"game")

        # The system's own refusal, had by asking about a file that is not there.
        keep = mac_game._keep_the_marks
        monkeypatch.setattr(
            mac_game, "_keep_the_marks", lambda source, copy: keep(source, tmp_path / "no" / copy.name)
        )
        with pytest.raises(OSError):
            mac_game.copy_off_the_disc(archive, tmp_path / "Downloads")
        assert list((tmp_path / "Downloads").iterdir()) == []
