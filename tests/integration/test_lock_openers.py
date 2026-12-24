"""Linux: Goldwing never loads a library that opens locked discs.

Stand-ins for the four of them are made here. Each leaves a mark the moment it
is loaded, and does nothing else. They are put in every way a system could offer
them, with the distribution's own full VLC beside them, and then Goldwing's
engine is given a locked Blu-ray and a DVD. Goldwing's own refusal of such discs
is left out on purpose: this asks what the engine does by itself.

The distribution's VLC is given the same discs first. It has to trip the
stand-ins, or the trial proves nothing and is skipped with those words. To run
it:  sudo apt install vlc gcc  and then  xvfb-run -a python -m pytest

Two tests put the stand-ins into /usr/local/lib and take them out again. They
run only where GOLDWING_MAY_CHANGE_THIS_SYSTEM is set, on a machine that is
there for trying things.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = Path("/usr/lib/x86_64-linux-gnu")
SHARED = Path("/usr/local/lib")
STAND_INS = ("libdvdcss.so.2", "libaacs.so.0", "libbdplus.so.0", "libmmbd.so.0")

pytestmark = [
    pytest.mark.engine,
    pytest.mark.media,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux lends libraries like this"),
]

#: The first argument says whose engine. The rest are addresses to open.
PROGRAM = """
import os, sys, time

if sys.argv[1] == "ours":
    from wti_player.engine.libvlc_loader import load_vlc, loaded_from, strangers
    vlc = load_vlc()
    home = loaded_from()
else:
    import vlc
instance = vlc.Instance(["--intf=dummy", "--vout=dummy", "--aout=dummy", "--quiet"])
for address in sys.argv[2:]:
    player = instance.media_player_new()
    media = instance.media_new(address)
    media.add_option(":bluray-menu")
    player.set_media(media)
    player.play()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and player.get_state() not in (vlc.State.Error, vlc.State.Ended):
        time.sleep(0.1)
if sys.argv[1] == "ours":
    print(strangers(home), flush=True)
