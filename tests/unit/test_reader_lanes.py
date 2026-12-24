"""Review, 28 Aug 2026: a disc read starting must not drop a menu read in flight."""

from __future__ import annotations

import subprocess
import sys
import threading

import pytest

pytest.importorskip("PyQt6.QtCore")

from PyQt6.QtCore import QThreadPool

from wti_player import errands, repairs
from wti_player.optical.reader import ThreadedReader


@pytest.fixture(autouse=True, params=[True, False], ids=["repaired", "as it was"])
def _both_ways(request, monkeypatch) -> None:
    """With the repairs a read has a thread of its own. Without them Qt's pool does it."""
    monkeypatch.setattr(repairs, "ON", request.param)


def _finish() -> None:
    assert QThreadPool.globalInstance().waitForDone(5000)
    for thread in threading.enumerate():
        if thread.name == "goldwing-errand":
            thread.join(5)
            assert not thread.is_alive()


def _drain(qapp) -> None:
    _finish()
    for _ in range(20):
        qapp.processEvents()


def test_a_menu_read_survives_a_disc_read_started_after_it(qapp, tmp_path) -> None:
    reader = ThreadedReader()
    delivered: list[tuple[str, object]] = []
    reader.run("dvd menu", lambda: "THE MENU", lambda answer: delivered.append(("menu", answer)))
    reader.read(tmp_path, "DISC", lambda profile: delivered.append(("disc", profile.label)))
    _drain(qapp)
    kinds = sorted(kind for kind, _ in delivered)
    assert kinds == ["disc", "menu"], delivered
    assert ("menu", "THE MENU") in delivered


def test_a_second_menu_read_still_replaces_the_first(qapp) -> None:
    reader = ThreadedReader()
    delivered: list[object] = []
    reader.run("one", lambda: "first", delivered.append)
    reader.run("two", lambda: "second", delivered.append)
    _drain(qapp)
    assert delivered == ["second"]


def test_cancel_forgets_both_lanes(qapp, tmp_path) -> None:
    reader = ThreadedReader()
    delivered: list[object] = []
    reader.run("menu", lambda: "menu", delivered.append)
    reader.read(tmp_path, "DISC", lambda profile: delivered.append(profile.label))
    reader.cancel()
    _drain(qapp)
    assert delivered == []


@pytest.mark.skipif(sys.platform != "darwin", reason="Windows hands every answer over, as it always has")
def test_a_forgotten_read_says_nothing_to_a_window_that_has_gone(qapp, tmp_path) -> None:
    reader = ThreadedReader()
    go, said = threading.Event(), []
    reader._bridge.ran.connect(lambda *answer: said.append(answer))
    reader.run("slow", lambda: go.wait(10), lambda _answer: said.append("done"))
    reader.cancel()
    go.set()
    _drain(qapp)
    assert said == []


def test_a_reader_that_was_closed_has_nobody_to_tell(qapp) -> None:
    """Not even when the read is over at that very moment, with its answer in hand."""
    if not repairs.ON:
        pytest.skip("without the repairs Qt's pool is waited for")
    reader = ThreadedReader()
    said: list[object] = []
    reader._errands._back.connect(lambda *answer: said.append(answer))

    def work() -> str:
        reader._errands.stop_listening()
        return "an answer"

    reader.run("slow", work, said.append)
    _drain(qapp)
    assert said == []
    reader.close()
    assert reader._errands.over


@pytest.mark.skipif(sys.platform != "darwin", reason="Windows does the work it was given, as it always has")
def test_a_read_forgotten_before_it_began_is_never_begun(qapp, monkeypatch) -> None:
    if repairs.ON:
        # Nothing queues here, so the thread itself is what is slow to start.
        held: list[threading.Thread] = []
        monkeypatch.setattr(errands.threading.Thread, "start", lambda thread: held.append(thread))
        begun: list[int] = []
        reader = ThreadedReader()
        reader.run("slow to start", lambda: begun.append(1), lambda _answer: None)
        reader.cancel()
        assert len(held) == 1
        held[0].run()
        assert begun == []
        return
    pool = QThreadPool.globalInstance()
    lanes, go, began = pool.maxThreadCount(), threading.Event(), []
    pool.setMaxThreadCount(1)
    try:
        reader = ThreadedReader()
        reader.run("in the way", lambda: go.wait(10), lambda _answer: None)
        reader.run("behind it", lambda: began.append(1), lambda _answer: None)
        reader.cancel()
        go.set()
        assert pool.waitForDone(5000)
    finally:
        pool.setMaxThreadCount(lanes)
    assert began == []


def test_a_read_that_never_ends_does_not_keep_the_program_running() -> None:
    if not repairs.ON:
        pytest.skip("without the repairs a program waits for the read it began")
    script = """
import sys, threading, time
from PyQt6.QtCore import QCoreApplication, QTimer
from wti_player import repairs
repairs.ON = True
from wti_player.optical.reader import ThreadedReader
application = QCoreApplication([])
reader = ThreadedReader()
reader.run("a stuck drive", lambda: time.sleep(60), print)
QTimer.singleShot(200, reader.cancel)
QTimer.singleShot(300, application.quit)
sys.exit(application.exec())
"""
    done = subprocess.run([sys.executable, "-c", script], timeout=30, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, "")
