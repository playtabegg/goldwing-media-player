"""The check, from a menu click to a sentence, off the interface thread.

:class:`UpdateCheck` runs :func:`check_for_update` on a worker and reports
on the interface thread. A generation counter drops any answer that arrives
after :meth:`cancel` (the window closed) or after a newer click. Nothing is
kept between checks.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from .. import repairs, strings
from .apply import launch_installer
from .check import Outcome, check_for_update
from .download import DownloadProblem, download_installer
from .feed import Release, Stopped, fetch_bytes
from .keys import trusted_keys
from .verify import is_ours

OnOutcome = Callable[[Outcome], None]


_FALLBACK_POOL: QThreadPool | None = None


def _pool() -> QThreadPool:
    global _FALLBACK_POOL
    pool = QThreadPool.globalInstance()
    if pool is not None:
        return pool
    if _FALLBACK_POOL is None:
        _FALLBACK_POOL = QThreadPool()
    return _FALLBACK_POOL
OnInstalled = Callable[[str], None]


#: Every one ever made, which is one to a window. A worker answers to it, and a
#: network may take longer to answer than a person takes to quit. A worker also
#: asks first whether it was cancelled: when the program ends, Qt takes these
#: apart as well, and speaking to one then takes the program down.
_kept: list[UpdateCheck] = []


class UpdateCheck(QObject):
    _checked = pyqtSignal(object, int)
    _downloaded = pyqtSignal(object, int)
    _progressed = pyqtSignal(int, int, int)

    def __init__(self, parent: QObject | None = None) -> None:
        # Not the window's own, or it would be gone with the window.
        super().__init__(None if repairs.ON else parent)
        if repairs.ON:
            _kept.append(self)
        self._generation = 0
        self._on_outcome: OnOutcome | None = None
        self._on_installed: OnInstalled | None = None
        self._on_progress: Callable[[int, int], None] | None = None
        self._checked.connect(self._deliver)
        self._downloaded.connect(self._deliver_download)
        self._progressed.connect(self._deliver_progress)
        self.busy = False
        self._checking: threading.Thread | None = None

    def start(self, on_outcome: OnOutcome, *, check: Callable[[], Outcome] | None = None) -> None:
        """Run one check. A second click while one runs is ignored."""
        if self.busy:
            return
        self.busy = True
        self._generation += 1
        generation = self._generation
        self._on_outcome = on_outcome
        work = check or check_for_update
        signal = self._checked
        owner = self
        if check is None and repairs.ON:

            def fetch(url: str, cap: int) -> bytes:
                if owner._generation != generation:
                    raise Stopped("The check was stopped.")
                return fetch_bytes(url, cap)

            def work() -> Outcome:
                return check_for_update(fetch=fetch)

        class _Job(QRunnable):
            def run(self) -> None:
                try:
                    outcome = work()
                except Exception:
                    outcome = Outcome(strings.UPDATE_UNEXPECTED)
                if repairs.ON and owner._generation != generation:
                    return
                signal.emit(outcome, generation)

        job = _Job()
        if repairs.ON:
            # Qt waits for its own pool when a program ends, however long that
            # takes. For this one, :meth:`wait` does, and not for long.
            self._checking = threading.Thread(target=job.run, name="goldwing-update-check", daemon=True)
            self._checking.start()
            return
        job.setAutoDelete(True)
        _pool().start(job)

    def install(self, release: Release, on_installed: OnInstalled, on_progress: Callable[[int, int], None] | None = None) -> None:
        """Download, verify twice, hand to the installer. Off-thread; the
        answer is one sentence, or the Player quits for the installer.

        ``on_progress(done, total)`` hears how far the download is, about once
        a megabyte. :meth:`cancel` stops it: the read ends at its next piece
        and what was fetched is thrown away."""
        if self.busy:
            return
        if sys.platform == "darwin":
            # Nothing is fetched. A Mac runs a new version only when Apple has
            # signed for it, and what the feed names is a Windows installer.
            on_installed(strings.UPDATE_NOT_ON_A_MAC)
            return
        if sys.platform == "linux":
            # Nor here: the new Goldwing is one file, on the release's own page.
            on_installed(strings.UPDATE_NOT_ON_LINUX)
            return
        self.busy = True
        self._generation += 1
        generation = self._generation
        self._on_installed = on_installed
        self._on_progress = on_progress
        signal = self._downloaded
        progressed = self._progressed
        owner = self
        pubs = trusted_keys()

        self._pending_release = release

        class _Job(QRunnable):
            def run(self) -> None:
                folder: Path | None = None
                try:
                    folder = Path(tempfile.mkdtemp(prefix="wti-player-update-"))
                    told = [0]

                    def progress(done: int, total: int) -> None:
                        if repairs.ON and owner._generation != generation:
                            return
                        # About once a megabyte, and at the end: a signal a piece would flood the window.
                        if done - told[0] >= 1024 * 1024 or (total and done >= total):
                            told[0] = done
                            progressed.emit(done, total, generation)

                    path = download_installer(release, folder, pubs, progress=progress, stop=lambda: owner._generation != generation)
                    if not is_ours(path):
                        answer: object = strings.UPDATE_NOT_OURS
                    else:
                        answer = path
                except Stopped:
                    # Nobody is waiting: the delivery below is stale, and the folder goes with it.
                    answer = ""
                except DownloadProblem as problem:
                    answer = str(problem)
                except Exception:
                    answer = strings.UPDATE_UNEXPECTED
                if not isinstance(answer, Path) and folder is not None:
                    shutil.rmtree(folder, ignore_errors=True)
                if repairs.ON and owner._generation != generation:
                    _discard(answer)
                    return
                signal.emit(answer, generation)

        job = _Job()
        job.setAutoDelete(True)
        _pool().start(job)

    def cancel(self) -> None:
        """Drop whatever is in flight. Called when the window closes, and by Cancel on a download."""
        self._generation += 1
        self._on_outcome = None
        self._on_installed = None
        self._on_progress = None
        self.busy = False

    def wait(self, seconds: float) -> None:
        """Before the program ends: up to this long, for a check still at work.

        A program that ends takes the library for https apart, and a thread that
        is reading certificates with it at that moment takes the program down.
        One that is still there after a second waits for the network, and that
        does no harm."""
        self.cancel()
        if self._checking is not None:
            self._checking.join(seconds)

    def _deliver_progress(self, done: int, total: int, generation: int) -> None:
        if generation == self._generation and self._on_progress is not None:
            self._on_progress(done, total)

    def _deliver(self, outcome: object, generation: int) -> None:
        if generation != self._generation:
            return
        self.busy = False
        callback, self._on_outcome = self._on_outcome, None
        if callback is not None and isinstance(outcome, Outcome):
            callback(outcome)

    def _deliver_download(self, answer: object, generation: int) -> None:
        if generation != self._generation:
            # The window closed, or another check began, while this one was
            # downloading. Nobody will run the installer, so it does not stay
            # in the temp folder (audit of 8 Sep 2026, PLAYERUX-21).
            _discard(answer)
            return
        self.busy = False
        callback, self._on_installed = self._on_installed, None
        if callback is None:
            _discard(answer)
            return
        if isinstance(answer, Path):
            release = getattr(self, "_pending_release", None)
            args = release.args if release is not None else ()
            try:
                launch_installer(answer, args)
            except OSError:
                callback(strings.UPDATE_COULD_NOT_START)
                return
            callback(strings.UPDATE_INSTALLING)
            return
        callback(str(answer))


def _discard(answer: object) -> None:
    """Remove a downloaded installer's folder. Anything that is not one is left alone."""
    if isinstance(answer, Path) and answer.parent.name.startswith("wti-player-update-"):
        shutil.rmtree(answer.parent, ignore_errors=True)