# The other one may wait for ever for a player to stop.
os._exit(0)
"""

SOURCE = """
#include <fcntl.h>
#include <string.h>
#include <unistd.h>
__attribute__((constructor)) static void loaded(void)
{
    int mark = open(MARK, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (mark >= 0) { write(mark, NAME " ", strlen(NAME) + 1); close(mark); }
}
"""


class Trial:
    def __init__(self, root: Path, discs: Path) -> None:
        self.mark = root / "mark"
        self.libraries = root / "stand-ins"
        self.libraries.mkdir()
        source = root / "stand-in.c"
        source.write_text(SOURCE)
        for name in STAND_INS:
            subprocess.run(
                ["gcc", "-shared", "-fPIC", "-w", f"-Wl,-soname,{name}", f'-DMARK="{self.mark}"',
                 f'-DNAME="{name}"', "-o", str(self.libraries / name), str(source)],
                check=True,
            )
        locked = root / "locked"
        shutil.copytree(discs / "bd_feature", locked)
        (locked / "AACS").mkdir()
        (locked / "AACS" / "Unit_Key_RO.inf").write_bytes(b"\0" * 64)
        (locked / "BDSVM").mkdir()
        (locked / "BDSVM" / "00000.svm").write_bytes(b"\0" * 4096)
        self.addresses = (
            f"bluray://{locked}", f"bluray://{discs / 'bd_feature'}", f"dvd://{discs / 'dvd_disc'}"
        )

    def ways(self) -> dict[str, dict[str, str]]:
        """The settings with which another program could offer them."""
        by_path = {"LD_LIBRARY_PATH": str(self.libraries)}
        by_name = {
            "LIBAACS_PATH": str(self.libraries / "libaacs"),
            "LIBBDPLUS_PATH": str(self.libraries / "libbdplus"),
        }
        another_vlc = {
            "VLC_PLUGIN_PATH": str(SYSTEM / "vlc" / "plugins"),
            "VLC_DATA_PATH": "/usr/share/vlc",
            "LD_LIBRARY_PATH": f"{self.libraries}:{SYSTEM / 'vlc'}:{SYSTEM}",
        }
        return {
            "the library path": by_path,
            "their own settings": by_name,
            "another VLC's settings": another_vlc,
            "all of it": {**by_name, **another_vlc},
            "nothing but the system": {},
        }

    def play(self, whose: str, way: str) -> tuple[set[str], str]:
        """The stand-ins that were loaded, and what the program said."""
        self.mark.unlink(missing_ok=True)
        clean = {
            name: value for name, value in os.environ.items()
            if not name.startswith(("VLC_", "LIBAACS", "LIBBDPLUS", "LD_", "PYTHON_VLC"))
        }
        # What libbluray says about a disc it cannot read has no end.
        environment = {**clean, "BD_DEBUG_MASK": "0", **self.ways()[way]}
        done = subprocess.run(
            [sys.executable, "-c", PROGRAM, whose, *self.addresses],
            cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=90, check=False,
        )
        # The other one goes down now and then, over stand-ins that can do nothing.
        assert done.returncode == 0 or whose == "theirs", done.stdout
        return set(self.mark.read_text().split() if self.mark.exists() else ()), done.stdout.strip()


@pytest.fixture(scope="module")
def trial(libvlc, generated_dir, tmp_path_factory) -> Trial:
    if not shutil.which("gcc"):
        pytest.skip("needs a compiler, run: sudo apt install gcc")
    if not (SYSTEM / "vlc/plugins/access/libdvdread_plugin.so").is_file():
        pytest.skip("needs the distribution's full VLC, run: sudo apt install vlc")
    if not (generated_dir / "bd_feature").is_dir() or not (generated_dir / "dvd_disc").is_dir():
        pytest.skip("run: python tools/make_fixtures.py")
    return Trial(tmp_path_factory.mktemp("lock-openers"), generated_dir)


@pytest.fixture
def on_the_system(trial) -> Iterator[None]:
    """The stand-ins where every program on this machine finds them."""
    if not os.environ.get("GOLDWING_MAY_CHANGE_THIS_SYSTEM"):
        pytest.skip("set GOLDWING_MAY_CHANGE_THIS_SYSTEM on a machine that is there for this")
    if subprocess.run(["sudo", "-n", "true"], check=False).returncode:
        pytest.skip("needs sudo without a password")
    there = [name for name in STAND_INS if (SHARED / name).exists()]
    assert not there, f"{SHARED} has {there} already"
    try:
        subprocess.run(
            ["sudo", "cp", *(str(trial.libraries / name) for name in STAND_INS), str(SHARED)], check=True
        )
        subprocess.run(["sudo", "ldconfig"], check=True)
        yield
    finally:
        subprocess.run(["sudo", "rm", "-f", *(str(SHARED / name) for name in STAND_INS)], check=True)
        subprocess.run(["sudo", "ldconfig"], check=True)


def hold_to_it(trial: Trial, way: str) -> None:
    tripped, _said = trial.play("theirs", way)
    if not tripped:
        pytest.skip(f"the distribution's VLC loads none of them through {way}: this proves nothing")
    loaded, said = trial.play("ours", way)
    assert loaded == set(), f"the distribution's VLC: {sorted(tripped)}"
    assert ast.literal_eval(said) == []


@pytest.mark.parametrize("way", ["the library path", "their own settings", "all of it"])
def test_none_is_loaded_through_the_environment(trial, way) -> None:
    hold_to_it(trial, way)


def test_another_vlcs_settings_do_not_stop_goldwing(trial) -> None:
    loaded, said = trial.play("ours", "another VLC's settings")
    assert (loaded, ast.literal_eval(said)) == (set(), [])


@pytest.mark.parametrize("way", ["nothing but the system", "all of it"])
def test_none_is_loaded_from_the_system(trial, on_the_system, way) -> None:
    hold_to_it(trial, way)


@pytest.mark.parametrize("name", STAND_INS)
def test_one_that_is_pushed_in_stops_goldwing(trial, name) -> None:
    done = subprocess.run(
        [sys.executable, "-c", "from wti_player.engine.libvlc_loader import load_vlc; load_vlc()"],
        cwd=ROOT, text=True, timeout=60, check=False, stderr=subprocess.PIPE,
        env={**os.environ, "LD_PRELOAD": str(trial.libraries / name)},
    )
    assert done.returncode != 0
    assert "RuntimeRefused" in done.stderr
    assert str(trial.libraries / name) in done.stderr
