"""Discs, folders and images as a Mac hands them over.

The Mac's own habits are the subject: files it leaves beside everybody
else's, an audio CD that is a folder of sound files, a disc image that opens
as a folder, and a game disc whose game cannot run here. The logic is tried on
any machine by telling one module which machine it is on; opening a real image
needs a Mac and says so.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from wti_player import litter, strings
from wti_player.optical import identify as identify_module
from wti_player.optical import mac_audio_cd, mac_drives, mac_game, mac_images
from wti_player.optical.identify import DiscKind, album_copy_tracks, identify

MAC = SimpleNamespace(platform="darwin")
WINDOWS = SimpleNamespace(platform="win32")

mac_only = pytest.mark.skipif(
    sys.platform != "darwin", reason="opens a real disc image with macOS's own hdiutil"
)


@pytest.fixture
def on_a_mac(monkeypatch):
    for module in (litter, identify_module):
        monkeypatch.setattr(module, "sys", MAC)
    if sys.platform != "darwin":
        # Only macOS can say what is mounted. The folders made here are in no
        # drive, and that is what a Mac answers about them.
        monkeypatch.setattr(mac_drives, "system_mounts", lambda: [])


# -- what a Mac leaves behind -------------------------------------------------


class TestLitter:
    def test_a_mac_does_not_count_its_own_files(self, tmp_path: Path, monkeypatch) -> None:
        for name in ("00001.mpls", "._00001.mpls", ".DS_Store", "00002.MPLS"):
            (tmp_path / name).write_bytes(b"")
        monkeypatch.setattr(litter, "sys", MAC)
        found = sorted(path.name for path in litter.matching(tmp_path, "*.mpls"))
        assert found == ["00001.mpls", "00002.MPLS"]
        kept = {path.name for path in litter.without_litter(tmp_path.iterdir())}
        assert kept == {"00001.mpls", "00002.MPLS"}

    def test_windows_answers_exactly_as_it_did(self, tmp_path: Path, monkeypatch) -> None:
        (tmp_path / "._00001.mpls").write_bytes(b"")
        monkeypatch.setattr(litter, "sys", WINDOWS)
        assert list(litter.matching(tmp_path, "*.mpls")) == list(tmp_path.glob("*.mpls"))
        assert list(litter.without_litter(tmp_path.iterdir())) == list(tmp_path.iterdir())
        assert litter.child(tmp_path, "menu", "menu.exe") == tmp_path / "menu" / "menu.exe"

    def test_a_name_is_found_however_the_disc_spells_it(self, tmp_path: Path, monkeypatch) -> None:
        (tmp_path / "MENU").mkdir()
        (tmp_path / "MENU" / "Menu.EXE").write_bytes(b"MZ")
        monkeypatch.setattr(litter, "sys", MAC)
        assert litter.child(tmp_path, "menu", "menu.exe").is_file()
        assert not litter.child(tmp_path, "menu", "other.exe").exists()

    def test_a_copy_with_a_macs_files_in_it_reads_as_the_same_disc(
        self, feature_disc: Path, tmp_path: Path, on_a_mac
    ) -> None:
        clean = identify(feature_disc)
        copy = tmp_path / "copy"
        shutil.copytree(feature_disc, copy)
        for folder in ("PLAYLIST", "CLIPINF"):
            for path in list((copy / "BDMV" / folder).iterdir()):
                path.with_name("._" + path.name).write_bytes(b"\x00\x05\x16\x07" + b"\0" * 60)
        (copy / ".DS_Store").write_bytes(b"\0" * 8)
        read = identify(copy)
        assert read.kind is DiscKind.BLU_RAY
        assert (read.titles, read.main_feature, read.problem) == (
            clean.titles, clean.main_feature, clean.problem,
        )

    def test_a_folder_with_only_a_macs_files_is_empty(self, tmp_path: Path, on_a_mac) -> None:
        (tmp_path / ".DS_Store").write_bytes(b"\0")
        assert identify(tmp_path).kind is DiscKind.EMPTY


class TestLockedDiscsAreStillRefused:
    """Looking past a Mac's own files must never look past a lock."""

    @pytest.mark.parametrize("name", ["AACS", "aacs"])
    def test_however_the_folder_is_spelled(
        self, feature_disc: Path, tmp_path: Path, on_a_mac, name: str
    ) -> None:
        copy = tmp_path / "locked"
        shutil.copytree(feature_disc, copy)
        (copy / name).mkdir()
        (copy / name / "Unit_Key_RO.inf").write_bytes(b"\0" * 16)
        read = identify(copy)
        assert read.protection == "aacs"
        assert read.refuses

    def test_an_unknown_file_in_the_folder_is_enough(
        self, feature_disc: Path, tmp_path: Path, on_a_mac
    ) -> None:
        copy = tmp_path / "locked"
        shutil.copytree(feature_disc, copy)
        (copy / "AACS").mkdir()
        (copy / "AACS" / "something.new").write_bytes(b"\0")
        assert identify(copy).protection == "aacs"


