"""Disc images on Windows, opened by Windows as the discs they are."""

from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

from wti_player import repairs, strings
from wti_player.engine.base import MediaTarget
from wti_player.optical import opened, win_images
from wti_player.optical.identify import DiscKind
from wti_player.optical.image import names_a_lock
from wti_player.optical.win_images import WinImages as _WinImages

SECTOR = 2048


def WinImages(*args, **more) -> _WinImages:
    """With nothing put aside, so a test sees at once what was let go."""
    return _WinImages(*args, aside=lambda work: work(), **more)


class StandIn:
    """Windows, putting each image in a drive. The disc in it is a folder of ours."""

    def __init__(self, discs: dict[Path, Path]) -> None:
        self.discs = discs
        self.in_drives: dict[int, Path] = {}
        self.let_go_of: list[int] = []

    def attach(self, image: Path):
        if image not in self.discs:
            return None
        handle = len(self.in_drives) + len(self.let_go_of) + 1
        self.in_drives[handle] = self.discs[image]
        return handle, f"CDROM{handle}"

    def volume_in(self, drive: str) -> Path | None:
        return self.in_drives.get(int(drive[5:]))

    def let_go(self, handle: int) -> None:
        del self.in_drives[handle]
        self.let_go_of.append(handle)


def an_image(path: Path, *names: bytes) -> Path:
    """The start of an image that says what is on it, and nothing else."""
    path.write_bytes(b"\0" * SECTOR * 20 + b"\0".join(names) + b"\0" * SECTOR)
    return path.resolve()


@pytest.fixture
def dvd(tmp_path, dvd_disc) -> tuple[Path, WinImages, StandIn]:
    image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
    windows = StandIn({image: dvd_disc})
    return image, WinImages(windows), windows


class TestAFilm:
    def test_a_dvd_is_the_disc_it_is(self, dvd, dvd_disc) -> None:
        image, images, windows = dvd
        read = images.identify(image)
        assert read.kind is DiscKind.DVD_VIDEO and read.titles and not read.refuses
        assert (read.root, read.image, read.label) == (dvd_disc, image, "film")
        assert windows.in_drives, "the page is about to play from it"

    def test_a_locked_blu_ray_is_refused_before_the_engine_sees_it(self, tmp_path, feature_disc) -> None:
        disc = tmp_path / "locked"
        shutil.copytree(feature_disc, disc)
        (disc / "AACS").mkdir()
        (disc / "AACS" / "Unit_Key_RO.inf").write_bytes(b"\0" * 16)
        image = an_image(tmp_path / "locked.iso", b"BDMV")
        read = WinImages(StandIn({image: disc})).identify(image)
        assert (read.protection, read.refuses, read.playable) == ("aacs", True, False)

    def test_an_open_blu_ray_goes_to_the_engine_as_the_file(self, tmp_path, feature_disc) -> None:
        image = an_image(tmp_path / "open.iso", b"BDMV")
        windows = StandIn({image: feature_disc})
        read = WinImages(windows).identify(image)
        assert (read.kind, read.root, read.image) == (DiscKind.BLU_RAY, image, None)
        assert read.playable and not windows.in_drives, "looked at, and put away again"


