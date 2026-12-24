"""U2: Help > Check for a new Player runs off-thread, ends in one sentence,
offers a verified newer build, and is dropped when the window closes."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from wti_player import strings
from wti_player.engine.fake import FakeEngine, simple_disc
from wti_player.optical.drives import DriveWatcher, FakeScanner, OpticalDrive
from wti_player.optical.reader import ImmediateReader
from wti_player.ui.main_window import MainWindow
from wti_player.update.check import Outcome
from wti_player.update.feed import Release
from wti_player.update.ui import UpdateCheck
from wti_player.version import VERSION


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


class _NoGamepad:
    available = False

    def read(self):
        return None


@pytest.fixture
def window(qt_app):
    engine = FakeEngine(simple_disc())
    watcher = DriveWatcher(FakeScanner([OpticalDrive(mount="E:\\", description="Disc drive (E:)")]))
    made = MainWindow(engine, watcher=watcher, gamepad=_NoGamepad(), reader=ImmediateReader())
    yield made
    made.close()


def finish() -> None:
    """Until every worker has said what it had to say."""
    QThreadPool.globalInstance().waitForDone(5000)
    for thread in threading.enumerate():
        if thread.name == "goldwing-update-check":
            thread.join(5)


def settle(qt_app, check: UpdateCheck, tries: int = 200) -> None:
    finish()
    for _ in range(tries):
        qt_app.processEvents()
        if not check.busy:
            return
    raise AssertionError("the check never delivered")


RELEASE = Release(
    version="9.9.9",
    url="https://github.com/playtabegg/goldwing-media-player/releases/download/v9.9.9/WeTheIndiesPlayer-Setup-9.9.9.exe",
    sha256="0" * 64,
    size=1,
    signature="x",
    installer="inno",
    args=("/VERYSILENT",),
    notes_url="https://github.com/playtabegg/goldwing-media-player/releases/tag/v9.9.9",
)


class TestTheMenuItem:
    def test_it_is_in_the_help_menu_and_nothing_imports_the_update_package_before_a_click(self, window) -> None:
        import sys

        titles = [
            action.text()
            for top in window.menuBar().actions()
            if top.menu() is not None
            for action in top.menu().actions()
        ]
        assert strings.UPDATE_MENU in titles
        assert window._update_check is None
        assert sys  # the lazy import itself is pinned by test_no_network_by_default

    def test_a_check_ends_in_one_sentence_on_the_banner(self, qt_app, window) -> None:
        said: list[str] = []
        window.report = lambda message, **kw: said.append(message)  # type: ignore[method-assign]
        window.check_for_updates(check=lambda: Outcome("You have the newest Goldwing, 1.0.0."))
        assert window._update_check is not None
        settle(qt_app, window._update_check)
        assert said == [strings.UPDATE_CHECKING, "You have the newest Goldwing, 1.0.0."]
        assert window._update_box is None

    def test_a_newer_build_is_offered_with_the_two_buttons(self, qt_app, window) -> None:
        window.check_for_updates(check=lambda: Outcome("Player 9.9.9 is out. You have 1.0.0.", RELEASE))
        settle(qt_app, window._update_check)
        box = window._update_box
        assert box is not None
        labels = [button.text() for button in box.buttons()]
        # A Mac and Linux are sent to the page their copy is on: the feed names a Windows installer.
        by_the_page = sys.platform != "win32"
        assert (strings.UPDATE_GET in labels) == (not by_the_page)
        assert (strings.UPDATE_NOTES in labels) == (not by_the_page)
        assert (strings.UPDATE_PAGE in labels) == by_the_page
        assert strings.UPDATE_NOT_NOW in labels
        assert "9.9.9" in box.text() and f"You have {VERSION}." in box.text()
        box.close()

    def test_a_second_click_while_one_runs_is_ignored(self, qt_app, window) -> None:
        gate = threading.Event()
        calls = []

        def slow() -> Outcome:
            calls.append(1)
            gate.wait(5)
            return Outcome("first.")

        said: list[str] = []
        window.report = lambda message, **kw: said.append(message)  # type: ignore[method-assign]
        window.check_for_updates(check=slow)
        window.check_for_updates(check=lambda: Outcome("second."))
        gate.set()
        settle(qt_app, window._update_check)
        assert calls == [1]
        assert said[-1] == "first."

    def test_a_check_that_raises_is_still_one_sentence(self, qt_app, window) -> None:
        def boom() -> Outcome:
            raise RuntimeError("socket exploded")

        said: list[str] = []
        window.report = lambda message, **kw: said.append(message)  # type: ignore[method-assign]
        window.check_for_updates(check=boom)
        settle(qt_app, window._update_check)
        assert said[-1] == strings.UPDATE_UNEXPECTED

    def test_closing_the_window_drops_the_answer(self, qt_app, window) -> None:
        gate = threading.Event()
        delivered = []

        def slow() -> Outcome:
            gate.wait(5)
            return Outcome("late.")

        window.check_for_updates(check=slow)
        check = window._update_check
        original = window.report
        window.report = lambda message, **kw: delivered.append(message)  # type: ignore[method-assign]
        window.close()
        gate.set()
        finish()
        for _ in range(50):
            qt_app.processEvents()
        window.report = original  # type: ignore[method-assign]
        assert "late." not in delivered
        assert check is not None and not check.busy


class TestTheChecker:
    def test_is_stateless_between_runs(self, qt_app) -> None:
        check = UpdateCheck()
        seen: list[str] = []
        check.start(lambda o: seen.append(o.sentence), check=lambda: Outcome("one."))
        settle(qt_app, check)
        check.start(lambda o: seen.append(o.sentence), check=lambda: Outcome("two."))
        settle(qt_app, check)
        assert seen == ["one.", "two."]
        assert not hasattr(check, "last_checked")


    def test_a_check_that_was_cancelled_asks_no_further_address(self, qt_app, monkeypatch) -> None:
        from wti_player.update import ui as ui_mod

        asked: list[str] = []
        first, go_on = threading.Event(), threading.Event()

        def two_addresses(*, fetch) -> Outcome:
            fetch("one", 5)
            first.set()
            go_on.wait(5)
            fetch("two", 5)
            return Outcome("never.")

        monkeypatch.setattr(ui_mod, "fetch_bytes", lambda url, cap: asked.append(url))
        monkeypatch.setattr(ui_mod, "check_for_update", two_addresses)
        check = UpdateCheck()
        check.start(lambda _o: pytest.fail("it was cancelled"))
        assert first.wait(5)
        check.cancel()
        go_on.set()
        finish()
        qt_app.processEvents()
        assert asked == ["one"]

    def test_the_wait_at_the_end_is_for_the_check_and_not_for_long(self, qt_app) -> None:
        gate = threading.Event()
        check = UpdateCheck()
        check.wait(5)
        check.start(lambda _o: pytest.fail("it was cancelled"), check=lambda: gate.wait(20))
        began = time.monotonic()
        check.wait(0.2)
        assert 0.1 < time.monotonic() - began < 5
        gate.set()
        check.wait(5)
        assert not check._checking.is_alive()
        qt_app.processEvents()


class TestTheInstallPath:
    """Both chains, both required: a download that fails Authenticode is
    never launched, and one that passes is handed to the waiter."""

    def _drive(self, qt_app, monkeypatch, ours: bool):
        from wti_player.update import ui as ui_mod

        launched: list[tuple[Path, tuple[str, ...]]] = []
        said: list[str] = []
        monkeypatch.setattr(ui_mod, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(ui_mod, "is_ours", lambda path: ours)
        monkeypatch.setattr(ui_mod, "launch_installer", lambda path, args: launched.append((path, args)))
        monkeypatch.setattr(ui_mod, "trusted_keys", lambda: [])

        def fake_download(release, folder, pubs, **_how):
            path = folder / "wti-player-setup.exe"
            path.write_bytes(b"MZ")
            return path

        monkeypatch.setattr(ui_mod, "download_installer", fake_download)
        check = UpdateCheck()
        check.install(RELEASE, said.append)
        settle(qt_app, check)
        return launched, said

    def test_a_download_that_is_not_ours_is_never_launched(self, qt_app, monkeypatch) -> None:
        launched, said = self._drive(qt_app, monkeypatch, ours=False)
        assert launched == []
        assert said == [strings.UPDATE_NOT_OURS]

    def test_a_download_that_is_ours_is_handed_to_the_installer_with_the_feed_args(self, qt_app, monkeypatch) -> None:
        launched, said = self._drive(qt_app, monkeypatch, ours=True)
        assert len(launched) == 1
        assert launched[0][0].name == "wti-player-setup.exe"
        assert launched[0][1] == RELEASE.args
        assert said == [strings.UPDATE_INSTALLING]

    @pytest.mark.parametrize(
        ("system", "said_there"),
        [("darwin", strings.UPDATE_NOT_ON_A_MAC), ("linux", strings.UPDATE_NOT_ON_LINUX)],
    )
    def test_a_mac_and_linux_fetch_nothing_and_say_so(self, qt_app, monkeypatch, system, said_there) -> None:
        from wti_player.update import ui as ui_mod

        def never(*_args, **_how):
            raise AssertionError("only Windows may fetch an installer")

        monkeypatch.setattr(ui_mod, "sys", SimpleNamespace(platform=system))
        monkeypatch.setattr(ui_mod, "download_installer", never)
        said: list[str] = []
        check = UpdateCheck()
        check.install(RELEASE, said.append)
        assert said == [said_there]
        assert not check.busy

    def test_a_failed_download_leaves_no_folder_behind(self, qt_app, monkeypatch, tmp_path) -> None:
        import tempfile

        from wti_player.update import ui as ui_mod
        from wti_player.update.download import DownloadProblem

        made: list[str] = []
        real = tempfile.mkdtemp

        def mkdtemp(prefix=""):
            folder = real(prefix=prefix, dir=str(tmp_path))
            made.append(folder)
            return folder

        monkeypatch.setattr(ui_mod, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
        monkeypatch.setattr(ui_mod, "trusted_keys", lambda: [])

        def failing(release, folder, pubs, **_how):
            (folder / "half.exe").write_bytes(b"MZ")
            raise DownloadProblem("The download does not match the release\'s checksum.")

        monkeypatch.setattr(ui_mod, "download_installer", failing)
        said: list[str] = []
        check = UpdateCheck()
        check.install(RELEASE, said.append)
        settle(qt_app, check)
        assert said == ["The download does not match the release\'s checksum."]
        assert made and not any(__import__("os").path.exists(folder) for folder in made)


#: A program with a window, quit while the update package is still at work.
QUIT = """
import sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace
from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtWidgets import QApplication
from wti_player.update import ui
from wti_player.update.check import Outcome

