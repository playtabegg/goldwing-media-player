"""Linux's video engine: ours, first, and alone.

A Linux system may have a VLC of its own, and that one opens locked discs with
libraries it finds all over the system. Goldwing carries an engine without any
of that. These tests hold it to three things: it looks for that engine only, it
turns down a folder that has a lock-opener in it, and it looks at what is really
in its own memory and stops when something came from elsewhere.

Most of it is made of empty files with the right names, so it runs on any
machine. The last classes ask Linux itself.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from tools import fetch_vlc
from wti_player import app
from wti_player.engine import libvlc_loader as loader
from wti_player.ui import x11

ROOT = Path(__file__).resolve().parents[2]
on_linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="asks Linux itself")


def linux_runtime(home: Path, *extra: str) -> Path:
    """The layout of our own engine, less anything we would refuse."""
    names = (
        "lib/libvlc.so.5",
        "lib/libvlccore.so.9",
        "lib/vlc/libvlc_pulse.so.0",
        "lib/vlc/plugins/codec/libavcodec_plugin.so",
        "lib/vlc/plugins/access/liblibbluray_plugin.so",
    )
    for name in (*names, *extra):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return home


@pytest.fixture
def on_linux(monkeypatch, tmp_path):
    """A Linux with no runtime anywhere, whatever this machine is."""
    monkeypatch.setattr(loader.sys, "platform", "linux")
    monkeypatch.setattr(loader.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(loader, "_repo_root", lambda: tmp_path / "repo")
    monkeypatch.delenv(loader.VLC_HOME_ENV, raising=False)
    return tmp_path


@pytest.fixture
def ours(on_linux) -> Path:
    return linux_runtime(on_linux / "repo" / "vendor" / "vlc-linux-x86_64")


class TestWhereItLooks:
    def test_a_checkout_has_one_place(self, on_linux) -> None:
        assert loader.candidate_homes() == [on_linux / "repo" / "vendor" / "vlc-linux-x86_64"]

    def test_a_built_program_looks_inside_itself(self, on_linux, monkeypatch) -> None:
        inside = on_linux / "Goldwing" / "_internal"
        monkeypatch.setattr(loader, "_frozen_root", lambda: inside)
        monkeypatch.setenv(loader.VLC_HOME_ENV, "/usr")
        assert loader.candidate_homes()[0] == inside / "vlc"
        assert not [home for home in loader.candidate_homes() if home.parts[:2] == (os.sep, "usr")
                    and home != Path(sys.executable).parent / "vlc"]

    def test_a_developer_may_point_a_checkout_elsewhere(self, ours, on_linux, monkeypatch) -> None:
        theirs = linux_runtime(on_linux / "another")
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(theirs))
        assert loader.find_runtime().home == theirs

    def test_the_files_have_linux_names(self, ours) -> None:
        found = loader.find_runtime()
        assert found.libvlc == ours / "lib" / "libvlc.so.5"
        assert found.libvlccore == ours / "lib" / "libvlccore.so.9"
        assert found.plugins == ours / "lib" / "vlc" / "plugins"

    def test_a_plugin_is_asked_for_by_its_linux_name(self, ours) -> None:
        assert loader.has_plugin("libavcodec_plugin.dll")
        assert not loader.has_plugin("libdvdnav_plugin.dll")

    def test_no_engine_says_where_it_looked(self, on_linux, monkeypatch) -> None:
        with pytest.raises(loader.LibVlcNotFound, match="fetch_vlc"):
            loader.find_runtime()
        monkeypatch.setattr(loader, "_frozen_root", lambda: on_linux)
        with pytest.raises(loader.LibVlcNotFound, match="Download a fresh copy of Goldwing"):
            loader.find_runtime()


class TestTheRefusal:
    @pytest.mark.parametrize(
        "name",
        [
            "lib/vlc/plugins/access/libdvdnav_plugin.so",
            "lib/vlc/plugins/access/libdvdread_plugin.so",
            "lib/vlc/plugins/access/LIBDVDREAD_PLUGIN.SO",
            "lib/vlc/plugins/stream_filter/libaribcam_plugin.so",
            "lib/libdvdcss.so.2",
            "lib/libaacs.so.0",
            "lib/libbdplus.so.0",
            "lib/libmmbd.so.0",
            "lib/deeper/libdvdread.so.8.0.0",
        ],
    )
    def test_one_lock_opener_refuses_the_whole_engine(self, ours, name) -> None:
        assert loader.find_runtime().home == ours
        linux_runtime(ours, name)
        with pytest.raises(loader.RuntimeRefused) as refused:
            loader.find_runtime()
        assert str(ours) in str(refused.value)
        assert "opens locked discs" in str(refused.value)

    def test_a_refused_one_is_passed_over_for_ours(self, ours, on_linux, monkeypatch) -> None:
        theirs = linux_runtime(on_linux / "another", "lib/libdvdcss.so.2")
        monkeypatch.setenv(loader.VLC_HOME_ENV, str(theirs))
        assert loader.find_runtime().home == ours

    def test_a_folder_that_cannot_be_read_is_refused(self, ours, monkeypatch) -> None:
        def walk(_top, onerror=None, **_how):
            onerror(PermissionError("no"))
            return iter(())

        monkeypatch.setattr(loader.os, "walk", walk)
        with pytest.raises(loader.RuntimeRefused):
            loader.find_runtime()


class TestGettingReady:
    @pytest.fixture
    def loaded(self, monkeypatch) -> list[str]:
        paths: list[str] = []
        monkeypatch.setattr(ctypes, "CDLL", paths.append)
        monkeypatch.setattr(loader, "refuse_strangers", lambda home: paths.append(f"looked at {home}"))
        return paths

    def test_the_core_goes_first_and_then_it_looks(self, ours, loaded) -> None:
        loader._prepare_linux(loader.find_runtime())
        assert loaded == [
            str(ours / "lib" / "libvlccore.so.9"), str(ours / "lib" / "libvlc.so.5"), f"looked at {ours}"
        ]

    def test_what_was_set_for_another_vlc_is_taken_away(self, ours, loaded, monkeypatch) -> None:
        for name in ("VLC_PLUGIN_PATH", "VLC_DATA_PATH", "LIBAACS_PATH", "LIBBDPLUS_PATH"):
            monkeypatch.setenv(name, "/usr/lib/x86_64-linux-gnu/vlc")
        loader._prepare_linux(loader.find_runtime())
        # Empty and not gone: python-vlc fills in what is gone.
        assert os.environ["VLC_PLUGIN_PATH"] == ""
        assert not {"VLC_DATA_PATH", "LIBAACS_PATH", "LIBBDPLUS_PATH"} & set(os.environ)


class TestStrangers:
    """``/proc/self/maps``, as Linux writes it."""

    def told(self, tmp_path: Path, *paths: str) -> list[str]:
        maps = tmp_path / "maps"
        lines = ["7ffd1000-7ffd2000 rw-p 00000000 00:00 0                          [stack]",
                 "7f0000000000-7f0000001000 rw-p 00000000 00:00 0 "]
        lines += [f"7f1200000000-7f1200021000 r-xp 00028000 08:01 1057      {path}" for path in paths]
        maps.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return loader.strangers(tmp_path / "engine", maps)

    def test_ours_are_no_strangers(self, tmp_path) -> None:
        home = os.path.realpath(tmp_path / "engine")
        assert self.told(
            tmp_path,
            f"{home}{os.sep}lib/libvlc.so.5",
            f"{home}{os.sep}lib/vlc/plugins/access/liblibbluray_plugin.so",
            "/usr/lib/x86_64-linux-gnu/libc.so.6",
            "/home/vlc/plugins/Goldwing/_internal/libpython3.12.so.1.0",
            "/home/anna/My libaacs.so films/notes.txt",
        ) == []

    @pytest.mark.parametrize(
        "path",
        [
            "/usr/lib/x86_64-linux-gnu/libvlccore.so.9.0.1",
            "/usr/lib/x86_64-linux-gnu/libvlc.so.5",
            "/usr/lib/x86_64-linux-gnu/vlc/libvlc_pulse.so.0.0.0",
            "/usr/lib/x86_64-linux-gnu/vlc/plugins/access/libfilesystem_plugin.so",
            "/usr/lib/x86_64-linux-gnu/libbluray.so.2.4.3",
            "/usr/lib/x86_64-linux-gnu/libdvdnav.so.4.3.0",
            "/usr/lib/x86_64-linux-gnu/libdvdread.so.8.0.0",
            "/usr/local/lib/libdvdcss.so.2",
            "/home/anna/.MakeMKV/libmmbd.so.0",
            "/opt/some where/libaacs.so.0.7.2",
            "/usr/lib64/libbdplus.so.0",
        ],
    )
    def test_anybody_elses_are(self, tmp_path, path) -> None:
        assert self.told(tmp_path, path, path) == [path]
        assert self.told(tmp_path, path + " (deleted)") == [path]

    @pytest.mark.parametrize("name", ["libdvdcss-noext", "libaacs", "My.LibBDPlus.bin"])
    def test_a_lock_opener_needs_no_so_in_its_name(self, tmp_path, name) -> None:
        # The lines here are of code that can be run. A page that can only be read is no library.
        assert self.told(tmp_path, f"/home/anna/{name}") == [f"/home/anna/{name}"]
        maps = tmp_path / "read"
        maps.write_text(f"7f1200000000-7f1200021000 r--p 00000000 08:01 1057      /home/anna/{name}\n")
        assert loader.strangers(tmp_path / "engine", maps) == []

    @pytest.mark.parametrize("folder", ["a\\012b", "a\nb"])
    def test_ours_are_ours_in_a_folder_with_an_odd_name(self, tmp_path, monkeypatch, folder) -> None:
        # Linux writes a line break as those four signs, and the four signs as they are.
        monkeypatch.setattr(loader.os.path, "realpath", str)
        monkeypatch.setattr(loader.os, "sep", "/")
        maps = tmp_path / "maps"
        written = folder.replace("\n", "\\012")
        maps.write_text(f"7f1200000000-7f1200021000 r-xp 00000000 08:01 1057      /opt/{written}/lib/libvlc.so.5\n")
        assert loader.strangers(f"/opt/{folder}", maps) == []

    def test_a_lock_opener_inside_ours_is_one_too(self, tmp_path) -> None:
        inside = os.path.realpath(tmp_path / "engine") + os.sep + "lib/libdvdcss.so.2"
        assert self.told(tmp_path, inside) == [inside]

    def test_a_folder_that_only_begins_like_ours_is_not_ours(self, tmp_path) -> None:
        beside = os.path.realpath(tmp_path / "engine") + "-old/lib/libvlc.so.5"
        assert self.told(tmp_path, beside) == [beside]

    def test_it_is_said_in_words_and_names_the_library(self, monkeypatch, on_linux) -> None:
        monkeypatch.setattr(loader, "strangers", lambda _home: ["/usr/lib/libdvdcss.so.2"])
        with pytest.raises(loader.RuntimeRefused) as refused:
            loader.refuse_strangers(on_linux)
        assert "/usr/lib/libdvdcss.so.2" in str(refused.value)
        assert "LD_LIBRARY_PATH" in str(refused.value)

    def test_not_being_able_to_look_is_a_refusal(self, monkeypatch, on_linux) -> None:
        def closed(_home):
            raise PermissionError("/proc is closed")

        monkeypatch.setattr(loader, "strangers", closed)
        with pytest.raises(loader.RuntimeRefused, match="could not see"):
            loader.refuse_strangers(on_linux)

    @pytest.mark.parametrize("system", ["win32", "darwin"])
    def test_nobody_else_is_asked(self, monkeypatch, tmp_path, system) -> None:
        monkeypatch.setattr(loader.sys, "platform", system)
        monkeypatch.setattr(loader, "strangers", lambda _home: ["/usr/lib/libdvdcss.so.2"])
        loader.refuse_strangers(tmp_path)

    @on_linux_only
    @pytest.mark.parametrize(
        "name", ["libdvdcss.so.2", "libdvdcss-noext", "libaacs.so.0", "libbluray.so.2", "libvlccore.so.9"]
    )
    def test_linux_really_says_so(self, tmp_path, name) -> None:
        # Any library will do, under that name, in a program of its own.
        copy = tmp_path / name
        shutil.copy(_where("libz.so.1"), copy)
        program = (
            "import ctypes, sys\nfrom pathlib import Path\n"
            "from wti_player.engine import libvlc_loader as loader\n"
            "print(loader.strangers(Path('/nowhere')))\n"
            "ctypes.CDLL(sys.argv[1])\n"
            "print(loader.strangers(Path('/nowhere')))\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", program, str(copy)],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=True,
        )
        assert done.stdout.splitlines() == ["[]", repr([os.path.realpath(copy)])]


def _where(name: str) -> str:
    """The file Linux loads for a library's name."""
    ctypes.CDLL(name)
    for line in Path("/proc/self/maps").read_text().splitlines():
        if os.path.basename(line.split()[-1]).startswith(name.split(".so")[0] + ".so"):
            return line.split()[-1]
    raise AssertionError(name)