class TestOneWindowsWillNotOpen:
    def test_a_dvd_is_not_called_locked(self, tmp_path) -> None:
        image = an_image(tmp_path / "half.iso", b"\x09VIDEO_TS")
        read = WinImages(StandIn({})).identify(image)
        assert (read.kind, read.protection) == (DiscKind.UNREADABLE, "")
        assert read.refuses and read.problem == strings.IMAGE_DID_NOT_OPEN

    @pytest.mark.parametrize("name", [b"\x04AACS", b"\x08AACS", b"\x10\0A\0A\0C\0S"])
    def test_a_locked_blu_ray_is_refused_all_the_same(self, tmp_path, name) -> None:
        image = an_image(tmp_path / "locked.iso", b"\x08BDMV", name)
        read = WinImages(StandIn({})).identify(image)
        assert (read.protection, read.refuses) == ("aacs", True)

    def test_four_letters_in_a_film_are_no_lock(self, tmp_path) -> None:
        image = an_image(tmp_path / "open.iso", b"\x08BDMV", b"xAACSx")
        assert names_a_lock(image) is False
        read = WinImages(StandIn({})).identify(image)
        assert (read.kind, read.root, read.refuses) == (DiscKind.BLU_RAY, image, False)

    def test_a_blu_ray_nobody_can_look_into_is_not_handed_on(self, tmp_path) -> None:
        image = an_image(tmp_path / "BDMV.iso", b"BDMV as a label and no folder")
        assert names_a_lock(image) is None
        read = WinImages(StandIn({})).identify(image)
        assert (read.kind, read.refuses) == (DiscKind.UNREADABLE, True)

    @pytest.mark.parametrize("ending", [".img", ".bin", ".IMG"])
    def test_one_that_windows_refuses_by_its_name_says_so(self, tmp_path, ending) -> None:
        image = an_image(tmp_path / f"film{ending}", b"\x09VIDEO_TS")
        read = WinImages(StandIn({})).identify(image)
        assert read.problem == strings.IMAGE_NEEDS_ISO and read.refuses

    def test_nor_when_it_cannot_be_asked(self, tmp_path) -> None:
        class NoSuchThing(StandIn):
            def attach(self, image: Path):
                raise OSError("no virtdisk here")

        image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
        assert WinImages(NoSuchThing({})).identify(image).problem == strings.IMAGE_DID_NOT_OPEN

    def test_a_drive_whose_disc_never_comes_is_given_up_and_let_go(self, tmp_path) -> None:
        class Empty(StandIn):
            def volume_in(self, drive: str) -> Path | None:
                return None

        now = [0.0]
        image = an_image(tmp_path / "film.iso", b"\x09VIDEO_TS")
        windows = Empty({image: tmp_path})
        images = WinImages(windows, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        assert images.open(image) is None
        assert windows.let_go_of == [1] and now[0] >= win_images.READY_SECONDS


class TestLettingGo:
    def test_the_page_holds_one_and_the_next_disc_lets_it_go(self, dvd) -> None:
        image, images, windows = dvd
        read = images.identify(image)
        images.keep_only(read.root, image)
        assert windows.in_drives
        images.keep_only(None)
        assert not windows.in_drives

    def test_the_same_one_again_is_not_opened_twice(self, dvd) -> None:
        image, images, windows = dvd
        first = images.identify(image)
        images.keep_only(first.root, image)
        assert images.identify(image).root == first.root
        assert len(windows.in_drives) == 1
        images.put_away(first.root)
        assert windows.in_drives, "the page still has it"

    def test_a_film_in_a_folder_of_one_keeps_it(self, tmp_path, dvd_disc) -> None:
        disc = tmp_path / "disc"
        for name in ("FILM1", "FILM2"):
            shutil.copytree(dvd_disc, disc / name)
        image = an_image(tmp_path / "films.iso", b"\x09VIDEO_TS")
        windows = StandIn({image: disc})
        images = WinImages(windows)
        page = images.identify(image)
        assert page.kind is DiscKind.DATA and page.image == image
        images.keep_only(page.root, image)
        images.keep_only(None, page.root / "FILM2")
        assert windows.in_drives, "the film plays from it"
        images.keep_only(None, tmp_path)
        assert not windows.in_drives

    def test_the_window_never_waits_for_one_that_is_slow_to_open(self, dvd) -> None:
        image, _images, windows = dvd
        opening, go_on = threading.Event(), threading.Event()

        def slow(_seconds: float) -> None:
            opening.set()
            assert go_on.wait(20)

        class NotYet(StandIn):
            def volume_in(self, drive: str) -> Path | None:
                return super().volume_in(drive) if go_on.is_set() else None

        windows = NotYet(windows.discs)
        images = WinImages(windows, sleep=slow)
        found: list[Path | None] = []
        reader = threading.Thread(target=lambda: found.append(images.open(image)))
        reader.start()
        assert opening.wait(20)
        began = time.monotonic()
        images.keep_only(None)
        images.close()
        assert time.monotonic() - began < 1
        go_on.set()
        reader.join(20)
        assert found == [None] and not windows.in_drives, "and nothing is left open behind it"

    def test_one_still_being_read_is_kept(self, dvd) -> None:
        image, images, windows = dvd
        images.identify(image)
        images.keep_only(None)
        assert windows.in_drives

    def test_after_the_window_nothing_is_opened_any_more(self, dvd) -> None:
        image, images, windows = dvd
        images.identify(image)
        images.close()
        assert not windows.in_drives
        assert images.open(image) is None


def test_the_engine_is_given_an_address_it_can_open() -> None:
    root = Path("\\\\?\\Volume{11111111-2222-3333-4444-555555555555}\\")
    target = MediaTarget.dvd_title([root / "VIDEO_TS" / "VTS_01_1.VOB"])
    if sys.platform == "win32":
        assert target.options == (
            ":concat-list=file://%3F/Volume%7B11111111-2222-3333-4444-555555555555%7D/VIDEO_TS/VTS_01_1.VOB",
        )


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows itself")
class TestWindowsItself:
    def test_the_repairs_switch_is_the_way_back(self, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        assert opened.here() is win_images
        monkeypatch.setattr(repairs, "ON", False)
        assert opened.here() is None

    def test_a_real_image_opens_with_no_letter_and_goes_with_its_handle(self, generated_dir) -> None:
        image = generated_dir / "dvd_menu_disc.iso"
        if not image.is_file():
            pytest.skip("run: python tools/make_fixtures.py")
        letters = win_images.ctypes.WinDLL("kernel32").GetLogicalDrives()
        images = WinImages()
        read = images.identify(image)
        assert read.kind is DiscKind.DVD_VIDEO and read.has_menu and read.titles
        assert str(read.root).startswith("\\\\?\\Volume{")
        assert win_images.ctypes.WinDLL("kernel32").GetLogicalDrives() == letters
        film = read.root / "VIDEO_TS" / "VTS_01_1.VOB"
        assert film.stat().st_size > 0
        images.close()
        with pytest.raises(OSError):
            film.read_bytes()

    def test_a_real_file_that_is_no_image(self, tmp_path) -> None:
        image = an_image(tmp_path / "not.iso", b"\x09VIDEO_TS")
        assert WinImages().identify(image).problem == strings.IMAGE_DID_NOT_OPEN
