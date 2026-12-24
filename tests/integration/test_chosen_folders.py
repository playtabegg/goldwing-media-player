"""The real engine, given what was read from the folder a person chose.

A Blu-ray can be opened by its own folder or by the BDMV folder inside it, and
libbluray only knows the first. Skips without a VLC runtime and the fixtures.
"""

from __future__ import annotations

import pytest

from wti_player import repairs
from wti_player.engine.base import MediaTarget
from wti_player.optical.identify import identify

from .test_vlc_engine import wait_for_playing, wait_until

pytestmark = [pytest.mark.engine, pytest.mark.media]


@pytest.mark.parametrize("inside", ["", "BDMV"])
def test_a_blu_ray_plays_from_either_folder(engine, feature_disc, monkeypatch, inside: str) -> None:
    monkeypatch.setattr(repairs, "ON", True)
    engine.open(MediaTarget.blu_ray(identify(feature_disc / inside).root))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.position_ms > 0)
    assert engine.titles()
