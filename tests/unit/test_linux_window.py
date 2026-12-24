"""What a person meets on Linux: the game page, and everything Goldwing hands to another program.

The game finder and the settings another program is given are tried on every
system. The window as Linux runs it needs Linux and says so.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QPoint, QUrl

from tests.unit.test_window_repairs import make
from wti_player import outside, strings
from wti_player.optical import linux_game
from wti_player.optical.linux_game import FileKind, LinuxGameKind

on_linux = pytest.mark.skipif(sys.platform != "linux", reason="the window as Linux runs it")


# -- the Linux version of a game ------------------------------------------------


def a_disc(root: Path, *files: str, folder: str = "Linux") -> Path:
    (root / folder).mkdir(parents=True)
    (root / "setup.exe").write_bytes(b"MZ")
    (root / "autorun.inf").write_text("[autorun]\nopen=setup.exe\n", encoding="ascii")
    for name in files:
        path = root / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x7fELF" if path.name == "Foxtail" else b"\x1f\x8b" + b"\0" * 100)
    return root


class TestFindingTheGame:
    @pytest.mark.parametrize(
        ("files", "kind", "found"),
        [
            # As Rialto packs one.
            (("Foxtail-Linux.tar.gz", "START HERE.txt"), LinuxGameKind.PACKED, "Linux/Foxtail-Linux.tar.gz"),
            (("Foxtail.zip", "readme.txt"), LinuxGameKind.PACKED, "Linux/Foxtail.zip"),
            (("Foxtail.AppImage", "start.sh"), LinuxGameKind.APPIMAGE, "Linux/Foxtail.AppImage"),
            # The build as it is.
            (("Foxtail.x86_64", "Foxtail_Data/level0"), LinuxGameKind.FOLDER, "Linux"),
            (("Foxtail", "data.pck"), LinuxGameKind.FOLDER, "Linux"),
            (("bin/start.sh",), LinuxGameKind.FOLDER, "Linux"),
            # Two, and only the person can say which.
            (("Foxtail.zip", "Editor.zip"), LinuxGameKind.FOLDER, "Linux"),
            # One archive beside a build that is not packed: the music, and not the game.
            (("Foxtail.x86_64", "data.pck", "soundtrack.zip"), LinuxGameKind.FOLDER, "Linux"),
            (("Foxtail", "mods.zip"), LinuxGameKind.FOLDER, "Linux"),
        ],
    )
    def test_what_it_is(self, tmp_path: Path, files: tuple[str, ...], kind: LinuxGameKind, found: str) -> None:
        game = linux_game.find(a_disc(tmp_path / "disc", *files))
        assert game is not None
        assert (game.kind, game.path) == (kind, tmp_path / "disc" / found)
        wanted = next((name for name in files if name.lower() in ("start here.txt", "readme.txt")), None)
        assert (game.instructions.name if game.instructions else None) == wanted

    def test_a_folder_with_words_in_it_is_not_a_game(self, tmp_path: Path) -> None:
        disc = a_disc(tmp_path / "disc", "README.txt")
        assert linux_game.find(disc) is None
        assert linux_game.find(disc, promised=True) is None

    def test_the_discs_own_record_is_taken_at_its_word(self, tmp_path: Path) -> None:
        disc = a_disc(tmp_path / "disc", "README.txt", "game.dat")
        assert linux_game.find(disc) is None
        game = linux_game.find(disc, promised=True)
        assert game is not None and game.kind is LinuxGameKind.FOLDER

    def test_the_folder_by_other_names_and_an_appimage_beside_it_all(self, tmp_path: Path) -> None:
        assert linux_game.find(a_disc(tmp_path / "a", "Foxtail.zip", folder="LINUX")) is not None
        assert linux_game.find(a_disc(tmp_path / "b", "Foxtail.zip", folder="linux-x64")) is not None
        assert linux_game.find(a_disc(tmp_path / "c", "Foxtail.zip", folder="Bonus")) is None
        loose = a_disc(tmp_path / "d", folder="Bonus")
        (loose / "Foxtail.AppImage").write_bytes(b"\x7fELF")
        assert linux_game.find(loose).path == loose / "Foxtail.AppImage"

    def test_an_image_and_nothing_at_all(self, tmp_path: Path) -> None:
        (tmp_path / "game.iso").write_bytes(b"")
        assert linux_game.find(tmp_path / "game.iso") is None
        assert linux_game.find(tmp_path / "gone") is None

    def test_a_disc_of_a_thousand_folders_is_not_read_to_the_end(self, tmp_path: Path, monkeypatch) -> None:
        disc = a_disc(tmp_path / "disc", *(f"{number:04}/level.dat" for number in range(300)))
        read: list[Path] = []
        children = linux_game._children
        monkeypatch.setattr(linux_game, "_children", lambda folder: read.append(folder) or children(folder))
        assert linux_game.find(disc) is None
        assert len(read) < 60

    @pytest.mark.parametrize(
        ("name", "begins", "kind"),
        [
            ("game.sh", b"", FileKind.PROGRAM), ("Game.AppImage", b"", FileKind.PROGRAM),
            ("game.desktop", b"", FileKind.PROGRAM), ("Foxtail", b"\x7fELF\2", FileKind.PROGRAM),
            # The desktop goes by how a file begins as well, so its name does not make it words.
            ("game.x64", b"\x7fELF\2", FileKind.PROGRAM), ("notes.txt", b"\x7fELF", FileKind.PROGRAM),
            ("setup.exe", b"", FileKind.WINDOWS), ("SETUP", b"MZ\x90\0", FileKind.WINDOWS),
            ("Setup.dat", b"MZ\x90\0", FileKind.WINDOWS), ("install.x", b"MZ\x90\0", FileKind.WINDOWS),
            ("Play", b"L\0\0\0\x01\x14\x02\0\0\0", FileKind.WINDOWS), ("game.vbs", b"MsgBox 1", FileKind.WINDOWS),
            ("game.PIF", b"", FileKind.WINDOWS), ("patch.msp", b"", FileKind.WINDOWS), ("keys.reg", b"", FileKind.WINDOWS),
            ("LICENSE", b"The words", FileKind.FILE), ("page.js", b"let a", FileKind.FILE), ("empty", b"", FileKind.FILE),
            ("Mozart.txt", b"M", FileKind.FILE),
        ],
    )
    def test_what_a_file_is(self, tmp_path: Path, name: str, begins: bytes, kind: FileKind) -> None:
        (tmp_path / name).write_bytes(begins)
        assert linux_game.what_it_is(tmp_path / name) is kind

    def test_what_is_no_file(self, tmp_path: Path) -> None:
        (tmp_path / "folder").mkdir()
        assert linux_game.what_it_is(tmp_path / "folder") is FileKind.NOTHING
        assert linux_game.what_it_is(tmp_path / "gone") is FileKind.NOTHING

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no such files")
    def test_a_pipe_is_never_waited_for(self, tmp_path: Path) -> None:
        import threading

        os.mkfifo(tmp_path / "README")
        said: list[object] = []

        def look() -> None:
            said.append((linux_game.what_it_is(tmp_path / "README"), linux_game._is_elf(tmp_path / "README")))

        threading.Thread(target=look, daemon=True).start()
        deadline = time.monotonic() + 5
        while not said and time.monotonic() < deadline:
            time.sleep(0.01)
        assert said == [(FileKind.NOTHING, False)]


# -- what another program is started with ---------------------------------------


class TestTheSettingsOfAnotherProgram:
    PACKED = "/tmp/.mount_GoldwiXYZ"

    def packed(self, **more: str) -> dict[str, str]:
        inside = f"{self.PACKED}/usr/lib/goldwing"
        return {
            "HOME": "/home/ann", "PATH": f"{self.PACKED}/usr/bin:/usr/bin:/bin",
            "LD_LIBRARY_PATH": inside, "APPDIR": self.PACKED, "APPIMAGE": "/home/ann/Goldwing.AppImage",
            "ARGV0": "./Goldwing.AppImage", "OWD": "/home/ann", "QT_PLUGIN_PATH": f"{inside}/PyQt6/Qt6/plugins",
            "XDG_DATA_DIRS": f"{self.PACKED}/usr/share:/usr/share", "_PYI_ARCHIVE_FILE": f"{inside}/goldwing",
            "DESKTOP_STARTUP_ID": "gnome-shell/1", **more,
        }

    def clean(self, **more: str) -> dict[str, str]:
        return outside.clean_environment(self.packed(**more), f"{self.PACKED}/usr/lib/goldwing")

    def test_what_the_package_set_is_gone(self) -> None:
        assert self.clean() == {"HOME": "/home/ann", "PATH": "/usr/bin:/bin", "XDG_DATA_DIRS": "/usr/share"}

    def test_what_was_there_before_is_put_back(self) -> None:
        clean = self.clean(LD_LIBRARY_PATH_ORIG="/opt/mine/lib", QT_QPA_PLATFORM="wayland")
        assert clean["LD_LIBRARY_PATH"] == "/opt/mine/lib"
        assert "LD_LIBRARY_PATH_ORIG" not in clean
        # The person's own word about Qt, which is for every program.
        assert clean["QT_QPA_PLATFORM"] == "wayland"

    def test_a_checkout_changes_nothing_of_the_persons(self) -> None:
        mine = {
            "LD_LIBRARY_PATH": "/opt/mine/lib", "LD_LIBRARY_PATH_ORIG": "/opt/old/lib",
            "QT_PLUGIN_PATH": "/opt/mine/plugins", "PATH": "/a", "PATH_ORIG": "/old", "SAVED_ORIG": "x",
        }
        assert outside.clean_environment(mine, "") == mine

    def test_only_the_library_path_has_one_kept_beside_it(self) -> None:
        clean = self.clean(EDITOR="vi", EDITOR_ORIG="ed")
        assert (clean["EDITOR"], clean["EDITOR_ORIG"]) == ("vi", "ed")

    @on_linux
    def test_what_goldwing_set_for_itself_is_not_passed_on(self, monkeypatch) -> None:
        monkeypatch.setenv("QT_NO_SYNTHESIZED_BOLD", "1")
        monkeypatch.setenv("GOLDWINGS_OWN", "1")
        assert "GOLDWINGS_OWN" not in outside.started_with()
        assert outside.started_with()["PATH"]


@on_linux
class TestOpeningSomethingElse:
    @pytest.fixture
    def desktop(self, tmp_path: Path, monkeypatch):
        """A real program called xdg-open, which writes down what it was given."""

        def make(answer: str) -> Path:
            tools = tmp_path / "tools"
            tools.mkdir()
            opener = tools / "xdg-open"
            opener.write_text(f'#!/bin/sh\necho "$1" > {tmp_path}/asked\nenv > {tmp_path}/env\n{answer}\n', encoding="utf-8")
            opener.chmod(0o755)
            began = {
                "PATH": f"{tools}:/usr/bin:/bin", "LD_LIBRARY_PATH": "/packed/lib", "APPDIR": "/packed", "HOME": "/home/ann"
            }
            monkeypatch.setattr(outside, "started_with", lambda: began)
            return tmp_path

        return make

    def test_it_is_asked_and_gets_clean_settings(self, desktop) -> None:
        place = desktop("exit 0")
        assert outside.open_outside("file:///media/ann/A%20DISC/a.txt")
        assert (place / "asked").read_text().strip() == "file:///media/ann/A%20DISC/a.txt"
        given = (place / "env").read_text()
        assert "HOME=/home/ann" in given and "/packed" not in given

    def test_nothing_that_opens_it_is_no(self, desktop) -> None:
        desktop("exit 3")
        assert not outside.open_outside("file:///a.xyz")

    def test_one_that_stays_open_is_yes(self, desktop) -> None:
        desktop("exec sleep 3")
        began = time.monotonic()
        assert outside.open_outside("file:///a.txt", wait=0.2)
        assert time.monotonic() - began < 2.5

    def test_no_such_program_is_no(self, monkeypatch, tmp_path: Path) -> None:
        monkeypatch.setattr(outside, "started_with", lambda: {"PATH": str(tmp_path)})
        assert not outside.open_outside("file:///a.txt")


# -- the window -------------------------------------------------------------------


def wait_for(done, qapp, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "waited too long"
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def handed(monkeypatch) -> list[tuple[str, str]]:
    """Everything that would have left Goldwing, and nothing that did."""
    from wti_player.ui import linux, main_window

    said: list[tuple[str, str]] = []

    def never(url) -> bool:
        raise AssertionError("Qt would start it with the settings of the package")

    monkeypatch.setattr(main_window.QDesktopServices, "openUrl", never)
    monkeypatch.setattr(outside, "open_outside", lambda address: said.append(("open", address)) or True)
    monkeypatch.setattr(linux, "show_in_files", lambda path, _bus, _otherwise: said.append(("show", str(path))))
    return said


@pytest.fixture
def window(qapp, handed):
    made = make()
    yield made
    made.close()


def says(window) -> str:
    return window.banner._label.text()


@on_linux
class TestTheGamePage:
    def test_a_windows_game_says_so_and_offers_nothing(self, window, game_disc: Path, handed) -> None:
        window.open_path(game_disc)
        assert window.stack.currentWidget() is window.game
        assert "needs Windows" in window.game.body.text()
        assert window.game.menu_button.isHidden()
        assert not window.game_menu_action.isEnabled()
        # Asked for all the same.
        window.open_game_menu_now()
        assert says(window) == strings.LINUX_MENU_NEEDS_WINDOWS
        assert handed == []

    def test_a_copy_on_the_shelf_opens_its_page_and_not_its_menu(self, window, game_disc, monkeypatch) -> None:
        from wti_player import shelf

        monkeypatch.setattr(shelf, "open_game_menu", lambda *_: pytest.fail("a Windows program was started"))
        window.open_shelf_entry(game_disc)
        assert window.stack.currentWidget() is window.game

    def test_a_windows_program_in_the_list_is_named_and_not_opened(self, window, game_disc, handed) -> None:
        window.open_path(game_disc)
        window.open_from_browser(game_disc / "setup.exe")
        assert says(window) == strings.runs_only_on_windows("setup.exe")
        assert handed == []

    @pytest.mark.parametrize("name", ["SETUP", "Setup.dat", "setup.exe."])
    def test_a_windows_program_by_another_name_is_not_opened_either(
        self, window, qapp, tmp_path, handed, name: str
    ) -> None:
        disc = a_disc(tmp_path / "disc")
        (disc / name).write_bytes(b"MZ\x90\0")
        window.open_path(disc)
        window.open_from_browser(disc / name)
        wait_for(lambda: bool(says(window)), qapp)
        assert says(window) == strings.runs_only_on_windows(name)
        assert handed == []

    def test_a_linux_version_that_has_gone_is_not_a_windows_menu(self, window, tmp_path, handed) -> None:
        disc = a_disc(tmp_path / "disc", "Foxtail.zip")
        window.open_path(disc)
        (disc / "Linux" / "Foxtail.zip").unlink()
        window.game.menu_button.click()
        assert says(window) == strings.LINUX_GAME_GONE
        assert handed == []

    def test_a_linux_program_in_the_list_is_shown_and_not_started(self, window, tmp_path, handed) -> None:
        disc = a_disc(tmp_path / "disc", "Foxtail.x86_64")
        window.open_path(disc)
        window.open_from_browser(disc / "Linux" / "Foxtail.x86_64")
        assert says(window) == strings.left_to_you("Foxtail.x86_64")
        assert handed == [("show", str(disc / "Linux" / "Foxtail.x86_64"))]

    def test_a_folder_is_shown_on_a_press_and_not_before(self, window, tmp_path, handed) -> None:
        disc = a_disc(tmp_path / "disc", "Foxtail.x86_64")
        window.open_path(disc)
        assert "needs Windows" not in window.game.body.text()
        assert window.game.menu_button.text() == window.game_menu_action.text() == strings.LINUX_GAME_SHOW
        assert handed == []
        window.game.menu_button.click()
        assert handed == [("show", str(disc / "Linux"))]

    @pytest.mark.parametrize(
        ("name", "said"),
        [("Foxtail-Linux.tar.gz", strings.LINUX_GAME_COPIED), ("Foxtail.AppImage", strings.LINUX_APPIMAGE_COPIED)],
    )
    def test_one_file_is_copied_and_shown_and_not_made_a_program(
        self, window, qapp, tmp_path, monkeypatch, handed, name: str, said: str
    ) -> None:
        from wti_player.ui import main_window

        downloads = tmp_path / "Downloads"
        monkeypatch.setattr(main_window.QStandardPaths, "writableLocation", lambda _which: str(downloads))
        window.open_path(a_disc(tmp_path / "disc", name))
        assert window.game.menu_button.text() == strings.LINUX_GAME_COPY
        window.game.menu_button.click()
        window.open_game_menu_now()  # The Disc menu's item, before the first copy has been heard of.
        wait_for(lambda: bool(handed), qapp)
        assert handed == [("show", str(downloads / name))]
        assert [path.name for path in downloads.iterdir()] == [name]
        assert not os.access(downloads / name, os.X_OK)
        assert says(window) == said
        assert window.game.menu_button.isEnabled()

    def test_a_record_that_names_a_linux_version(self, window, tmp_path) -> None:
        disc = a_disc(tmp_path / "disc", "game.dat")
        (disc / ".wti_meta.json").write_text(
            json.dumps({"schema": 1, "kind": "game", "title": "Foxtail", "id": "x", "game": {"linux_build": True}}),
            encoding="utf-8",
        )
        window.open_path(disc)
        assert "in a folder" in window.game.body.text()


@on_linux
class TestTheWindow:
    def test_a_file_a_folder_and_a_page_all_go_the_same_way(self, window, qapp, data_disc, handed) -> None:
        window.open_from_browser(data_disc / "README.TXT")
        window.open_licences()
        window.write_to_us()
        wait_for(lambda: len(handed) == 3, qapp)
        assert {how for how, _ in handed} == {"open"}
        assert any(address.endswith("/README.TXT") and address.startswith("file:///") for _, address in handed)
        assert ("open", f"mailto:{strings.SUPPORT_EMAIL}") in handed

    def test_what_nothing_opens_is_said(self, window, qapp, data_disc, monkeypatch) -> None:
        monkeypatch.setattr(outside, "open_outside", lambda _address: False)
        window.open_from_browser(data_disc / "README.TXT")
        wait_for(lambda: bool(says(window)), qapp)
        assert says(window) == strings.cannot_open_file("README.TXT")

    def test_a_name_that_is_not_utf_8_reaches_the_desktop_whole(self, window, qapp, tmp_path, handed) -> None:
        import urllib.parse

        written = os.fsencode(tmp_path) + b"/Le\xe9 #1 100%.txt"
        with open(written, "wb") as file:
            file.write(b"words")
        window.open_path(tmp_path)
        tree = window.browser._tree
        window.browser._on_activated(tree.topLevelItem(0), 0)
        wait_for(lambda: bool(handed), qapp)
        address = handed[0][1]
        assert urllib.parse.unquote_to_bytes(address.removeprefix("file://")) == written

    def test_a_pipe_on_a_disc_opens_nothing_and_stops_nothing(self, window, qapp, tmp_path, handed) -> None:
        (tmp_path / "words.txt").write_bytes(b"words")
        os.mkfifo(tmp_path / "README")
        window.open_path(tmp_path)
        window.open_from_browser(tmp_path / "README")
        wait_for(lambda: bool(says(window)), qapp)
        assert says(window) == strings.cannot_be_read("README")
        assert handed == []

    def test_the_file_manager_gets_the_name_whole_too(self, tmp_path) -> None:
        from wti_player.ui import linux

        asked: list = []
        path = tmp_path / os.fsdecode(b"Le\xe9.zip")
        linux.show_in_files(path, SimpleNamespace(ask=lambda call, _heard: asked.append(call)), lambda: None)
        assert asked[0].arguments[0][0].endswith("/Le%E9.zip")

    def test_a_new_version_leads_to_the_page(self, window, qapp, handed) -> None:
        release = SimpleNamespace(version="9.9.9", notes_url="https://github.com/x/y")
        window._offer_update(release)
        page = next(one for one in window._update_box.buttons() if one.text() == strings.UPDATE_PAGE)
        page.click()
        wait_for(lambda: bool(handed), qapp)
        assert handed == [("open", "https://github.com/x/y")]

    def test_the_menus_offer_what_there_is(self, window) -> None:
        offered = {
            item.text() for menu in window.menuBar().actions() for item in menu.menu().actions() if item.isVisible()
        }
        assert strings.HELP_LICENCES in offered
        assert strings.SOFTWARE_DECODING not in offered

    def test_images_in_capitals_are_offered_too(self, window, monkeypatch) -> None:
        from wti_player.ui import main_window

        asked: list[str] = []
        monkeypatch.setattr(
            main_window.QFileDialog, "getOpenFileName", lambda *given: asked.append(given[-1]) or ("", "")
        )
        window.choose_image()
        assert all(kind in asked[0] for kind in ("*.iso", "*.ISO", "*.Iso", "*.Img", "*.BIN"))

    def test_moving_the_pointer_brings_the_controls_back(self, window, feature_disc, qapp, monkeypatch) -> None:
        from wti_player.ui import linux

        window.show()
        window.open_path(feature_disc)
        window.engine.play()
        window.toggle_fullscreen()
        qapp.processEvents()
        window._hide_chrome()
        assert window.transport.isHidden()
        window._on_tick()
        assert window.transport.isHidden(), "nobody moved it"
        monkeypatch.setattr(linux, "QCursor", SimpleNamespace(pos=lambda: QPoint(-900, -900)))
        window._on_tick()
        assert window.transport.isHidden(), "it is on another screen"
        inside = window.frameGeometry().center()
        monkeypatch.setattr(linux, "QCursor", SimpleNamespace(pos=lambda: inside))
        window._on_tick()
        assert not window.transport.isHidden()

    def test_a_window_that_filled_the_desktop_does_so_again(self, window, feature_disc, qapp) -> None:
        window.showMaximized()
        window.open_path(feature_disc)
        for _ in range(2):
            window.toggle_fullscreen()
            qapp.processEvents()
        assert window.isMaximized()

    def test_a_file_manager_that_cannot_point_at_a_file_opens_the_folder(self, qapp, monkeypatch, tmp_path) -> None:
        opened: list[str] = []
        monkeypatch.setattr(outside, "open_outside", lambda address: opened.append(address) or True)
        window = make()
        try:
            window._linux.bus = SimpleNamespace(ask=lambda _call, heard: heard(None))
            (tmp_path / "game.zip").write_bytes(b"")
            window._show_in_files(tmp_path / "game.zip")
            wait_for(lambda: bool(opened), qapp)
            assert opened == [bytes(QUrl.fromLocalFile(str(tmp_path)).toEncoded()).decode()]
        finally:
            window.close()


@on_linux
def test_every_weight_is_there_before_qt_looks() -> None:
    """Asked in a program of its own: Qt looks once, and this one has looked."""
    import subprocess

    ask = (
        "import sys\nfrom PyQt6.QtWidgets import QApplication\nfrom wti_player.ui import theme\n"
        "app = QApplication(sys.argv)\nreport = theme.load_fonts()\n"
        "from PyQt6.QtGui import QFontDatabase\n"
        "print(report.complete, 'Light' in QFontDatabase.styles('Outfit'), 'Medium' in QFontDatabase.styles('Outfit'))"
    )
    said = subprocess.run(
        [sys.executable, "-c", ask], capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=60, check=False,
    )
    assert said.stdout.split() == ["True", "True", "True"], said.stderr
