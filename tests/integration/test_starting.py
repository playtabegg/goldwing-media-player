"""The whole program, started the way a person starts it.

Every other test makes its own window. This one goes through ``app.main``, with
the engine and the Qt that are here, and says so when something on the way is
not in an older one of them.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtWidgets")

ROOT = Path(__file__).resolve().parents[2]


#: A program of its own, because there is one QApplication in each.
PROGRAM = """
import sys
from pathlib import Path

from PyQt6.QtCore import QSettings, QTimer
from PyQt6.QtWidgets import QApplication

# Not the settings of whoever runs this.
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, sys.argv[1])

from wti_player import app

seen = []

class Application(QApplication):
    def exec(self):
        QTimer.singleShot(500, look)
        return QApplication.exec()

def look():
    %s
    seen.extend(type(w).__name__ for w in QApplication.topLevelWidgets() if w.isVisible())
    for window in QApplication.topLevelWidgets():
        window.close()
    QTimer.singleShot(0, QApplication.quit)

import PyQt6.QtWidgets
PyQt6.QtWidgets.QApplication = Application
code = app.main([])
print(code, seen)
"""


def start(settings: Path, first: str = "pass") -> subprocess.CompletedProcess:
    done = subprocess.run(
        [sys.executable, "-c", PROGRAM % first, str(settings)],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert done.stdout.strip().endswith("0 ['MainWindow']"), done.stdout + done.stderr[-3000:]
    assert "Traceback" not in done.stderr
    assert done.returncode == 0
    return done


@pytest.mark.engine
def test_it_opens_a_window_and_closes_again(engine, tmp_path) -> None:
    start(tmp_path)


@pytest.mark.engine
def test_it_waits_a_moment_for_a_check_that_is_reading_certificates(engine, tmp_path) -> None:
    # What a check does then and the end of a program do not go together.
    check = "import time; app_check = lambda: (time.sleep(0.5), print('it was let finish'))"
    done = start(
        tmp_path,
        check + "; [w.check_for_updates(check=app_check) for w in QApplication.topLevelWidgets() if type(w).__name__ == 'MainWindow']",
    )
    assert "it was let finish" in done.stdout
