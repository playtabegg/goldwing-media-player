"""Waiting, the way the machine under test needs it done.

libvlc's Mac video output asks the main thread to put its picture up and waits
for the answer. A test that sleeps on the main thread never gives one, so the
film it is waiting for never starts. In the Player the event loop answers; in
a test this does. On Windows it is ``time.sleep`` and nothing else.
"""

from __future__ import annotations

import sys
import time


def rest(seconds: float) -> None:
    if sys.platform != "darwin":
        time.sleep(seconds)
        return
    from wti_player.engine.lane import turn_main_loop

    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        turn_main_loop(min(0.02, left))