def test_being_refused_by_the_mac_is_not_called_a_dirty_disc(monkeypatch) -> None:
    monkeypatch.setattr(identify_module, "sys", MAC)
    assert identify_module._read_failure_text(PermissionError(1, "no")) == strings.MAC_NOT_ALLOWED
    monkeypatch.setattr(identify_module, "sys", WINDOWS)
    assert "dirty" in identify_module._read_failure_text(PermissionError(13, "no"))


# -- an audio CD --------------------------------------------------------------


def audio_cd(root: Path, seconds: list[int], *, names: list[str] | None = None, toc: bool = True) -> Path:
    """A folder the way macOS shows an audio CD."""
    root.mkdir(parents=True, exist_ok=True)
    starts = [150]
    for length in seconds:
        starts.append(starts[-1] + length * 75)
    for number, length in enumerate(seconds, 1):
        name = names[number - 1] if names else "Audio Track"
        with (root / f"{number} {name}.aiff").open("wb") as handle:
            handle.truncate(length * mac_audio_cd.BYTES_PER_SECOND)
    if toc:
        table = {
            "Sessions": [
                {
                    "First Track": 1,
                    "Last Track": len(seconds),
                    "Leadout Block": starts[-1],
                    "Session Number": 1,
                    "Track Array": [
                        {"Point": number, "Start Block": start, "Data": False}
                        for number, start in enumerate(starts[:-1], 1)
                    ],
                }
            ]
        }
        (root / ".TOC.plist").write_bytes(plistlib.dumps(table))
    return root


