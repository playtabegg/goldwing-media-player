"""The AppImage for Linux: what goes in, what must stay out, and what it says about itself.

Most of this is made of small files with the right names and runs on any
machine. The last class looks into the finished AppImage when there is one, in
``dist/linux`` or where GOLDWING_APPIMAGE says.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import build_linux  # noqa: E402
import fetch_vlc  # noqa: E402
import licence_notice  # noqa: E402
import linux_parts  # noqa: E402
import mac_parts  # noqa: E402

from wti_player.engine import libvlc_loader  # noqa: E402
from wti_player.ui import x11  # noqa: E402
from wti_player.version import APP_NAME, VERSION  # noqa: E402

APP = REPO / "tools" / "linux" / "app"
ENGINE = REPO / "tools" / "linux" / "engine"
needs_links = pytest.mark.skipif(sys.platform == "win32", reason="the folder holds links, which Windows refuses to make")
on_linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="opens the AppImage")


def elf(needed: tuple[str, ...] = (), inside: bytes = b"", glibc: str = "2.17") -> bytes:
    """As much of a Linux program file as anybody here reads: what it needs, and some words."""
    names = b"\0" + b"".join(name.encode() + b"\0" for name in needed) + b"GLIBC_" + glibc.encode() + b"\0"
    at, entries = 1, []
    for name in needed:
        entries.append((1, at))
        at += len(name) + 1
    header = 64 + 2 * 56
    base = 0x400000
    entries += [(5, base + header), (0, 0)]
    dynamic = b"".join(struct.pack("<QQ", *entry) for entry in entries)
    size = header + len(names) + len(dynamic) + len(inside)
    return b"".join([
        b"\x7fELF\2\1\1" + bytes(9), struct.pack("<HHIQQQIHHHHHH", 3, 62, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0),
        struct.pack("<IIQQQQQQ", 1, 5, 0, base, base, size, size, 4096),
        struct.pack("<IIQQQQQQ", 2, 6, header + len(names), base, base, len(dynamic), len(dynamic), 8),
        names, dynamic, inside,
    ])


def packed_name(name: str) -> str:
    return "Goldwing" if name == "Goldwing" else f"_internal/{name}"


def linux_program(root: Path) -> Path:
    """A folder with every file the list has, each with the words of what the list puts in it."""
    names = [f"lib{name}_plugin.so" for name in linux_parts.VLC_ALONE | linux_parts.PLUGINS.keys()]
    for name in (*linux_parts.FILES, *names):
        path = root / packed_name(name if ".so" in name or name == "Goldwing" else f"{name}.abi3.so")
        path.parent.mkdir(parents=True, exist_ok=True)
        marks = [linux_parts.PARTS[key].mark for key in linux_parts.listed(name) or ()]
        path.write_bytes(elf(("libc.so.6",), b"\0".join([linux_parts.VERSIONS.get(name, b""), *marks])))
    return root


@pytest.fixture
def program(tmp_path) -> Path:
    return linux_program(tmp_path / "Goldwing")


# -- the list ------------------------------------------------------------------------


class TestEveryPartIsNamed:
    def test_every_plugin_of_the_engine_is_listed_once_and_no_other(self) -> None:
        allowed = (line.split("#")[0].strip() for line in (ENGINE / "plugins.allow").read_text(encoding="utf-8").splitlines())
        assert not linux_parts.VLC_ALONE & linux_parts.PLUGINS.keys()
        assert linux_parts.VLC_ALONE | linux_parts.PLUGINS.keys() == {name.split("/")[1] for name in allowed if name}

    def test_every_part_that_is_listed_is_used(self) -> None:
        assert linux_parts.everything() == linux_parts.PARTS.keys()

    def test_the_notice_names_every_part_and_nothing_of_the_others(self) -> None:
        text = licence_notice.notice(linux=True)
        for key in linux_parts.everything():
            part = linux_parts.PARTS[key]
            assert f"  {part.name}\n    by {part.holder}\n    {part.licence}\n" in text
            assert part.said in text and all(name in text for name in part.texts)
        for words in ("PyObjC", "codesign", "Apple's sample code", "Intel Macs", "MinGW", "Microsoft Visual", "LAME",
                      "libgcrypt", "Fontconfig", "zvbi", "two bytes", "\\"):
            assert words not in text, words
        assert not set(text) & {"\u2014", "\u2013"}

    def test_the_sentences_that_are_asked_for(self) -> None:
        text = licence_notice.notice(linux=True)
        assert "Code from FAAD2 is copyright (c) Nero AG, www.nero.com" in text
        assert "based in part on the work of the Independent JPEG Group" in text
        assert "The FreeType Project (www.freetype.org). All rights reserved." in text

    def test_what_we_changed_is_said_with_its_date(self) -> None:
        text = " ".join(licence_notice.notice(linux=True).split())
        assert "changed four things in that source on 23 December 2026" in text
        assert len(list((REPO / "tools" / "linux" / "patches").glob("*.patch"))) == 4

    def test_where_the_source_is(self) -> None:
        text = licence_notice.notice(linux=True)
        assert linux_parts.SOURCE in text and f"/releases/tag/v{VERSION}" in text
        assert f"https://download.qt.io/archive/qt/6.9/{linux_parts.QT}/" in text
        assert f"https://pypi.org/project/PyQt6/{linux_parts.PYQT}/" in text
        assert f"https://www.python.org/ftp/python/{linux_parts.PYTHON}/" in text

    def test_a_person_can_put_another_library_in(self) -> None:
        text = licence_notice.notice(linux=True)
        assert f"./{linux_parts.APPIMAGE} --appimage-extract" in text
        assert f"squashfs-root/{build_linux.HOME}/_internal" in text


class TestTheVersionsAreTheSameEverywhere:
    def test_what_is_fetched_is_what_the_list_was_read_for(self) -> None:
        pins = dict(re.findall(r"^(\S+)==(\S+) --hash=sha256:[0-9a-f]{64}$", (APP / "requirements.txt").read_text(), re.MULTILINE))
        assert pins["PyQt6"] == linux_parts.PYQT and pins["PyQt6-Qt6"] == linux_parts.QT
        assert pins["PyQt6-sip"] == linux_parts.SIP and pins["python-vlc"] == linux_parts.PYTHON_VLC
        assert pins["pyinstaller"] == linux_parts.PYINSTALLER
        lines = [line for line in (APP / "requirements.txt").read_text().splitlines() if line and not line.startswith("#")]
        assert len(lines) == len(pins), "one of them has no hash"

    def test_a_checkout_on_linux_gets_the_same_qt(self) -> None:
        pins = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        assert f"\"PyQt6=={linux_parts.PYQT}; sys_platform == 'linux'\"" in pins
        assert f"\"PyQt6-Qt6=={linux_parts.QT}; sys_platform == 'linux'\"" in pins

    def test_the_engine_and_the_python(self) -> None:
        recipe = (REPO / "tools" / "linux" / "build_app.sh").read_text(encoding="utf-8")
        assert fetch_vlc.LINUX_VLC_VERSION == linux_parts.VLC
        assert f"ENGINE={fetch_vlc.LINUX_NAME}\n" in recipe
        day = linux_parts.PYTHON_BUILD.rpartition("/")[2]
        assert f"PYTHON=cpython-{linux_parts.PYTHON}+{day}-x86_64" in recipe

    def test_the_tools_have_the_same_hash_in_both_places(self) -> None:
        recipe = (REPO / "tools" / "linux" / "build_app.sh").read_text(encoding="utf-8")
        for name, sha256 in (build_linux.APPIMAGETOOL, build_linux.RUNTIME):
            assert f"{sha256}  {name}\n" in recipe

    def test_what_is_packed_from_ubuntu_is_installed_to_be_packed(self) -> None:
        recipe = (REPO / "tools" / "linux" / "build_app.sh").read_text(encoding="utf-8")
        words = set(recipe.partition("PACKAGES=(")[2].partition("\n)")[0].split())
        assert {package for package, _part in linux_parts.FROM_UBUNTU.values()} <= words


# -- what stops the build ------------------------------------------------------------


class TestWhatStopsTheBuild:
    def test_nothing_when_the_list_is_right(self, program) -> None:
        carried, wrong = linux_parts.look_through(program)
        assert wrong == [] and linux_parts.not_packed(carried) == []
        assert linux_parts.not_found(program) == [] and linux_parts.lock_openers(program) == []

    @pytest.mark.parametrize("name", [
        "libbrand_new_plugin.so", "libzvbi_plugin.so", "libgtk-3.so.0", "_sqlite3.cpython-312-x86_64-linux-gnu.so",
        "libva.so.2", "without-an-ending",
    ])
    def test_a_file_nobody_listed(self, program, name) -> None:
        (program / "_internal" / name).write_bytes(elf())
        [wrong] = linux_parts.look_through(program)[1]
        assert name in wrong and "does not say what is in the file" in wrong

    def test_a_library_in_a_file_that_is_not_listed_as_having_it(self, program) -> None:
        with (program / "_internal" / "libwav_plugin.so").open("ab") as handle:
            handle.write(linux_parts.PARTS["zlib"].mark)
        [wrong] = linux_parts.look_through(program)[1]
        assert "libwav_plugin.so has zlib inside" in wrong

    def test_a_library_that_is_not_there_any_more(self, program) -> None:
        (program / "_internal" / "libdav1d_plugin.so").write_bytes(elf())
        [wrong] = linux_parts.look_through(program)[1]
        assert "libdav1d_plugin.so does not have dav1d inside" in wrong
        (program / "_internal" / "libdav1d_plugin.so").unlink()
        [gone] = linux_parts.not_packed(linux_parts.look_through(program)[0])
        assert "dav1d" in gone and "no file in the program holds it" in gone

    @pytest.mark.parametrize("name", ["libQt6Core.so.6", "libvlccore.so.9", "libpython3.12.so.1.0"])
    def test_another_version_than_the_notice_names(self, program, name) -> None:
        file = program / "_internal" / name
        file.write_bytes(file.read_bytes().replace(linux_parts.VERSIONS[name], b"9.9.9"))
        assert f"{name} is not the version" in " ".join(linux_parts.look_through(program)[1])

    @pytest.mark.parametrize("name", sorted(linux_parts.FROM_UBUNTU))
    def test_a_library_that_a_new_ubuntu_lacks(self, program, name) -> None:
        (program / "_internal" / name).unlink()
        [wrong] = linux_parts.not_found(program)
        assert name in wrong and linux_parts.FROM_UBUNTU[name][0] in wrong

    def test_something_that_is_nowhere(self, program) -> None:
        # A plain Ubuntu 26.04 has no libOpenGL, and nobody would be told.
        (program / "_internal" / "libQt6Widgets.so.6").write_bytes(elf(("libOpenGL.so.0", "libGL.so.1")))
        [wrong] = linux_parts.not_found(program)
        assert "libQt6Widgets.so.6 needs libOpenGL.so.0" in wrong

    def test_a_newer_glibc_than_ubuntu_22_04_has(self, program) -> None:
        (program / "_internal" / "libQt6Widgets.so.6").write_bytes(elf(glibc="2.38"))
        [wrong] = linux_parts.not_found(program)
        assert "needs glibc 2.38" in wrong

    @pytest.mark.parametrize("name", ["libstdc++.so.6", "libgcc_s.so.1", "libX11.so.6", "libxcb.so.1", "libGL.so.1",
                                      "libEGL.so.1", "libasound.so.2", "libfontconfig.so.1", "libfreetype.so.6",
                                      "libz.so.1", "libpulse.so.0"])
    def test_a_copy_of_what_has_to_be_the_computers_own(self, program, name) -> None:
        # An old libstdc++ in the package can keep the graphics driver from loading.
        (program / "_internal" / name).write_bytes(elf())
        [wrong] = linux_parts.not_found(program)
        assert name in wrong
        assert linux_parts.listed(name) is None

    def test_a_text_or_a_notice_that_is_not_there(self, program, tmp_path) -> None:
        licences = program / "_internal" / "licences"
        for name in {text for part in linux_parts.PARTS.values() for text in part.texts}:
            (licences / name).parent.mkdir(parents=True, exist_ok=True)
            (licences / name).write_text("terms", encoding="utf-8")
        notice = licences / build_linux.NOTICE
        notice.write_text(licence_notice.notice(linux=True), encoding="utf-8")
        modules = {"json", "vlc", "PyQt6.QtCore", "wti_player.shelf"}
        assert build_linux.unaccounted(program, modules) == []
        [wrong] = build_linux.unaccounted(program, modules | {"distro.distro"})
        assert "distro" in wrong and linux_parts.HERE in wrong
        (licences / "libraries" / "musl.txt").unlink()
        notice.write_text("from the last build", encoding="utf-8")
        text, stale = build_linux.unaccounted(program, modules)
        assert "libraries/musl.txt is missing" in text and build_linux.NOTICE in stale
        with pytest.raises(SystemExit, match=r"musl"):
            build_linux.account_for(program, modules)


class TestNothingThatOpensALock:
    @pytest.mark.parametrize("name", [
        "libdvdcss.so.2", "libdvdread.so.8", "libdvdnav_plugin.so", "libaacs.so.0", "libbdplus.so.0", "libmmbd.so.0",
        "KEYDB-AACS.cfg",
    ])
    def test_a_file_of_that_name(self, program, name) -> None:
        (program / "_internal" / name).write_bytes(elf())
        [wrong] = linux_parts.lock_openers(program)
        assert name in wrong

    @pytest.mark.parametrize("words", [b"libdvdcss.so.2", b"libaacs", b"LIBBDPLUS_PATH", b"libmmbd", b"dvdread", b"libdvdnav"])
    def test_a_file_that_speaks_of_one(self, program, words) -> None:
        with (program / "_internal" / "libQt6Gui.so.6").open("ab") as handle:
            handle.write(b"\0" + words + b"\0")
        [wrong] = linux_parts.lock_openers(program)
        assert words.decode() in wrong and "libQt6Gui.so.6" in wrong

    def test_what_vlc_says_to_a_person_may_stay_word_for_word_and_there_only(self, program) -> None:
        reader, other = program / "_internal" / "liblibbluray_plugin.so", program / "_internal" / "libts_plugin.so"
        assert len(linux_parts.SENTENCES) == 7
        said = b"\0".join(sentence.encode() for sentence in sorted(linux_parts.SENTENCES))
        with reader.open("ab") as handle:
            handle.write(b"\0" + said + b"\0")
        assert linux_parts.lock_openers(program) == []
        with reader.open("ab") as handle:
            handle.write(b"Disc is using AACS, opening it\0")
        assert len(linux_parts.lock_openers(program)) == 1
        reader.unlink()
        with other.open("ab") as handle:
            handle.write(b"\0" + said + b"\0")
        assert len(linux_parts.lock_openers(program)) == 7

    def test_the_list_is_the_one_goldwing_itself_refuses_by(self) -> None:
        assert set(linux_parts._LOCKS) == set(libvlc_loader.LOCK_OPENERS_LINUX)

    @pytest.mark.parametrize("name, words", [("libts_plugin.so", b"aribcam"), ("libvlccore.so.9", b"../configure  '--disable-aribb25' '--disable-qt'")])
    def test_what_vlc_says_of_parts_it_does_not_have_may_stay_in_its_own_place(self, program, name, words) -> None:
        own, other = program / "_internal" / name, program / "_internal" / "libQt6Gui.so.6"
        own.write_bytes(elf(inside=b"\0" + words + b"\0"))
        assert linux_parts.lock_openers(program) == []
        with own.open("ab") as handle:
            handle.write(b"\0libaribb25.so.0\0")
        assert len(linux_parts.lock_openers(program)) == 1
        own.unlink()
        with other.open("ab") as handle:
            handle.write(b"\0" + words + b"\0")
        assert len(linux_parts.lock_openers(program)) == 1

    def test_a_kind_of_sound_is_no_lock(self, program) -> None:
        with (program / "_internal" / "libavcodec_plugin.so").open("ab") as handle:
            handle.write(b"\0src/libavcodec/aacsbr.c\0")
        assert linux_parts.lock_openers(program) == []

    def test_a_long_file_of_text_takes_no_time(self, program) -> None:
        (program / "_internal" / "libicudata.so.73").write_bytes(elf(inside=b"icudt73" + b"a" * 3_000_000))
        assert linux_parts.lock_openers(program) == []

    def test_our_own_words_about_it_are_not_counted(self, program) -> None:
        (program / "_internal" / "LICENSE-NOTICE.txt").write_text(licence_notice.notice(linux=True), encoding="utf-8")
        assert linux_parts.lock_openers(program) == []


# -- what is packed ------------------------------------------------------------------


class TestWhatIsKept:
    @pytest.mark.parametrize("name", [
        "PyQt6/QtCore.abi3.so", "PyQt6/QtDBus.abi3.so", "PyQt6/sip.cpython-312-x86_64-linux-gnu.so",
        "PyQt6/Qt6/lib/libQt6Core.so.6", "PyQt6/Qt6/lib/libicudata.so.73", "libQt6Core.so.6",
        "PyQt6/Qt6/plugins/platforms/libqxcb.so", "PyQt6/Qt6/plugins/platformthemes/libqxdgdesktopportal.so",
        "libxcb-cursor.so.0", "libxkbcommon-x11.so.0", "libpython3.12.so.1.0",
        "lib-dynload/_ctypes.cpython-312-x86_64-linux-gnu.so", "wti_player/ui/fonts/Outfit.ttf", "licences/GPL-3.0.txt",
    ])
    def test_this(self, name) -> None:
        assert build_linux.is_kept(name)
        assert build_linux.is_kept(name.replace("/", "\\"))

    @pytest.mark.parametrize("name", [
        "PyQt6/QtNetwork.abi3.so", "PyQt6/QtPdf.abi3.so", "PyQt6/Qt6/lib/libQt6Network.so.6", "libQt6Pdf.so.6",
        "PyQt6/Qt6/plugins/platformthemes/libqgtk3.so", "PyQt6/Qt6/plugins/xcbglintegrations/libqxcb-glx-integration.so",
        "PyQt6/Qt6/plugins/platforms/libqeglfs.so", "PyQt6/Qt6/translations/qt_de.qm",
        "libstdc++.so.6", "libgcc_s.so.1", "libX11.so.6", "libz.so.1", "libglib-2.0.so.0", "libzstd.so.1",
        "libOpenGL.so.0", "libpulse.so.0", "libdvdcss.so.2",
    ])
    def test_and_not_this(self, name) -> None:
        assert not build_linux.is_kept(name)

    def test_everything_of_qt_that_is_kept_is_on_the_list_of_licences(self) -> None:
        for name in (*build_linux.QT_LIBRARIES, *(plugin.split("/")[1] for plugin in build_linux.QT_PLUGINS),
                     *(f"{module}.abi3.so" for module in build_linux.QT_MODULES)):
            assert linux_parts.listed(name), name

    def test_no_library_is_expected_from_both_sides(self) -> None:
        assert not linux_parts.FROM_UBUNTU.keys() & linux_parts.FROM_THE_SYSTEM.keys()
        assert "libOpenGL.so.0" not in linux_parts.FROM_THE_SYSTEM

    def test_what_a_program_file_asks_for_is_read_from_the_file(self) -> None:
        asked = linux_parts.asks(elf(("libc.so.6", "libfoo.so.1"), glibc="2.34"))
        assert asked == linux_parts.Asks(("libc.so.6", "libfoo.so.1"), (2, 34))


class TestPeopleGetTheirOwnFileWindow:
    def test_qt_is_told_to_ask_the_desktop(self) -> None:
        [option, name] = x11.theme()
        assert option == "-platformtheme"
        assert f"platformthemes/libq{name}.so" in build_linux.QT_PLUGINS


# -- what a desktop reads ------------------------------------------------------------


class TestTheDesktopEntry:
    def test_it_names_the_program_the_icon_and_the_window(self) -> None:
        lines = dict(line.partition("=")[::2] for line in build_linux.desktop_entry().splitlines()[1:])
        assert lines["Name"] == APP_NAME == lines["StartupWMClass"]
        assert lines["Exec"] == "Goldwing %f" and lines["Icon"] == x11.DESKTOP_FILE == "com.wetheindies.Goldwing"
        assert {"AudioVideo", "Player"} <= set(lines["Categories"].split(";"))
        assert {"application/vnd.efi.iso", "application/x-cd-image", "x-content/video-dvd", "x-content/video-bluray",
                "x-content/audio-cdda"} <= set(lines["MimeType"].split(";"))

    def test_the_appstream_file(self) -> None:
        told = ET.fromstring(build_linux.appstream("2026-12-23"))
        assert told.findtext("id") == x11.DESKTOP_FILE and told.findtext("name") == APP_NAME
        release = told.find("releases/release")
        assert release is not None and release.attrib == {"version": VERSION, "date": "2026-12-23"}
        assert told.findtext("developer/name") == "We the Indies"
        assert not set(build_linux.appstream("2026-12-23") + build_linux.desktop_entry()) & {"\u2014", "\u2013", "!"}

    def test_the_icons_are_the_ones_windows_has(self) -> None:
        pictures = build_linux.icons()
        assert {16, 32, 48, 64, 128, 256} <= pictures.keys()
        for size, picture in pictures.items():
            assert struct.unpack(">II", picture[16:24]) == (size, size)

    @needs_links
    def test_the_folder_starts_the_program_and_nothing_before_it(self, program, tmp_path) -> None:
        folder = build_linux.make_appdir(program, tmp_path / "AppDir", "2026-12-23")
        start = folder / "AppRun"
        assert start.is_symlink() and start.resolve() == (folder / build_linux.HOME / "Goldwing").resolve()
        assert (folder / f"{x11.DESKTOP_FILE}.desktop").read_text() == build_linux.desktop_entry()
        assert (folder / ".DirIcon").read_bytes() == build_linux.icons()[256]
        assert (folder / f"usr/share/icons/hicolor/48x48/apps/{x11.DESKTOP_FILE}.png").is_file()
        for path in folder.rglob("*"):
            assert not path.is_symlink() or path.exists(), f"{path} leads nowhere"
            assert not path.is_symlink() or not os.readlink(path).startswith("/")

    @needs_links
    def test_dates_are_fixed_and_the_engines_are_kept(self, program, tmp_path) -> None:
        engine = program / "_internal" / "vlc" / "lib"
        engine.mkdir(parents=True)
        (engine / "libvlc.so.5").write_bytes(b"")
        os.utime(engine / "libvlc.so.5", (1000, 1000))
        folder = build_linux.make_appdir(program, tmp_path / "AppDir", "2026-12-23")
        build_linux.settle(folder, 2000)
        kept = folder / build_linux.HOME / "_internal" / "vlc" / "lib" / "libvlc.so.5"
        assert kept.stat().st_mtime == 1000
        assert {path.lstat().st_mtime for path in folder.rglob("*") if path != kept} == {2000}
        assert stat.S_IMODE((folder / build_linux.HOME / "Goldwing").stat().st_mode) == 0o755
        assert stat.S_IMODE(kept.stat().st_mode) == 0o644
        with pytest.raises(SystemExit, match="newer than the commit"):
            build_linux.settle(folder, 500)


# -- the source ----------------------------------------------------------------------


class TestTheSourceBesideIt:
    def test_the_names_are_like_the_others(self) -> None:
        assert linux_parts.APPIMAGE == f"GoldwingMediaPlayer-{VERSION}-Linux-x86_64.AppImage"
        assert linux_parts.SOURCE == f"GoldwingMediaPlayer-{VERSION}-Linux-source.tar"
        for paper in ("RELEASING.md", "README.md"):
            text = (REPO / paper).read_text(encoding="utf-8")
            assert "-Linux-x86_64.AppImage" in text, paper

    def test_the_runtimes_source_is_pinned(self) -> None:
        sources = build_linux.runtime_sources()
        assert {name.split("-")[0] for _hash, name, _address in sources} == {
            "type2", "fuse", "squashfuse", "musl", "zlib", "zstd", "mimalloc",
        }
        assert all(re.fullmatch("[0-9a-f]{64}", sha256) and address.startswith("https://") for sha256, _name, address in sources)

    def test_a_file_that_changed_at_its_address_stops_it(self, tmp_path) -> None:
        there = tmp_path / "there"
        there.write_bytes(b"something else")
        with pytest.raises(SystemExit, match="is not the file it was"):
            build_linux.fetch(there.as_uri(), tmp_path / "here", "0" * 64, tmp_path)

    def test_a_file_that_was_fetched_by_hand_is_taken(self, tmp_path) -> None:
        (tmp_path / "downloads").mkdir()
        (tmp_path / "downloads" / "musl.tar.gz").write_bytes(b"source")
        out = tmp_path / "musl.tar.gz"
        build_linux.fetch("https://nowhere.invalid/", out, hashlib.sha256(b"source").hexdigest(), tmp_path / "downloads")
        assert out.read_bytes() == b"source"

    def test_the_engine_and_its_source_have_to_be_of_one_build(self, monkeypatch, tmp_path) -> None:
        names = (fetch_vlc.LINUX_ARCHIVE, f"{fetch_vlc.LINUX_NAME}-source.tar")
        for name in names:
            (tmp_path / name).write_bytes(name.encode())
        digest = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
        (tmp_path / f"{fetch_vlc.LINUX_NAME}.sha256").write_text("".join(f"{digest[name]}  {name}\n" for name in names))
        monkeypatch.setattr(fetch_vlc, "LINUX_SHA256", digest[names[0]])
        build_linux.engine_source_fits(tmp_path)
        monkeypatch.setattr(fetch_vlc, "LINUX_SHA256", "0" * 64)
        with pytest.raises(SystemExit, match="not the one whose source"):
            build_linux.engine_source_fits(tmp_path)
        (tmp_path / names[1]).write_bytes(b"of the build before")
        with pytest.raises(SystemExit, match=r"source\.tar is not the one"):
            build_linux.engine_source_fits(tmp_path)


# -- the AppImage itself, when it has been built ---------------------------------------


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """The folder that is in the AppImage."""
    image = Path(os.environ.get("GOLDWING_APPIMAGE") or REPO / "dist" / "linux" / linux_parts.APPIMAGE)
    if not image.is_file():
        pytest.skip("no AppImage to check. Run: sudo tools/linux/build_app.sh WORK DOWNLOADS")
    beside = image.with_name(image.name + ".sha256").read_text(encoding="utf-8")
    assert beside == f"{hashlib.sha256(image.read_bytes()).hexdigest()}  {image.name}\n"
    where = tmp_path_factory.mktemp("appimage")
    subprocess.run([str(image.resolve()), "--appimage-extract"], cwd=where, check=True, stdout=subprocess.DEVNULL)
    return where / "squashfs-root"


@on_linux_only
class TestTheBuiltAppImage:
    def test_every_file_in_it_is_accounted_for(self, built) -> None:
        pytest.importorskip("PyInstaller")
        program = built / build_linux.HOME
        assert build_linux.unaccounted(program, build_linux.python_modules(program)) == []

    def test_no_name_in_all_of_it_is_a_lock_openers(self, built) -> None:
        assert linux_parts.lock_openers(built) == []

    def test_the_list_of_plugins_fits_the_plugins(self, built) -> None:
        """It holds the size and the date of each. One that does not match is opened again at every start."""
        plugins = built / build_linux.HOME / "_internal" / "vlc" / "lib" / "vlc" / "plugins"
        listed = (plugins / "plugins.dat").read_bytes()
        files = sorted(plugins.rglob("*_plugin.so"))
        assert len(files) == len(linux_parts.VLC_ALONE | linux_parts.PLUGINS.keys())
        for path in files:
            told = path.stat()
            name = str(path.relative_to(plugins)).encode() + b"\0"
            # The name, one byte about the plugin, the date, the size.
            after = listed.index(name) + len(name) + 1
            assert struct.unpack_from("<qQ", listed, after) == (int(told.st_mtime), told.st_size), path.name

    def test_the_desktop_reads_it(self, built) -> None:
        assert (built / f"{x11.DESKTOP_FILE}.desktop").read_text(encoding="utf-8").startswith(
            build_linux.desktop_entry().rstrip("\n"))
        assert os.readlink(built / "AppRun") == f"{build_linux.HOME}/Goldwing"
        assert mac_parts.texts_missing(
            built / build_linux.HOME / "_internal" / "licences", linux_parts.everything(), linux_parts.PARTS) == []
