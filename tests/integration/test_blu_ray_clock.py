"""The time on a Blu-ray, asked of the real engine and compared with the wall.

libvlc reads a film like this one, small and on a fast disk, to its end before
the first picture is up, and at first gives that for the time. A film can start
late on a busy computer, but never early. So the clock may be behind the wall
here, and what this asks is that it is not ahead.
"""

from __future__ import annotations

import time

import pytest

from tests.integration.test_vlc_engine import wait_for_playing, wait_until
from tests.rest import rest
from wti_player import repairs
from wti_player.engine.base import MediaTarget

pytestmark = [
    pytest.mark.engine,
    pytest.mark.media,
    pytest.mark.skipif(not repairs.ON, reason="the repairs are off, so the time is libvlc's own"),
]

#: Its clock moves in steps of one second, and half of one is allowed for.
STEP_AND_A_HALF = 1500


def is_never_early(engine, place: int, seconds: float) -> None:
    began, before = time.monotonic(), 0
    while (passed := time.monotonic() - began) < seconds:
        rest(0.2)
        now = engine.position_ms
        assert now <= place + (time.monotonic() - began) * 1000 + STEP_AND_A_HALF, (
            f"{now} ms, {passed:.1f} s after {place} ms"
        )
        assert now // 1000 >= before // 1000 or before - now > STEP_AND_A_HALF, "it wavers"
        before = now


def test_a_film_that_begins_is_at_its_beginning(engine, feature_disc) -> None:
    engine.open(MediaTarget.blu_ray(feature_disc))
    is_never_early(engine, 0, 5.0)
    assert wait_until(lambda: engine.position_ms > 4000, 25), "and then it goes on"


def test_a_jump_goes_where_it_was_sent(engine, feature_disc) -> None:
    engine.open(MediaTarget.blu_ray(feature_disc))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.duration_ms > 10_000)
    engine.seek(4000)
    is_never_early(engine, 4000, 4.0)
    assert engine.position_ms > 2000
