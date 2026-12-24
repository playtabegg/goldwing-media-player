"""Keeping the diagnostics log to a size that cannot matter.

libvlc and the libraries inside it write to a ``FILE*`` or straight to
standard error, so nothing here can count what goes by. Something that repeats
itself without stopping writes tens of megabytes a second, and a log left on
overnight would fill the disk.

So the file is looked at once a second, and cut down when it has grown too
big. Every handle on it was opened to append, which means each one writes at
wherever the end of the file is now: the file can be made shorter underneath
them, and they carry on. A pipe with somebody reading it would keep a stricter
count, and would also stop the film whenever the reader fell behind.

What is kept is the start, which says what was opened and with what, and the
end, which says what happened last.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

#: The size that gets a log cut down.
LIMIT = 20 * 1024 * 1024

#: How much of each end is kept.
KEEP = 1024 * 1024

#: How often to look, in seconds.
EVERY = 1.0

LEFT_OUT = b"\n--- the log grew too long, and the middle of it was left out ---\n"

_watched: set[Path] = set()


def keep_small(path: Path) -> None:
    """Keep ``path`` under about :data:`LIMIT` for as long as the program runs."""
    if path in _watched:
        return
    _watched.add(path)
    threading.Thread(target=_watch, args=(path,), name="goldwing-log", daemon=True).start()


def _watch(path: Path) -> None:
    while True:
        trim(path)
        time.sleep(EVERY)


def trim(path: Path) -> bool:
    """Cut ``path`` down if it is over the limit. True when it was.

    What is written between the reading and the cutting is lost. Never raises:
    a log is not worth a problem of its own.
    """
    try:
        size = path.stat().st_size
        if size <= LIMIT:
            return False
        with path.open("rb") as log:
            start = log.read(KEEP)
            log.seek(max(KEEP, size - KEEP))
            end = log.read(KEEP)
        # Whole lines. A start that was cut before ends with the same note.
        start = start[: start.rfind(b"\n") + 1]
        end = end[end.find(b"\n") + 1 :]
        os.truncate(path, 0)
        with path.open("ab") as log:
            log.write(start + LEFT_OUT + end)
        return True
    except OSError:
        return False


__all__ = ["keep_small", "trim"]