class TestAudioCd:
    def test_tracks_come_in_the_discs_order_with_their_lengths(self, tmp_path: Path, on_a_mac) -> None:
        lengths = [61, 5, 7, 9, 11, 13, 15, 17, 19, 21, 200]
        read = identify(audio_cd(tmp_path / "Audio CD", lengths), label="Audio CD")
        assert read.kind is DiscKind.AUDIO_CD
        assert [title.duration_ms // 1000 for title in read.titles] == lengths
        assert [title.name for title in read.titles][:2] == ["Track 1", "Track 2"]
        # Ten sorts before two by name, and must not here.
        files = album_copy_tracks(tmp_path / "Audio CD")
        assert [path.name.split()[0] for path in files] == [str(n) for n in range(1, 12)]

    def test_a_name_the_mac_knew_is_shown_without_its_number(self, tmp_path: Path, on_a_mac) -> None:
        read = identify(audio_cd(tmp_path / "Night Songs", [30, 40], names=["Harbour", "3 AM"]))
        assert [title.name for title in read.titles] == ["Harbour", "3 AM"]

    def test_a_table_that_makes_no_sense_leaves_the_size_to_say(self, tmp_path: Path, on_a_mac) -> None:
        root = audio_cd(tmp_path / "Audio CD", [30, 40])
        (root / ".TOC.plist").write_bytes(b"not a plist")
        assert [title.duration_ms for title in identify(root).titles] == [30_000, 40_000]

    def test_a_folder_of_aiff_files_is_not_a_cd(self, tmp_path: Path, on_a_mac) -> None:
        root = audio_cd(tmp_path / "Loose", [30, 40], toc=False)
        assert identify(root).kind is DiscKind.DATA
        assert album_copy_tracks(root) == []

    def test_a_data_track_has_no_length_and_breaks_nothing(self, tmp_path: Path) -> None:
        root = audio_cd(tmp_path / "Mixed", [30])
        table = plistlib.loads((root / ".TOC.plist").read_bytes())
        track = table["Sessions"][0]["Track Array"]
        track.append({"Point": 2, "Start Block": track[0]["Start Block"] + 30 * 75, "Data": True})
        table["Sessions"][0]["Leadout Block"] += 9999
        (root / ".TOC.plist").write_bytes(plistlib.dumps(table))
        assert mac_audio_cd._toc_lengths(root) == {1: 30_000}

    def test_opening_one_plays_its_first_track_and_goes_on(
        self, qapp, tmp_path: Path, on_a_mac
    ) -> None:
        window, engine = a_window()
        try:
            window.open_path(audio_cd(tmp_path / "Audio CD", [30, 40]))
            assert window.stack.currentWidget() is window.audio_cd
            assert engine.opened[-1].source.name == "1 Audio Track.aiff"
            assert engine.opened[-1].mrl.startswith("file://")
            assert window._play_next_track()
            assert engine.opened[-1].source.name == "2 Audio Track.aiff"
        finally:
            window.close()


# -- games --------------------------------------------------------------------


def an_app(path: Path) -> Path:
    (path / "Contents" / "MacOS").mkdir(parents=True)
    (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps({}))
    return path


def a_window():
    from wti_player.engine.fake import FakeEngine, simple_disc
    from wti_player.optical.drives import DriveWatcher, FakeScanner
    from wti_player.optical.reader import ImmediateReader
    from wti_player.ui.main_window import MainWindow

    engine = FakeEngine(simple_disc())
    window = MainWindow(
        engine,
        watcher=DriveWatcher(FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=ImmediateReader(),
        auto_play=False,
    )
    return window, engine


class TestTheMacVersion:
    def test_most_discs_have_none(self, tmp_path: Path) -> None:
        (tmp_path / "setup.exe").write_bytes(b"MZ")
        assert mac_game.find(tmp_path) is None
        (tmp_path / "Mac").mkdir()
        (tmp_path / "Mac" / "README.txt").write_text("soon", encoding="utf-8")
        assert mac_game.find(tmp_path) is None
        assert mac_game.find(tmp_path / "gone") is None

    def test_an_app_comes_before_anything_else(self, tmp_path: Path) -> None:
        app = an_app(tmp_path / "Mac" / "Game" / "Foxtail.app")
        (tmp_path / "Mac" / "extras.zip").write_bytes(b"PK")
        found = mac_game.find(tmp_path)
        assert found is not None
        assert (found.kind, found.path) == (mac_game.MacGameKind.APP, app)

    def test_a_folder_called_app_is_not_a_program(self, tmp_path: Path) -> None:
        (tmp_path / "Mac" / "notes.app").mkdir(parents=True)
        assert mac_game.find(tmp_path) is None

    @pytest.mark.parametrize(
        ("name", "kind"),
        [
            ("Foxtail-Mac.tar.gz", mac_game.MacGameKind.ARCHIVE),
            ("Foxtail.zip", mac_game.MacGameKind.ARCHIVE),
            ("Foxtail.dmg", mac_game.MacGameKind.IMAGE),
        ],
    )
    def test_what_rialto_puts_there(self, tmp_path: Path, name: str, kind) -> None:
        (tmp_path / "Mac").mkdir()
        (tmp_path / "Mac" / name).write_bytes(b"\0" * 64)
        (tmp_path / "Mac" / "START HERE.txt").write_text("Copy this.", encoding="utf-8")
        found = mac_game.find(tmp_path)
        assert found is not None
        assert found.kind is kind
        assert found.instructions is not None

    def test_copying_never_writes_over_a_file(self, tmp_path: Path) -> None:
        archive = tmp_path / "disc" / "Foxtail-Mac.tar.gz"
        archive.parent.mkdir()
        archive.write_bytes(b"new")
        downloads = tmp_path / "Downloads"
        downloads.mkdir()
        (downloads / archive.name).write_bytes(b"theirs")
        target = mac_game.copy_off_the_disc(archive, downloads)
        assert target.name == "Foxtail-Mac 2.tar.gz"
        assert target.read_bytes() == b"new"
        assert (downloads / archive.name).read_bytes() == b"theirs"

    def test_two_copies_at_once_never_share_a_file(self, tmp_path: Path) -> None:
        archive = tmp_path / "Foxtail.zip"
        archive.write_bytes(os.urandom(1000))
        downloads = tmp_path / "Downloads"
        second: list[Path] = []

        def in_the_middle() -> bool:
            if not second:
                second.append(archive)
                second[0] = mac_game.copy_off_the_disc(archive, downloads)
            return False

        first = mac_game.copy_off_the_disc(archive, downloads, stop=in_the_middle)
        assert {first.name, second[0].name} == {"Foxtail.zip", "Foxtail 2.zip"}
        assert first.read_bytes() == second[0].read_bytes() == archive.read_bytes()
        assert len(list(downloads.iterdir())) == 2

    def test_a_copy_that_stops_leaves_nothing(self, tmp_path: Path) -> None:
        archive = tmp_path / "Foxtail.zip"
        archive.write_bytes(b"\0" * 1000)
        downloads = tmp_path / "Downloads"
        with pytest.raises(OSError):
            mac_game.copy_off_the_disc(archive, downloads, stop=lambda: True)
        assert list(downloads.iterdir()) == []


@pytest.mark.skipif(sys.platform != "darwin", reason="the game page as a Mac shows it")
class TestTheGamePageOnAMac:
    def test_a_windows_game_says_so_and_offers_nothing(self, qapp, game_disc: Path) -> None:
        window, _engine = a_window()
        try:
            window.open_path(game_disc)
            assert window.stack.currentWidget() is window.game
            assert "needs Windows" in window.game.body.text()
            assert window.game.menu_button.isHidden()
            assert not window.game_menu_action.isEnabled()
        finally:
            window.close()

    def test_a_windows_program_in_the_list_is_named_and_not_opened(
        self, qapp, game_disc: Path, monkeypatch
    ) -> None:
        from wti_player.ui import main_window

        opened: list[str] = []
        monkeypatch.setattr(
            main_window.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())
        )
        window, _engine = a_window()
        try:
            window.open_path(game_disc)
            window.open_from_browser(game_disc / "setup.exe")
            assert opened == []
            assert window.banner._label.text() == strings.windows_program("setup.exe")
        finally:
            window.close()

    def test_the_mac_version_opens_on_a_press_and_not_before(
        self, qapp, tmp_path: Path, monkeypatch
    ) -> None:
        from wti_player.ui import main_window

        (tmp_path / "autorun.inf").write_text("[autorun]\nopen=setup.exe\n", encoding="ascii")
        app = an_app(tmp_path / "Mac" / "Foxtail.app")
        opened: list[str] = []
        monkeypatch.setattr(
            main_window.QDesktopServices,
            "openUrl",
            lambda url: opened.append(url.toLocalFile().rstrip("/")) or True,
        )
        window, _engine = a_window()
        try:
            window.open_path(tmp_path)
            assert not window.game.menu_button.isHidden()
            assert window.game.menu_button.text() == strings.MAC_GAME_OPEN
            assert opened == []
            window.game.menu_button.click()
            assert opened == [str(app)]
        finally:
            window.close()

    def test_an_archive_is_copied_and_the_button_says_that(
        self, qapp, tmp_path: Path, monkeypatch
    ) -> None:
        from wti_player.ui import main_window

        disc, downloads = tmp_path / "disc", tmp_path / "Downloads"
        (disc / "Mac").mkdir(parents=True)
        (disc / "autorun.inf").write_text("[autorun]\nopen=setup.exe\n", encoding="ascii")
        (disc / "Mac" / "Foxtail-Mac.tar.gz").write_bytes(b"\x1f\x8b" + b"\0" * 100)
        monkeypatch.setattr(
            main_window.QStandardPaths, "writableLocation", lambda _which: str(downloads)
        )
        shown: list[Path] = []
        window, _engine = a_window()
        monkeypatch.setattr(window, "_show_in_finder", shown.append)
        try:
            window.open_path(disc)
            assert window.game.menu_button.text() == strings.MAC_GAME_COPY
            assert window.game_menu_action.text() == strings.MAC_GAME_COPY, "the menu says what the button says"
            window.game.menu_button.click()
            # The Disc menu's item, before the first copy has been heard of.
            window.open_game_menu_now()
            wait_for(lambda: bool(shown), qapp)
            wait_for(lambda: not window._copying_mac_game, qapp)
            assert shown == [downloads / "Foxtail-Mac.tar.gz"]
            assert [path.name for path in downloads.iterdir()] == ["Foxtail-Mac.tar.gz"]
            assert window.game.menu_button.isEnabled()
        finally:
            window.close()


def wait_for(done, qapp=None, seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "waited too long"
        if qapp is not None:
            qapp.processEvents()
        time.sleep(0.01)


# -- images -------------------------------------------------------------------


class FakeSystem:
    """hdiutil, as far as the caller can tell. As strict as the real one."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.commands: list[list[str]] = []
        #: Where each one is, and the path and the file it came from.
        self.mounted: dict[Path, tuple[str, int]] = {}
        self.busy = 0
        self.volumes = ["DISC"]
        self.while_opening = None

    def __call__(self, command, **_options):
        self.commands.append(list(command))
        if command[1] == "info":
            told = [
                {"image-path": image, "system-entities": [{"dev-entry": "/dev/disk9"}] + [
                    {"mount-point": str(volume)} for volume in sorted(root.parent.iterdir())
                ]}
                for root, (image, _file) in self.mounted.items()
            ]
            return subprocess.CompletedProcess(command, 0, plistlib.dumps({"images": told}), b"")
        if command[1] == "attach":
            image = command[2]
            if "bad" in image:
                return subprocess.CompletedProcess(command, 1, b"", b"image not recognized")
            file = os.stat(image).st_ino
            if file in [known for _path, known in self.mounted.values()]:
                # macOS will not open one image twice.
                return subprocess.CompletedProcess(command, 1, b"", b"Resource busy")
            holder = Path(command[command.index("-mountroot") + 1])
            for name in self.volumes:
                (holder / name).mkdir()
            root = holder / self.volumes[0]
            self.mounted[root] = (image, file)
            if self.while_opening is not None:
                self.while_opening()
            answer = {"system-entities": [{"dev-entry": "/dev/disk9"}] + [
                {"mount-point": str(holder / name)} for name in self.volumes
            ]}
            return subprocess.CompletedProcess(command, 0, plistlib.dumps(answer), b"")
        if self.busy and "-force" not in command:
            self.busy -= 1
            return subprocess.CompletedProcess(command, 16, b"", b"Resource busy")
        self.mounted.pop(Path(command[2]), None)
        shutil.rmtree(command[2])
        return subprocess.CompletedProcess(command, 0, b"", b"")

    def detached(self) -> list[str]:
        return [command[2] for command in self.commands if command[1] == "detach"]


@pytest.fixture
def images(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(mac_images, "POLITE_PAUSE", 0.0)
    system = FakeSystem(tmp_path)
    for name in ("a.iso", "b.iso", "bad.iso", "outer.iso"):
        (tmp_path / name).write_bytes(name.encode())
    return mac_images.MacImages(tmp_path / "images", run=system), system


def show(held, image: Path) -> Path | None:
    """Read an image and put it on the page, as the window does."""
    root = held.open(image)
    held.keep_only(root, image)
    return root


class TestOpeningImages:
    def test_read_only_out_of_sight_and_never_asking(self, images, tmp_path: Path) -> None:
        held, system = images
        root = held.open(tmp_path / "a.iso")
        assert root is not None
        assert root.is_dir()
        assert {"-readonly", "-nobrowse", "-noautoopen", "-stdinpass"} <= set(system.commands[0])

    def test_one_that_will_not_open_leaves_no_folder(self, images, tmp_path: Path) -> None:
        held, _system = images
        assert held.open(tmp_path / "bad.iso") is None
        assert list((tmp_path / "images").iterdir()) == []

    def test_leaving_puts_it_away_and_opening_another_keeps_the_new_one(
        self, images, tmp_path: Path
    ) -> None:
        held, system = images
        first = show(held, tmp_path / "a.iso")
        second = show(held, tmp_path / "b.iso")
        wait_for(lambda: not first.parent.exists())
        assert system.detached() == [str(first)]
        held.keep_only(None)
        wait_for(lambda: not second.parent.exists())

    def test_the_same_image_twice_is_open_once_until_both_are_done(
        self, images, tmp_path: Path
    ) -> None:
        held, system = images
        first = held.open(tmp_path / "a.iso")
        assert held.open(tmp_path / "a.iso") == first
        held.put_away(first)
        time.sleep(0.05)
        assert system.detached() == []
        held.put_away(first)
        wait_for(lambda: not first.parent.exists())

    def test_one_somebody_else_opened_is_left_alone(self, images, tmp_path: Path) -> None:
        held, system = images
        theirs = tmp_path / "Volumes" / "THEIRS"
        theirs.mkdir(parents=True)
        image = tmp_path / "a.iso"
        system.mounted[theirs] = (str(image), image.stat().st_ino)
        assert held.open(tmp_path / "a.iso") == theirs
        held.keep_only(None)
        held.close()
        time.sleep(0.05)
        assert system.detached() == []
        assert theirs.is_dir()

    def test_a_busy_one_is_asked_again_and_only_then_forced(self, images, tmp_path: Path) -> None:
        held, system = images
        root = show(held, tmp_path / "a.iso")
        system.busy = 1000
        held.keep_only(None)
        wait_for(lambda: not root.parent.exists())
        tries = [command for command in system.commands if command[1] == "detach"]
        assert len(tries) == mac_images.POLITE_TRIES + 1
        assert ["-force" in command for command in tries] == [False] * mac_images.POLITE_TRIES + [True]

    def test_one_a_game_is_running_from_is_not_taken_away(self, images, tmp_path: Path) -> None:
        held, system = images
        root = show(held, tmp_path / "a.iso")
        held.lend(root / "Mac" / "Foxtail.app")
        held.keep_only(None)
        held.put_away(root)
        time.sleep(0.05)
        assert system.detached() == []

    def test_what_a_dead_goldwing_left_is_tidied_and_a_live_ones_is_not(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setattr(mac_images, "_alive", lambda pid: pid != 4242)
        base = tmp_path / "images"
        for name in ("4242-1", f"{os.getpid()}-7", "somebody else's"):
            (base / name).mkdir(parents=True)
        held = mac_images.MacImages(base, run=FakeSystem(tmp_path))
        (tmp_path / "a.iso").write_bytes(b"")
        held.open(tmp_path / "a.iso")
        left = {path.name for path in base.iterdir()}
        assert "4242-1" not in left
        assert {f"{os.getpid()}-7", "somebody else's"} <= left

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason="signal 0 asks whether a program is running on a Mac; on Windows it is Ctrl-C",
    )
    def test_whether_a_goldwing_is_still_running(self) -> None:
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        assert not mac_images._alive(gone.pid)
        assert mac_images._alive(os.getpid())

    def test_opened_again_while_it_is_on_its_way_out(self, images, tmp_path: Path, monkeypatch) -> None:
        held, system = images
        monkeypatch.setattr(mac_images, "POLITE_PAUSE", 0.05)
        root = show(held, tmp_path / "a.iso")
        system.busy = 1000
        held.keep_only(None)
        wait_for(lambda: system.detached())
        assert show(held, tmp_path / "a.iso") == root
        time.sleep(0.2)
        # Still busy, and no longer asked to go: never forced from under the page.
        assert not [command for command in system.commands if "-force" in command]
        assert root.is_dir()
        system.busy = 0
        held.keep_only(None)
        wait_for(lambda: not root.parent.exists())

    def test_an_image_inside_an_image_keeps_the_outer_one(self, images, tmp_path: Path) -> None:
        held, system = images
        outer = show(held, tmp_path / "outer.iso")
        (outer / "inner.iso").write_bytes(b"inner")
        inner = show(held, outer / "inner.iso")
        held.put_away(outer)
        time.sleep(0.05)
        assert system.detached() == []
        held.keep_only(None)
        wait_for(lambda: not outer.parent.exists())
        # The inner one first, or the outer could never be let go of.
        assert system.detached() == [str(inner), str(outer)]

    def test_the_inner_one_opened_again_takes_the_outer_one_back(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, system = images
        monkeypatch.setattr(mac_images, "POLITE_PAUSE", 0.02)
        outer = show(held, tmp_path / "outer.iso")
        (outer / "inner.iso").write_bytes(b"inner")
        inner = show(held, outer / "inner.iso")
        system.busy = 1000
        held.keep_only(None)
        wait_for(lambda: system.detached())
        assert show(held, outer / "inner.iso") == inner
        time.sleep(0.4)
        assert not [command for command in system.commands if "-force" in command]
        assert outer.is_dir()
        system.busy = 0
        held.keep_only(None)
        wait_for(lambda: not outer.parent.exists())

    def test_a_new_image_under_an_old_name_is_the_new_one(self, images, tmp_path: Path) -> None:
        held, _system = images
        image = tmp_path / "a.iso"
        old = held.open(image)
        (tmp_path / "fresh").write_bytes(b"rebuilt")
        os.replace(tmp_path / "fresh", image)
        new = held.open(image)
        assert new not in (None, old)
        # Both are listed under one path now. It is still the new one.
        assert held.open(image) == new

    def test_an_image_written_over_in_place_is_opened_afresh(self, images, tmp_path: Path) -> None:
        held, system = images
        image = tmp_path / "a.iso"
        old = held.open(image)
        image.write_bytes(b"rebuilt, and longer")
        new = held.open(image)
        assert new not in (None, old)
        assert system.detached() == [str(old)]

    def test_closing_leaves_a_running_game_everything_it_is_read_from(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, _system = images
        left: list[list[str]] = []
        monkeypatch.setattr(mac_images, "_leave_behind", lambda _script, words: left.append(words))
        outer, other = held.open(tmp_path / "outer.iso"), held.open(tmp_path / "b.iso")
        (outer / "inner.iso").write_bytes(b"inner")
        inner = held.open(outer / "inner.iso")
        held.lend(inner / "Foxtail.app")
        held.close()
        told = {left[0][at]: left[0][at + 2] for at in range(0, len(left[0]), 3)}
        assert told == {str(inner): "", str(outer): "", str(other): "force"}

    def test_a_forgotten_read_does_not_take_the_page_away(self, images, tmp_path: Path) -> None:
        # Read, Home before it is done, and the same disc again. The first read
        # ends after the second has been shown.
        held, system = images
        first = held.open(tmp_path / "a.iso")
        held.keep_only(None)
        assert show(held, tmp_path / "a.iso") == first
        held.put_away(first)
        time.sleep(0.05)
        assert system.detached() == []
        held.keep_only(None)
        wait_for(lambda: not first.parent.exists())

    def test_nothing_goes_while_it_is_being_read_and_then_it_does(self, images, tmp_path: Path) -> None:
        held, system = images
        root = held.open(tmp_path / "a.iso")
        show(held, tmp_path / "b.iso")
        time.sleep(0.05)
        assert system.detached() == []
        held.put_away(root)
        wait_for(lambda: not root.parent.exists())
        assert system.detached() == [str(root)]

    def test_a_forgotten_inner_one_does_not_leave_the_outer_one_open(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, system = images
        monkeypatch.setattr(mac_images, "POLITE_PAUSE", 0.02)
        outer = show(held, tmp_path / "outer.iso")
        (outer / "inner.iso").write_bytes(b"inner")
        system.busy = 3
        held.keep_only(None)
        inner = held.open(outer / "inner.iso")
        assert inner is not None
        held.put_away(inner)
        wait_for(lambda: not outer.parent.exists())
        assert not held._open

    def test_one_that_will_not_open_lets_go_of_what_it_lies_on(self, images, tmp_path: Path) -> None:
        held, system = images
        outer = show(held, tmp_path / "outer.iso")
        (outer / "bad.iso").write_bytes(b"")
        system.busy = 2
        held.keep_only(None)
        assert held.open(outer / "bad.iso") is None
        wait_for(lambda: not outer.parent.exists())

    def test_closing_just_before_one_is_opened_opens_nothing(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, system = images
        monkeypatch.setattr(mac_images, "_which_file", lambda _image: held.close())
        assert held.open(tmp_path / "a.iso") is None
        assert system.commands == []

    def test_what_is_being_opened_has_its_folder_when_goldwing_closes(
        self, images, tmp_path: Path
    ) -> None:
        # The script left behind stops at once when there is no folder.
        held, system = images
        there: list[bool] = []
        system.while_opening = lambda: there.extend(folder.is_dir() for folder in held._opening)
        held.open(tmp_path / "a.iso")
        assert there == [True]

    def test_one_the_mac_never_answers_about_is_watched_for(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, _system = images
        left: list[list[str]] = []
        monkeypatch.setattr(mac_images, "_leave_behind", lambda _script, words: left.append(words))

        def never(command, **_options):
            raise subprocess.TimeoutExpired(command, 60)

        held._run = never
        assert held.open(tmp_path / "a.iso") is None
        folder = next((tmp_path / "images").iterdir())
        assert left == [[str(folder)]]

    def test_a_lent_one_written_over_in_place_opens_when_nothing_uses_it(
        self, images, tmp_path: Path
    ) -> None:
        held, system = images
        image = tmp_path / "a.iso"
        old = show(held, image)
        held.lend(old / "Foxtail.app")
        image.write_bytes(b"rebuilt, and longer")
        # The game is still running from it: nothing is forced, and it stays.
        system.busy = mac_images.LENT_TRIES
        assert held.open(image) is None
        assert old.is_dir()
        assert not [command for command in system.commands if "-force" in command]
        # Only the Mac, looking at it for a moment.
        system.busy = 1
        assert held.open(image) not in (None, old)
        assert not old.exists()

    def test_one_whose_top_folder_cannot_be_read_is_not_lost_track_of(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, _system = images
        really = Path.exists

        def refuses(path: Path, **how: bool) -> bool:
            if path.name in ("BDMV", "VIDEO_TS", "autorun.inf", ".wti_meta.json"):
                raise PermissionError(13, "Permission denied")
            return really(path, **how)

        monkeypatch.setattr(Path, "exists", refuses)
        root = show(held, tmp_path / "a.iso")
        assert root is not None
        held.keep_only(None)
        wait_for(lambda: not os.path.isdir(root.parent))

    def test_nobody_waits_for_the_disk_with_the_tables_locked(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, system = images
        locked: list[bool] = []

        def best(mounts: list[Path]) -> Path:
            locked.append(held._lock.locked())
            return mounts[0]

        monkeypatch.setattr(mac_images, "_best", best)
        held.open(tmp_path / "a.iso")
        theirs = tmp_path / "Volumes" / "THEIRS"
        theirs.mkdir(parents=True)
        image = tmp_path / "b.iso"
        system.mounted[theirs] = (str(image), image.stat().st_ino)
        assert held.open(image) == theirs
        assert locked == [False, False]

    def test_an_image_of_two_volumes_is_known_by_either(self, images, tmp_path: Path) -> None:
        held, system = images
        system.volumes = ["B", "A"]
        root = show(held, tmp_path / "a.iso")
        assert root.name == "B"
        # The Mac lists them the other way round when it is asked later.
        assert show(held, tmp_path / "a.iso") == root
        time.sleep(0.05)
        assert system.detached() == []

    def test_a_read_that_comes_too_late_opens_nothing(self, images, tmp_path: Path, monkeypatch) -> None:
        held, system = images
        monkeypatch.setattr(mac_images, "_shared", held)
        held.close()
        assert mac_images.shared() is held
        assert mac_images.shared().open(tmp_path / "a.iso") is None
        assert system.commands == []

    def test_a_folder_opened_from_an_image_keeps_the_image(self, images, tmp_path: Path) -> None:
        held, system = images
        root = show(held, tmp_path / "a.iso")
        held.keep_only(None, root / "Films" / "BDMV")
        time.sleep(0.05)
        assert system.detached() == []

    def test_one_still_opening_when_goldwing_closes_is_not_left_open(
        self, images, tmp_path: Path, monkeypatch
    ) -> None:
        held, system = images
        left: list[list[str]] = []
        monkeypatch.setattr(mac_images, "_leave_behind", lambda _script, words: left.append(words))
        system.while_opening = held.close
        assert held.open(tmp_path / "a.iso") is None
        assert left == [[str(next((tmp_path / "images").iterdir()))]]
        assert held.open(tmp_path / "b.iso") is None

    def test_a_film_that_will_not_open_is_not_handed_to_the_engine_unlooked_at(
        self, images, tmp_path: Path
    ) -> None:
        held, _system = images
        image = tmp_path / "bad film.iso"
        image.write_bytes(b"\0" * 4096 + b"BDMV" + b"\0" * 4096)
        read = held.identify(image)
        assert read.refuses
        assert read.problem == strings.IMAGE_WOULD_NOT_OPEN
        assert not read.playable


@mac_only
class TestRealImages:
    @pytest.fixture
    def held(self, tmp_path: Path, monkeypatch):
        made = mac_images.MacImages(tmp_path / "images")
        monkeypatch.setattr(mac_images, "_shared", made)
        yield made
        made.keep_only(None)
        while made._open:
            for root in list(made._open):
                made.put_away(root)
        wait_for(lambda: not any((tmp_path / "images").glob("*")))

    def image_of(self, generated_dir: Path, name: str) -> Path:
        path = generated_dir / name
        if not path.is_file():
            pytest.skip("run: python tools/make_fixtures.py")
        return path

    def test_a_blu_ray_image_reads_like_its_folder(self, held, generated_dir, menu_disc) -> None:
        image = self.image_of(generated_dir, "bd_menu.iso")
        read, folder = mac_images.identify_anything(image), identify(menu_disc)
        assert read.kind is DiscKind.BLU_RAY
        assert (read.titles, read.has_menu, read.image) == (folder.titles, folder.has_menu, image)
        assert read.root.is_dir()
        with pytest.raises(OSError):
            (read.root / "note.txt").write_text("no", encoding="utf-8")

    def test_a_game_image_shows_its_files(self, held, generated_dir) -> None:
        read = mac_images.identify_anything(self.image_of(generated_dir, "game_disc.iso"))
        assert read.kind is DiscKind.GAME_DISC
        assert read.ours
        assert read.file_count > 3

    def test_a_dvd_image_has_its_titles_and_chapters(self, held, dvd_disc, tmp_path) -> None:
        image = tmp_path / "film.iso"
        subprocess.run(
            ["/usr/bin/hdiutil", "makehybrid", "-quiet", "-udf", "-iso", "-joliet",
             "-default-volume-name", "FILM", "-o", str(image), str(dvd_disc)],
            check=True, capture_output=True,
        )
        read, folder = mac_images.identify_anything(image), identify(dvd_disc)
        assert read.kind is DiscKind.DVD_VIDEO
        assert read.titles == folder.titles
        assert read.label == "FILM"

    def test_the_image_on_the_page_opens_again(self, held, generated_dir) -> None:
        image = self.image_of(generated_dir, "game_disc.iso")
        first = show(held, image)
        assert first is not None
        assert show(held, image) == first
        # And while it is on its way out, which is what going Home does.
        held.keep_only(None)
        again = held.open(image)
        assert again is not None
        assert (again / "autorun.inf").is_file()

    def test_it_opens_again_by_any_of_its_names(self, held, generated_dir, tmp_path) -> None:
        import unicodedata

        image = tmp_path / unicodedata.normalize("NFC", "Café.iso")
        shutil.copyfile(self.image_of(generated_dir, "game_disc.iso"), image)
        link = tmp_path / "a link.iso"
        link.symlink_to(image)
        first = held.open(link)
        assert first is not None
        for name in (image, image.with_name(unicodedata.normalize("NFD", image.name)), link):
            assert held.open(name) == first

    def test_a_disc_rebuilt_under_the_same_name_is_the_new_disc(
        self, held, generated_dir, tmp_path
    ) -> None:
        image = tmp_path / "disc.iso"
        shutil.copyfile(self.image_of(generated_dir, "game_disc.iso"), image)
        old = held.open(image)
        assert (old / "autorun.inf").is_file()
        shutil.copyfile(self.image_of(generated_dir, "bd_menu.iso"), tmp_path / "new.iso")
        os.replace(tmp_path / "new.iso", image)
        for _ in range(2):
            assert (held.open(image) / "BDMV").is_dir()

    def test_an_image_opened_in_finder_opens_here_and_stays_theirs(
        self, held, generated_dir, tmp_path
    ) -> None:
        image = self.image_of(generated_dir, "game_disc.iso")
        theirs = tmp_path / "Volumes"
        theirs.mkdir()
        subprocess.run(
            ["/usr/bin/hdiutil", "attach", str(image), "-readonly", "-nobrowse", "-mountroot", str(theirs)],
            check=True, capture_output=True,
        )
        try:
            root = held.open(image)
            assert root is not None
            assert root.parent.samefile(theirs)
            held.keep_only(None)
            assert not held._leaving
            assert root.is_dir()
        finally:
            for mount in theirs.iterdir():
                subprocess.run(["/usr/bin/hdiutil", "detach", str(mount)], check=True, capture_output=True)

    def test_closing_in_the_middle_of_opening_leaves_nothing_mounted(
        self, generated_dir, tmp_path
    ) -> None:
        import threading

        base = tmp_path / "closing"
        made = mac_images.MacImages(base)
        opening = threading.Thread(target=made.open, args=(self.image_of(generated_dir, "game_disc.iso"),))
        opening.start()
        wait_for(lambda: bool(made._opening) or bool(made._open))
        made.close()
        opening.join()
        # On a busy Mac macOS takes its time over each image, and here there are two waits in one.
        wait_for(lambda: not any(base.iterdir()), seconds=90)

    def test_an_answer_nobody_waited_for_is_put_away(self, held, generated_dir, qapp) -> None:
        from wti_player.optical.reader import ThreadedReader

        reader = ThreadedReader()
        answers: list[object] = []
        began: list[Path] = []
        opened: list[Path] = []
        really_open = held.open

        def open_and_tell(image: Path) -> Path | None:
            began.append(image)
            opened.append(really_open(image))
            return opened[-1]

        held.open = open_and_tell
        reader.read(self.image_of(generated_dir, "bd_menu.iso"), "", answers.append)
        wait_for(lambda: bool(began))
        reader.cancel()
        wait_for(lambda: bool(opened), qapp)
        assert opened[0] is not None
        wait_for(lambda: not held._open and not opened[0].exists(), qapp, 120.0)
        assert answers == []