class TestTheScreen:
    @pytest.mark.parametrize("asked", ["", "xcb", "wayland", "wayland-egl", "wayland;xcb"])
    def test_qt_is_told_to_use_x11(self, asked) -> None:
        assert x11.platform({"QT_QPA_PLATFORM": asked} if asked else {}) == ["-platform", "xcb"]

    @pytest.mark.parametrize("asked", ["offscreen", "minimal", "vnc:size=800x600"])
    def test_a_platform_without_a_screen_is_left_alone(self, asked) -> None:
        assert x11.platform({"QT_QPA_PLATFORM": asked}) == []

    @on_linux_only
    def test_no_x11_is_noticed(self, monkeypatch) -> None:
        monkeypatch.setenv("DISPLAY", ":987")
        assert not x11.answers()
        monkeypatch.delenv("DISPLAY")
        assert not x11.answers()

    @on_linux_only
    def test_a_wayland_desktop_is_there_when_somebody_answers(self, tmp_path, monkeypatch) -> None:
        import socket

        try:
            ctypes.CDLL("libwayland-client.so.0")
        except OSError:
            pytest.skip("needs Wayland's library, run: sudo apt install libwayland-client0")
        monkeypatch.delenv("WAYLAND_SOCKET", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert not x11.wayland_answers()
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-7")
        assert not x11.wayland_answers()
        with socket.socket(socket.AF_UNIX) as desktop:
            desktop.bind(str(tmp_path / "wayland-7"))
            desktop.listen()
            assert x11.wayland_answers()
        assert not x11.wayland_answers(), "the name is left, and nobody is behind it"

    @on_linux_only
    @pytest.mark.parametrize("wayland", [{}, {"WAYLAND_DISPLAY": "nobody-7"}])
    def test_and_said_in_plain_words_instead_of_a_crash(self, tmp_path, wayland) -> None:
        environment = {
            name: value for name, value in os.environ.items()
            if name not in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "QT_QPA_PLATFORM")
        } | wayland
        done = subprocess.run(
            [sys.executable, "-m", "wti_player.app"], env=environment,
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        assert done.returncode == 1
        assert done.stderr.strip() == x11.NO_X11


class TestWhatADesktopHandsOver:
    @pytest.mark.parametrize(
        ("given", "path"),
        [
            ("/media/anna/My Film", "/media/anna/My Film"),
            ("file:///media/anna/My%20Film%20%231", "/media/anna/My Film #1"),
            ("file://localhost/media/anna/F%C3%BCr%20dich", "/media/anna/Für dich"),
            ("FILE:///a", "/a"),
            ("/media/100%25", "/media/100%25"),
            ("film.iso", "film.iso"),
        ],
    )
    def test_a_path_or_an_address(self, given, path) -> None:
        assert x11.path_of(given) == Path(path)

    def test_a_name_no_alphabet_knows_comes_through_whole(self) -> None:
        assert os.fsencode(x11.path_of("file:///a/%C3%BC")) == "/a/ü".replace("/", os.sep).encode()


class TestTheLogOnLinux:
    @pytest.fixture(autouse=True)
    def _linux(self, monkeypatch) -> None:
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        monkeypatch.setattr(app.sys, "platform", "linux")

    def test_lies_where_a_program_keeps_what_it_noted(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        assert app.log_path() == tmp_path / "We the Indies" / "Player" / "player.log"
        monkeypatch.delenv("XDG_STATE_HOME")
        assert app.log_path() == Path.home() / ".local/state/We the Indies/Player/player.log"

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="asks for the names on Linux itself")
    def test_the_settings_and_the_last_version_seen_have_the_same_folder(self, monkeypatch, tmp_path) -> None:
        from wti_player.ui.prefs import QtPreferences
        from wti_player.update import floor

        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        assert QtPreferences.ORGANISATION == "We the Indies"
        assert floor.default_path().parent == app.log_path().parent


class TestFetching:
    """What ``tools/fetch_vlc.py`` does on Linux, with an archive made here."""

    @pytest.fixture
    def vendor(self, monkeypatch, tmp_path) -> Path:
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(fetch_vlc.platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(fetch_vlc, "VENDOR", tmp_path / "vendor")
        monkeypatch.setattr(fetch_vlc, "CACHE", tmp_path / "vendor" / "_cache")
        return tmp_path / "vendor"

    def archive(self, tmp_path: Path, monkeypatch, *extra: str) -> Path:
        root = tmp_path / "made" / fetch_vlc.LINUX_NAME
        linux_runtime(root / "vlc", "lib/vlc/plugins/plugins.dat", *extra)
        (root / "doc").mkdir()
        (root / "doc" / "COPYING").write_text("the terms")
        for path in root.rglob("*"):
            os.utime(path, (1_780_000_000, 1_780_000_000))
        made = tmp_path / fetch_vlc.LINUX_ARCHIVE
        with tarfile.open(made, "w:xz") as tar:
            tar.add(root, arcname=root.name)
        monkeypatch.setattr(fetch_vlc, "LINUX_SHA256", fetch_vlc._sha256(made))
        return made

    def test_our_own_engine_is_unpacked_with_its_times(self, vendor, tmp_path, monkeypatch) -> None:
        archive = self.archive(tmp_path, monkeypatch)
        assert fetch_vlc.main(["--zip", str(archive)]) == 0
        home = vendor / "vlc-linux-x86_64"
        assert (home / "lib" / "libvlc.so.5").is_file()
        assert (home / "doc" / "COPYING").read_text() == "the terms"
        # libvlc's list of plugins holds these.
        assert int((home / "lib/vlc/plugins/codec/libavcodec_plugin.so").stat().st_mtime) == 1_780_000_000
        assert not (vendor / "vlc").exists(), "the Windows files"
        assert fetch_vlc.main([]) == 0, "and once is enough"

    def test_a_changed_archive_is_not_opened(self, vendor, tmp_path, monkeypatch) -> None:
        archive = self.archive(tmp_path, monkeypatch)
        archive.write_bytes(archive.read_bytes() + b"x")
        with pytest.raises(SystemExit, match="checksum mismatch"):
            fetch_vlc.main(["--zip", str(archive)])
        assert not (vendor / "vlc-linux-x86_64").exists()

    def test_one_with_a_lock_opener_in_it_is_not_taken(self, vendor, tmp_path, monkeypatch) -> None:
        archive = self.archive(tmp_path, monkeypatch, "lib/libdvdcss.so.2")
        with pytest.raises(SystemExit, match="opens locked discs: libdvdcss"):
            fetch_vlc.main(["--zip", str(archive)])
        assert not (vendor / "vlc-linux-x86_64").exists()

    def test_without_an_address_it_says_what_to_do(self, vendor, monkeypatch) -> None:
        monkeypatch.setattr(fetch_vlc, "LINUX_URL", "")
        with pytest.raises(SystemExit, match="--zip"):
            fetch_vlc.main([])

    def test_there_is_none_for_another_processor(self, vendor, monkeypatch) -> None:
        monkeypatch.setattr(fetch_vlc.platform, "machine", lambda: "aarch64")
        with pytest.raises(SystemExit, match="aarch64"):
            fetch_vlc.main([])


@on_linux_only
def test_the_end_of_what_was_left_is_not_the_end_of_what_is_on(qapp, dvd_disc, generated_dir) -> None:
    # An album that runs out while a DVD is being read. The DVD went to its menu.
    from types import SimpleNamespace

    from wti_player.engine.base import EngineEvent, PlaybackState
    from wti_player.engine.fake import FakeEngine, simple_disc
    from wti_player.optical.drives import DriveWatcher, FakeScanner
    from wti_player.optical.reader import ImmediateReader
    from wti_player.ui.main_window import MainWindow
    from wti_player.ui.prefs import MemoryPreferences

    window = MainWindow(
        FakeEngine(simple_disc()),
        watcher=DriveWatcher(FakeScanner([])),
        gamepad=SimpleNamespace(available=False, read=lambda: None),
        reader=ImmediateReader(),
        prefs=MemoryPreferences(),
        auto_play=False,
    )
    try:
        window.open_path(dvd_disc)
        qapp.processEvents()
        window.engine_event.emit(EngineEvent(state=PlaybackState.ENDED))
        window.open_path(generated_dir / "dvd_menu_disc")
        for _ in range(20):
            qapp.processEvents()
        assert window._dvd_menu is None and not window._film_over
        assert window.engine.state is PlaybackState.PLAYING
    finally:
        window.close()


@pytest.mark.engine
@on_linux_only
def test_the_vendored_engine_is_clean_all_the_way_through() -> None:
    home = fetch_vlc.linux_target()
    if not fetch_vlc.linux_is_installed(home):
        pytest.skip("run: python tools/fetch_vlc.py --zip " + fetch_vlc.LINUX_ARCHIVE)
    assert not loader.carries_descrambler(home)
    # And not only by name: a descrambler has to say its own functions.
    libraries = [str(path) for path in home.rglob("*.so*") if path.is_file()]
    told = subprocess.run(
        ["grep", "-l", "-a", "-E", "dvdcss_(open|read|seek)|lib(aacs|bdplus|mmbd)", *libraries],
        capture_output=True, text=True, check=False,
    )
    assert told.stdout == ""
    assert told.returncode == 1
