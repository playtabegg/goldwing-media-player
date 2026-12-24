"""The Mac's video engine: where it lives, and the ones that are refused.

VideoLAN's Mac build is laid out differently from the Windows one and its
files end differently, and the refusal used to know only the Windows names.
A Mac runtime with both DVD plugins in it walked straight through, and those
plugins have a CSS descrambler compiled into them.

Everything here is made of empty files with the right names, so it runs on any
machine. The last class looks at the real runtime when there is one.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import fetch_vlc
from wti_player.engine import libvlc_loader as loader

DVD_PLUGINS = ("libdvdread_plugin.dylib", "libdvdnav_plugin.dylib")


def mac_runtime(home: Path, *extra: str) -> Path:
    """VideoLAN's Mac layout, less anything we would refuse."""
    for name in ("lib/libvlc.dylib", "lib/libvlccore.dylib", "plugins/libavcodec_plugin.dylib", *extra):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return home


@pytest.fixture
def on_a_mac(monkeypatch, tmp_path):
    """A Mac with no runtime anywhere, whatever this machine is."""
    monkeypatch.setattr(loader.sys, "platform", "darwin")
    monkeypatch.setattr(loader.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(loader, "_repo_root", lambda: tmp_path / "repo")
    monkeypatch.delenv(loader.VLC_HOME_ENV, raising=False)
    system = Path("/Applications/VLC.app/Contents/MacOS")
    real = loader.candidate_homes
    monkeypatch.setattr(
        loader, "candidate_homes", lambda: [home for home in real() if home != system]
    )
    return tmp_path


class TestWhereItLooks:
    def test_the_vendored_folder_is_the_one_for_this_processor(self, on_a_mac) -> None:
        assert loader.candidate_homes()[0].name == "vlc-macos-arm64"

    def test_an_intel_python_gets_the_intel_folder(self, on_a_mac, monkeypatch) -> None:
        monkeypatch.setattr(loader.platform, "machine", lambda: "x86_64")
        assert loader.candidate_homes()[0].name == "vlc-macos-x86_64"

    def test_a_clean_runtime_is_found_and_its_libraries_are_in_lib(self, on_a_mac) -> None:
        home = mac_runtime(on_a_mac / "repo" / "vendor" / "vlc-macos-arm64")
        found = loader.find_runtime()
        assert found.home == home
        assert found.libvlc == home / "lib" / "libvlc.dylib"
        assert found.libvlccore == home / "lib" / "libvlccore.dylib"
        assert found.plugins == home / "plugins"

    def test_a_windows_runtime_is_not_a_runtime_here(self, on_a_mac) -> None:
        home = on_a_mac / "repo" / "vendor" / "vlc-macos-arm64"
        (home / "plugins").mkdir(parents=True)
        (home / "libvlc.dll").write_bytes(b"")
        (home / "libvlccore.dll").write_bytes(b"")
        with pytest.raises(loader.LibVlcNotFound):
            loader.find_runtime()

    def test_videolans_own_app_is_looked_at_so_that_it_can_be_refused(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(loader.sys, "platform", "darwin")
        monkeypatch.delenv(loader.VLC_HOME_ENV, raising=False)
        assert Path("/Applications/VLC.app/Contents/MacOS") in loader.candidate_homes()

    def test_a_built_player_looks_only_inside_itself(self, on_a_mac, monkeypatch) -> None:
        monkeypatch.setattr(loader, "_frozen_root", lambda: on_a_mac / "Goldwing.app" / "Contents" / "Frameworks")
        assert Path("/Applications/VLC.app/Contents/MacOS") not in loader.candidate_homes()


class TestTheRefusal:
    @pytest.mark.parametrize("plugin", DVD_PLUGINS)
    def test_either_dvd_plugin_refuses_the_whole_runtime(self, on_a_mac, monkeypatch, plugin) -> None:
        home = mac_runtime(on_a_mac / "borrowed", f"plugins/{plugin}")
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(home))
        with pytest.raises(loader.RuntimeRefused) as refused:
            loader.find_runtime()
        assert str(home) in str(refused.value)

    @pytest.mark.parametrize(
        "name",
        [
            "lib/libdvdcss.2.dylib",
            "lib/libdvdcss.dylib",
            "plugins/deeper/libdvdread_plugin.dylib",
            "plugins/LIBDVDNAV_PLUGIN.DYLIB",
        ],
    )
    def test_a_descrambler_by_another_road_is_refused_too(self, on_a_mac, monkeypatch, name) -> None:
        home = mac_runtime(on_a_mac / "borrowed", name)
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(home))
        with pytest.raises(loader.RuntimeRefused):
            loader.find_runtime()

    def test_one_reached_through_links_is_refused_too(self, on_a_mac, monkeypatch) -> None:
        theirs = mac_runtime(on_a_mac / "VLC.app", f"plugins/{DVD_PLUGINS[0]}")
        home = on_a_mac / "borrowed"
        home.mkdir()
        try:
            for part in ("lib", "plugins"):
                (home / part).symlink_to(theirs / part, target_is_directory=True)
            # A link back to where it started must not go round for ever.
            (theirs / "plugins" / "again").symlink_to(home, target_is_directory=True)
        except OSError:
            pytest.skip("this Windows account may not make links")
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(home))
        with pytest.raises(loader.RuntimeRefused):
            loader.find_runtime()

    def test_a_refused_one_is_passed_over_for_a_clean_one(self, on_a_mac, monkeypatch) -> None:
        dirty = mac_runtime(on_a_mac / "borrowed", f"plugins/{DVD_PLUGINS[0]}")
        clean = mac_runtime(on_a_mac / "repo" / "vendor" / "vlc-macos-arm64")
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(dirty))
        assert loader.find_runtime().home == clean

    def test_a_runtime_that_cannot_be_read_is_not_vouched_for(self, on_a_mac, monkeypatch) -> None:
        home = mac_runtime(on_a_mac / "borrowed")

        def walk(_top, onerror=None, **_how):
            onerror(PermissionError("no"))
            return iter(())

        monkeypatch.setattr(loader.os, "walk", walk)
        assert loader.carries_descrambler(home)

    def test_the_windows_question_is_still_asked_on_windows(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(loader.sys, "platform", "win32")
        (tmp_path / "plugins" / "access").mkdir(parents=True)
        assert not loader.carries_descrambler(tmp_path)
        (tmp_path / "plugins" / "access" / "libdvdread_plugin.dll").write_bytes(b"")
        assert loader.carries_descrambler(tmp_path)

    def test_a_plugin_folder_left_in_the_environment_cannot_bring_one_in(self, on_a_mac, monkeypatch) -> None:
        # libvlc loads plugins from every folder this names, on top of its own.
        import ctypes

        home = mac_runtime(on_a_mac / "repo" / "vendor" / "vlc-macos-arm64")
        monkeypatch.setenv("VLC_PLUGIN_PATH", "/Applications/VLC.app/Contents/MacOS/plugins")
        monkeypatch.setattr(ctypes, "CDLL", lambda path: path)
        loader._prepare_mac(loader.find_runtime())
        assert os.environ["VLC_PLUGIN_PATH"] == str(home / "plugins")

    def test_the_dvd_question_uses_the_macs_spelling(self, on_a_mac) -> None:
        mac_runtime(on_a_mac / "repo" / "vendor" / "vlc-macos-arm64")
        assert loader.has_plugin("libavcodec_plugin.dll")
        assert not loader.has_plugin("libdvdnav_plugin.dll")


class TestFetching:
    """What ``tools/fetch_vlc.py`` copies off VideoLAN's disk image."""

    def test_both_macs_are_pinned_by_version_and_hash(self) -> None:
        assert set(fetch_vlc.MAC_BUILDS) == {"arm64", "x86_64"}
        for build in fetch_vlc.MAC_BUILDS.values():
            assert fetch_vlc.VLC_VERSION in build.archive
            assert build.url.startswith("https://get.videolan.org/vlc/")
            assert len(build.sha256) == 64 and int(build.sha256, 16)

    def test_the_descrambler_never_leaves_the_disk_image(self, tmp_path) -> None:
        inside = tmp_path / "VLC.app" / "Contents" / "MacOS"
        mac_runtime(
            inside,
            *(f"plugins/{name}" for name in DVD_PLUGINS),
            "plugins/libmacosx_plugin.dylib",
            "plugins/plugins.dat",
            "lib/libdvdcss.2.dylib",
        )
        target = tmp_path / "vendor" / "vlc-macos-arm64"
        left_out = fetch_vlc.mac_copy_runtime(tmp_path / "VLC.app", target)
        kept = {path.name for path in target.rglob("*") if path.is_file()}
        assert kept == {"libvlc.dylib", "libvlccore.dylib", "libavcodec_plugin.dylib"}
        assert set(DVD_PLUGINS) < set(left_out)
        assert "libdvdcss.2.dylib" in left_out

    def test_a_changed_archive_is_not_opened(self, tmp_path) -> None:
        archive = tmp_path / "vlc.dmg"
        archive.write_bytes(b"not VideoLAN's")
        with pytest.raises(SystemExit, match="checksum mismatch"):
            fetch_vlc.mac_verify(fetch_vlc.MAC_BUILDS["arm64"], archive)

    def test_something_that_is_not_vlc_leaves_the_old_runtime_alone(self, tmp_path) -> None:
        target = mac_runtime(tmp_path / "vendor" / "vlc-macos-arm64")
        (tmp_path / "VLC.app" / "Contents" / "MacOS").mkdir(parents=True)
        with pytest.raises(SystemExit):
            fetch_vlc.mac_copy_runtime(tmp_path / "VLC.app", target)
        assert fetch_vlc.mac_is_installed(target)


class TestTheReaderOfBluRays:
    """One jump in one of VideoLAN's files is changed. See mac_mend_the_blu_ray_reader."""

    @pytest.fixture(params=sorted(fetch_vlc.MAC_READERS))
    def machine(self, request) -> str:
        return request.param

    @pytest.fixture
    def reader(self, machine, monkeypatch, tmp_path) -> Path:
        """A file with the function in it. Sealing it needs a Mac, so nobody does that here."""
        known = fetch_vlc.MAC_READERS[machine]
        path = tmp_path / fetch_vlc.MAC_BLU_RAY_READER
        path.parent.mkdir(parents=True)
        path.write_bytes(b"before" + known.beginning + b"after!")
        came, right = path.read_bytes(), b"before" + known.beginning.replace(known.choice, known.always) + b"after!"
        monkeypatch.setattr(fetch_vlc.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
        monkeypatch.setattr(fetch_vlc, "_sha256", lambda file: {
            came: known.as_it_came, right: fetch_vlc.MAC_READER_MENDED[machine]}.get(file.read_bytes(), "another"))
        return path

    def test_one_jump_is_taken_every_time_and_nothing_else_changes(self, reader, machine, tmp_path) -> None:
        was = reader.read_bytes()
        assert fetch_vlc.mac_mend_the_blu_ray_reader(tmp_path, machine) is True
        now, known = reader.read_bytes(), fetch_vlc.MAC_READERS[machine]
        at = len(b"before") + known.at
        assert now == was[:at] + known.always + was[at + len(known.choice):]
        # Asked again, it leaves the file as it is.
        assert fetch_vlc.mac_mend_the_blu_ray_reader(tmp_path, machine) is False
        assert reader.read_bytes() == now

    def test_the_jump_goes_where_it_went(self, machine) -> None:
        # The same place in the function, whether it is asked first or not.
        known = fetch_vlc.MAC_READERS[machine]
        if machine == "x86_64":  # je and jmp, each with one byte that says how far
            assert (known.choice[0], known.always[0]) == (0x74, 0xEB)
            assert known.choice[1] == known.always[1]
        else:  # cbz w20 and b, counted in steps of four bytes
            choice, always = (int.from_bytes(step, "little") for step in (known.choice, known.always))
            assert (choice >> 24, choice & 0x1F, always >> 26) == (0x34, 20, 0b000101)
            assert (choice >> 5) & 0x7FFFF == always & 0x3FFFFFF

    def test_another_file_is_not_touched(self, reader, machine, tmp_path) -> None:
        # A newer libbluray may not need it, or need it somewhere else.
        reader.write_bytes(reader.read_bytes() + b"!")
        was = reader.read_bytes()
        with pytest.raises(SystemExit, match="find out first"):
            fetch_vlc.mac_mend_the_blu_ray_reader(tmp_path, machine)
        assert reader.read_bytes() == was

    def test_another_seal_is_named_so_that_somebody_can_look_at_it(
        self, reader, machine, monkeypatch, tmp_path
    ) -> None:
        monkeypatch.setitem(fetch_vlc.MAC_READER_MENDED, machine, "the old number")
        monkeypatch.setattr(fetch_vlc, "_sha256", lambda file: (
            fetch_vlc.MAC_READERS[machine].as_it_came if file.read_bytes().count(b"before" + fetch_vlc.MAC_READERS[machine].beginning)
            else "the new number"))
        with pytest.raises(SystemExit, match="but as the new number"):
            fetch_vlc.mac_mend_the_blu_ray_reader(tmp_path, machine)

    def test_nothing_is_left_that_looks_installed_when_it_cannot_be_mended(
        self, reader, machine, monkeypatch, tmp_path
    ) -> None:
        target = tmp_path / "engine"

        def copied(_app, target) -> list[str]:
            shutil.copytree(tmp_path / "plugins", target / "plugins")
            return []

        def run(command, **_how) -> SimpleNamespace:
            no = command[0] == "codesign"
            return SimpleNamespace(returncode=int(no), stdout=plistlib.dumps({}), stderr="no room")

        monkeypatch.setattr(fetch_vlc, "mac_copy_runtime", copied)
        monkeypatch.setattr(fetch_vlc.subprocess, "run", run)
        with pytest.raises(SystemExit, match=r"would not seal .*: no room"):
            fetch_vlc.mac_extract(tmp_path / "vlc.dmg", target, machine)
        assert not target.exists()

    def test_the_one_in_this_checkout_is_mended(self, machine) -> None:
        path = fetch_vlc.mac_target(machine) / fetch_vlc.MAC_BLU_RAY_READER
        if not path.is_file():
            pytest.skip(f"run: python tools/fetch_vlc.py --arch {machine}")
        inside, known = path.read_bytes(), fetch_vlc.MAC_READERS[machine]
        assert fetch_vlc._sha256(path) == fetch_vlc.MAC_READER_MENDED[machine]
        assert known.beginning not in inside
        assert inside.count(known.beginning.replace(known.choice, known.always)) == 1
        assert b"libbluray version 1.4.1" in inside

    def test_the_notice_says_so(self, tmp_path) -> None:
        from tools import licence_notice

        text = " ".join(" ".join(licence_notice.MAC_LIBVLC).split())
        assert "We changed one jump in one of its files, liblibbluray_plugin.dylib," in text
        assert "in mac_mend_the_blu_ray_reader" in text and "Its code is not modified" not in text


@pytest.mark.engine
@pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac's own tools and runtime")
class TestTheRealOne:
    """The files on this machine, when they are here."""

    @pytest.mark.parametrize("machine", ["arm64", "x86_64"])
    def test_the_vendored_runtime_is_clean_all_the_way_through(self, machine) -> None:
        home = fetch_vlc.mac_target(machine)
        if not fetch_vlc.mac_is_installed(home):
            pytest.skip(f"run: python tools/fetch_vlc.py --arch {machine}")
        assert not loader.carries_descrambler(home)
        # And not only by name: a descrambler has to say its own functions.
        libraries = [str(path) for path in home.rglob("*.dylib") if not path.is_symlink()]
        told = subprocess.run(
            ["grep", "-l", "-a", "-E", "dvdcss_(open|read|seek)", *libraries],
            capture_output=True, text=True, check=False,
        )
        assert told.stdout == ""
        assert told.returncode == 1

    def test_the_vlc_in_applications_is_refused(self) -> None:
        home = Path("/Applications/VLC.app/Contents/MacOS")
        if not (home / "lib" / "libvlc.dylib").exists():
            pytest.skip("VideoLAN's own VLC is not installed on this Mac")
        version = plistlib.loads((home.parent / "Info.plist").read_bytes())["CFBundleIdentifier"]
        assert version == "org.videolan.vlc"
        assert loader.carries_descrambler(home)