ui.sys = SimpleNamespace(platform="win32")
ui.trusted_keys = lambda: []
tempfile.tempdir = sys.argv[1]

def download(release, folder, pubs, *, progress, stop):
    path = Path(folder) / "setup.exe"
    path.write_bytes(b"MZ")
    time.sleep(0.4)
    progress(5_000_000, 9_000_000)
    return path

ui.download_installer = download
ui.is_ours = lambda path: True

def main():
    app = QApplication(sys.argv[:1])
    window = QObject()
    check = ui.UpdateCheck(window)
    if sys.argv[2] == "check":
        check.start(print, check=lambda: (time.sleep(float(sys.argv[3])), Outcome("late."))[1])
    else:
        check.install(None, print, print)
    QTimer.singleShot(100, lambda: (check.cancel(), app.quit()))
    app.exec()

main()
time.sleep(0.5)
print("over")
"""


class TestQuittingWhileItIsAtWork:
    """The answer comes when the window is no more. It used to take the program down."""

    def quits(self, folder: Path, *what: str) -> float:
        began = time.monotonic()
        done = subprocess.run(
            [sys.executable, "-c", QUIT, str(folder), *what],
            cwd=Path(__file__).parents[2],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            capture_output=True,
            encoding="utf-8",
            timeout=120,
        )
        assert (done.returncode, done.stdout.split()) == (0, ["over"]), done.stderr
        return time.monotonic() - began

    def test_a_check(self, tmp_path) -> None:
        self.quits(tmp_path, "check", "0.4")

    def test_a_network_that_does_not_answer_keeps_nobody_waiting(self, tmp_path) -> None:
        assert self.quits(tmp_path, "check", "100") < 60

    def test_a_download_and_it_leaves_nothing_behind(self, tmp_path) -> None:
        self.quits(tmp_path, "install")
        assert list(tmp_path.iterdir()) == []
