"""The Mac app as it is built: every part of it loads, and every part is named.

Most of this is made of empty files with the right names and runs on any
machine. The last class looks into the built apps when there are some.
"""

from __future__ import annotations

import hashlib
import importlib.util
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import build_exe  # noqa: E402
import build_mac  # noqa: E402
import licence_notice  # noqa: E402
import linux_parts  # noqa: E402
import mac_import_proof  # noqa: E402
import mac_parts  # noqa: E402
import sign_mac  # noqa: E402
import win_parts  # noqa: E402

from tests.unit import test_mac_runtime  # noqa: E402

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac's own tools")
needs_links = pytest.mark.skipif(sys.platform == "win32", reason="a Mac app holds symlinks, which Windows refuses to make")


def packed(root: Path, *files: str, inside: bytes = b"") -> Path:
    """A folder with program files of these names in it."""
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xcf\xfa\xed\xfe" + inside)
    return root


def plugin(name: str) -> str:
    return f"plugins/lib{name}_plugin.dylib"


# -- a module macOS will not load --------------------------------------------------


class TestEveryMacModuleLoads:
    @on_a_mac
    def test_a_file_that_wants_a_swift_library_we_do_not_have_is_mended(self, tmp_path) -> None:
        found = importlib.util.find_spec("CoreMedia")
        if found is None or found.origin is None:
            pytest.skip("PyObjC's CoreMedia is not installed")
        theirs = next(Path(found.origin).parent.glob("_CoreMedia.*.so"))
        ours = tmp_path / "Goldwing.app" / theirs.name
        ours.parent.mkdir()
        thin = subprocess.run(["lipo", str(theirs), "-thin", "x86_64", "-output", str(ours)], capture_output=True)
        if thin.returncode != 0 or b"@rpath/libswiftCoreMedia" not in ours.read_bytes():
            pytest.skip("this PyObjC has no Intel file that asks for the Swift library")

        assert build_mac.use_the_macs_own_frameworks(ours.parent) == [ours]

        asked = subprocess.run(["otool", "-L", str(ours)], capture_output=True, text=True, check=True).stdout
        assert "@rpath" not in asked
        assert "/System/Library/Frameworks/CoreMedia.framework/" in asked
        subprocess.run(["codesign", "--verify", str(ours)], check=True)
        load = "import ctypes, sys; ctypes.CDLL(sys.argv[1])"
        intel = ["arch", "-x86_64", sys.executable, "-I", "-c"]
        if subprocess.run([*intel, "pass"], capture_output=True).returncode == 0:
            subprocess.run([*intel, load, str(ours)], check=True)
        assert build_mac.use_the_macs_own_frameworks(ours.parent) == []

    def test_a_module_that_will_not_load_stops_the_build(self, monkeypatch) -> None:
        ran = []

        def run(command, **_how):
            ran.append(command)
            return SimpleNamespace(returncode=1, stdout="", stderr="MediaPlayer will not load from Goldwing.app")

        monkeypatch.setattr(build_mac.subprocess, "run", run)
        with pytest.raises(SystemExit, match="MediaPlayer will not load"):
            build_mac.prove_the_modules_load(Path("Goldwing.app"), "x86_64")
        assert ran[0][:2] == ["arch", "-x86_64"]
        assert {"MediaPlayer", "GameController"} <= set(ran[0])

    @needs_links
    @pytest.mark.parametrize(("machine", "changed"), [("arm64", []), ("x86_64", ["one thread"])])
    def test_the_mending_and_the_notice_come_before_the_seal_and_the_proof_after(
        self, monkeypatch, tmp_path, machine, changed
    ) -> None:
        app = tmp_path / "Goldwing.app"
        (app / "Contents" / "Frameworks").mkdir(parents=True)
        (app / "Contents" / "Resources").mkdir()
        (app / "Contents" / "Info.plist").write_bytes(build_mac.plistlib.dumps({}))
        (tmp_path / "vlc").mkdir()
        done: list[str] = []
        monkeypatch.setattr(build_mac, "minimum_macos", lambda _app, _machine: "10.15")
        monkeypatch.setattr(build_mac, "use_the_macs_own_frameworks", lambda _app: done.append("mend"))
        monkeypatch.setattr(build_mac, "draw_on_one_thread", lambda _app: done.append("one thread"))
        monkeypatch.setattr(build_mac, "account_for", lambda _app, _licences: done.append("account"))
        monkeypatch.setattr(build_mac, "prove_the_modules_load", lambda _app, _machine: done.append("prove"))
        monkeypatch.setattr(build_mac.subprocess, "run", lambda command, **_how: done.append(command[1]))
        build_mac.finish(app, tmp_path / "vlc", tmp_path, machine)
        assert done == ["mend", *changed, "account", "--force", "--verify", "prove"]

    def test_only_the_apps_own_files_are_tried(self, monkeypatch, tmp_path) -> None:
        archive = SimpleNamespace(toc={"kept": (0, 0, 0)}, extract=lambda _name: compile("answer = 42", "kept", "exec"))
        monkeypatch.setattr(mac_import_proof, "python_modules", lambda _app: archive)
        finder = mac_import_proof.FromTheApp(tmp_path)
        assert finder.find_spec("json") is None  # Python's own
        spec = finder.find_spec("kept")
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        finder.exec_module(module)
        assert module.answer == 42
        with pytest.raises(ModuleNotFoundError, match="pytest is not in the app"):
            finder.find_spec("pytest")


# -- drawing without helper threads --------------------------------------------------


class TestTheIntelAppDrawsOnOneThread:
    #: As much of Qt as the change looks at.
    QT = """
        extern const char version[] = "Qt 6.4.3 (x86_64-little_endian-lp64)";
        struct QThreadPoolPrivate { static void *qtGuiInstance(); };
        int other() { return 7; }
        void *QThreadPoolPrivate::qtGuiInstance() { static int pool; return &pool; }
    """

    @staticmethod
    def library(app: Path, code: str) -> Path:
        core = app / "Contents/Frameworks/PyQt6/Qt6/lib/QtCore.framework/Versions/A/QtCore"
        core.parent.mkdir(parents=True)
        source = app / "core.cpp"
        source.write_text(code, encoding="utf-8")
        made = subprocess.run(
            ["clang++", "-arch", "x86_64", "-O1", "-fno-omit-frame-pointer", "-dynamiclib", "-o", str(core), str(source)],
            capture_output=True,
        )
        if made.returncode != 0:
            pytest.skip("no compiler here that makes Intel files")
        return core

    @on_a_mac
    def test_qt_answers_that_there_are_no_helpers(self, tmp_path) -> None:
        core = self.library(tmp_path, self.QT)
        before = core.read_bytes()
        assert build_mac.draw_on_one_thread(tmp_path) == core
        subprocess.run(["codesign", "--verify", "--strict", str(core)], check=True)
        intel = ["arch", "-x86_64", sys.executable, "-I", "-c"]
        if subprocess.run([*intel, "pass"], capture_output=True).returncode != 0:
            pytest.skip("this Python has no Intel half")
        ask = (
            "import ctypes, sys; core = ctypes.CDLL(sys.argv[1]); pool = core._ZN18QThreadPoolPrivate13qtGuiInstanceEv; "
            "pool.restype = ctypes.c_void_p; print(pool(), core._Z5otherv())"
        )
        assert subprocess.run([*intel, ask, str(core)], capture_output=True, text=True, check=True).stdout == "None 7\n"
        core.write_bytes(before)
        assert "None" not in subprocess.run([*intel, ask, str(core)], capture_output=True, text=True, check=True).stdout

    @on_a_mac
    @pytest.mark.parametrize("change", [("6.4.3", "6.5.0"), ("qtGuiInstance", "guiInstance")])
    def test_another_qt_stops_the_build(self, tmp_path, change) -> None:
        core = self.library(tmp_path, self.QT.replace(*change))
        before = core.read_bytes()
        with pytest.raises(SystemExit, match="not the one whose helper threads"):
            build_mac.draw_on_one_thread(tmp_path)
        assert core.read_bytes() == before


# -- what a build leaves behind ------------------------------------------------------


def pyinstaller(command, **_how) -> SimpleNamespace:
    """Leaves what PyInstaller does: the app, and the unwrapped folder beside it."""
    made = Path(command[command.index("--distpath") + 1])
    packed(made / "Goldwing.app", "Contents/MacOS/Goldwing")
    (made / "Goldwing").mkdir()
    return SimpleNamespace(returncode=0, stdout="")


class TestOnlyAFinishedAppReachesDist:
    @pytest.fixture
    def dist(self, monkeypatch, tmp_path) -> Path:
        monkeypatch.setattr(build_mac.sys, "platform", "darwin")
        monkeypatch.setattr(build_mac.platform, "machine", lambda: "arm64")
        monkeypatch.setattr(build_mac, "REPO", tmp_path)
        for name in ("refuse_an_old_openssl", "trimmed_runtime", "runtime_source", "gather_licences", "write_icon",
                     "write_spec", "finish"):
            monkeypatch.setattr(build_mac, name, lambda *_a, **_k: tmp_path)
        monkeypatch.setattr(build_mac.build_exe, "write_build_stamp", lambda _text: None)
        monkeypatch.setattr(build_mac, "stamp", lambda: "0000000 2026-01-01")
        monkeypatch.setattr(build_mac.subprocess, "run", pyinstaller)
        dist = tmp_path / "dist" / "mac-arm64"
        packed(dist / "Goldwing.app", "Contents/MacOS/the-last-build")
        (dist / "Goldwing-1.0.0-mac-arm64.dmg").write_bytes(b"the last build")
        return dist

    def test_one_that_passed(self, dist) -> None:
        assert build_mac.main(["--no-dmg"]) == 0
        assert [path.name for path in dist.iterdir()] == ["Goldwing.app"]
        assert [path.name for path in (dist / "Goldwing.app" / "Contents" / "MacOS").iterdir()] == ["Goldwing"]

    def test_one_that_was_refused_leaves_nothing_to_sign(self, dist, monkeypatch) -> None:
        def refused(*_what):
            raise SystemExit("Refusing to build.")

        monkeypatch.setattr(build_mac, "finish", refused)
        with pytest.raises(SystemExit, match="Refusing"):
            build_mac.main(["--no-dmg"])
        assert list(dist.iterdir()) == []

    def test_nor_does_one_that_never_got_that_far(self, dist, monkeypatch) -> None:
        monkeypatch.setattr(build_mac.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=3))
        assert build_mac.main(["--no-dmg"]) == 3
        assert list(dist.iterdir()) == []


# -- what the disk image says -------------------------------------------------------


class TestTheWordsOnTheDiskImage:
    @pytest.mark.parametrize("test_build", [True, False])
    def test_only_a_test_build_is_called_one(self, monkeypatch, tmp_path, test_build) -> None:
        said: list[str | None] = []

        def make_dmg(_app, _licences, image, _staging, read_me=build_mac.FIRST_OPEN):
            said.append(read_me)
            image.write_bytes(b"")
            return image

        monkeypatch.setattr(build_mac.sys, "platform", "darwin")
        monkeypatch.setattr(build_mac, "REPO", tmp_path)
        for name in ("refuse_an_old_openssl", "trimmed_runtime", "runtime_source", "gather_licences", "write_icon",
                     "write_spec", "finish"):
            monkeypatch.setattr(build_mac, name, lambda *_a, **_k: tmp_path)
        monkeypatch.setattr(build_mac.build_exe, "write_build_stamp", lambda _text: None)
        monkeypatch.setattr(build_mac.subprocess, "run", pyinstaller)
        monkeypatch.setattr(build_mac, "stamp", lambda: "0000000 2026-01-01")
        monkeypatch.setattr(build_mac, "make_dmg", make_dmg)
        assert build_mac.main(["--test"] if test_build else []) == 0

        [text] = said
        assert text is not None
        assert ("test build" in text) is test_build
        assert "Nobody has signed" in text
        assert "Open Anyway" in text

    def test_neither_text_has_a_dash_or_a_shout(self) -> None:
        for text in (build_mac.FIRST_OPEN, build_mac.NOT_SIGNED_YET):
            assert not set(text) & {"\u2014", "\u2013", "!"}

    def test_the_signed_one_tells_nobody_to_go_round_macos(self) -> None:
        text = (REPO / "tools" / "sign_mac.py").read_text(encoding="utf-8")
        assert "read_me=None" in text


# -- signing ------------------------------------------------------------------------


def test_an_old_plugin_list_never_passes_for_a_new_one(monkeypatch, tmp_path) -> None:
    app = packed(tmp_path / "Goldwing.app", "Contents/Resources/vlc/plugins/libts_plugin.dylib")
    old = app / "Contents" / "Resources" / "vlc" / "plugins" / "plugins.dat"
    old.write_bytes(b"sizes and dates from before the signing")
    monkeypatch.setattr(sign_mac, "run", lambda _command, **_how: "")
    # An engine that will not start on the signed files writes nothing at all.
    monkeypatch.setattr(sign_mac.fetch_vlc, "mac_write_cache", lambda *_where: old.is_file())
    with pytest.raises(sign_mac.NotReady, match="would not start"):
        sign_mac.sign_app(app, "NAME", "arm64", public=False)


# -- the notice and the licences ----------------------------------------------------


class TestEveryPartIsNamed:
    def test_every_plugin_that_is_kept_is_listed_once(self) -> None:
        assert not mac_parts.VLC_ALONE & mac_parts.PLUGINS.keys()
        assert mac_parts.VLC_ALONE | mac_parts.PLUGINS.keys() == build_mac.KEPT_PLUGINS

    def test_the_libraries_inside_the_plugins_are_named(self, tmp_path) -> None:
        text = licence_notice.notice(packed(tmp_path, *(plugin(name) for name in build_mac.KEPT_PLUGINS)))
        for name in ("LAME", "OpenJPEG", "libgsm", "GNU FriBidi", "libkate", "HarfBuzz", "libplacebo", "aribb24",
                     "libdvbpsi", "libudfread", "Yadif"):
            assert f"  {name}" in text, name
        assert "Lua" not in text
        assert "Code from FAAD2 is copyright (c) Nero AG, www.nero.com" in text
        assert "based in part on the work of the Independent JPEG Group" in text
        assert not set(text) & {"\u2014", "\u2013"}

    def test_the_libraries_inside_qt_and_python_are_named(self, tmp_path) -> None:
        text = licence_notice.notice(
            packed(tmp_path, "QtCore", "QtGui", "libqtiff.dylib", "libqwebp.dylib", "pyexpat.cpython-312-darwin.so",
                   "_decimal.cpython-312-darwin.so", "_lzma.cpython-312-darwin.so", "libcrypto.3.dylib")
        )
        for name in ("PCRE2", "HarfBuzz", "FreeType", "MD4C", "libtiff", "libwebp", "Expat", "libmpdec", "liblzma",
                     "OpenSSL (libssl, libcrypto)", "PyInstaller"):
            assert f"  {name}" in text, name

    def test_what_is_not_there_is_not_named(self, tmp_path) -> None:
        text = licence_notice.notice(packed(tmp_path, plugin("ts"), "libcrypto.1.1.dylib"))
        assert "FFmpeg" not in text and "FAAD2" not in text and "SLJIT" not in text
        assert "the Apache License 2.0" not in text
        assert "OpenSSL 1.1" in text

    def test_the_part_only_an_intel_qt_has(self, tmp_path) -> None:
        packed(tmp_path / "arm64", "QtCore")
        packed(tmp_path / "x86_64", "QtCore", inside=mac_parts.PARTS["sljit"].mark)
        assert "SLJIT" not in licence_notice.notice(tmp_path / "arm64")
        assert "SLJIT" in licence_notice.notice(tmp_path / "x86_64")

    def test_the_two_apps_have_two_qts_and_each_notice_names_its_own(self, tmp_path) -> None:
        # What the program files of Qt 6.4.3 and of Qt 6.9.2 really say.
        old = packed(tmp_path / "x86_64", "QtCore", inside=b", even though update-mime-info said it would exist.")
        packed(tmp_path / "x86_64", "QtGui")
        new = packed(tmp_path / "arm64", "QtCore")
        packed(tmp_path / "arm64", "QtGui", inside=b"QT_DISABLE_EMOJI_SEGMENTER")
        (old, old_wrong), (new, new_wrong) = mac_parts.look_through(old), mac_parts.look_through(new)
        assert {"mime", "tika", "emoji"} & old == {"mime"}
        assert {"mime", "tika", "emoji"} & new == {"tika", "emoji"}
        assert old_wrong == new_wrong == []

    def test_the_address_of_qts_source_is_for_the_qt_that_is_packed(self) -> None:
        pins = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        said = " ".join(licence_notice.mac_everything_else([]))
        for (macs, number), machine in zip(licence_notice.MAC_QT, ("x86_64", "arm64"), strict=True):
            assert f'"PyQt6-Qt6=={number}; sys_platform == \'darwin\' and platform_machine == \'{machine}\'"' in pins
            assert f"Qt {number}, in the app for {macs}" in said
            assert f"/archive/qt/{number[:3]}/{number}/" in said
        assert build_mac.QT_READ.startswith(f"Qt {licence_notice.MAC_QT[0][1]} ".encode())

    def test_a_mac_is_told_where_the_source_of_each_part_is(self, tmp_path) -> None:
        pins = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        packed(tmp_path, "QtCore")
        text = " ".join(licence_notice.notice(tmp_path).split())
        for (macs, number), machine in zip(licence_notice.MAC_PYQT, ("x86_64", "arm64"), strict=True):
            assert f'"PyQt6=={number}; sys_platform == \'darwin\' and platform_machine == \'{machine}\'"' in pins
            assert f"PyQt6 {number}, in the app for {macs}, is at https://pypi.org/project/PyQt6/{number}/" in text
        assert f"https://download.videolan.org/pub/videolan/vlc/{licence_notice.fetch_vlc.VLC_VERSION}/" in text
        assert f"from VLC {licence_notice.fetch_vlc.VLC_VERSION}. We changed one jump" in text
        assert f"https://pypi.org/project/python-vlc/{mac_parts.PYTHON_VLC}/" in text and "two addresses" not in text
        assert f'"python-vlc=={mac_parts.PYTHON_VLC}; sys_platform == \'darwin\'"' in pins

    def test_every_notice_says_who_sends_the_source(self, tmp_path) -> None:
        packed(tmp_path, "QtCore")
        for text in (licence_notice.notice(), licence_notice.notice(tmp_path), licence_notice.notice(linux=True)):
            assert f"write to {licence_notice.COMPANY}, at support@wetheindies.com, and" in " ".join(text.split())

    def test_every_text_the_notice_points_at_is_there_and_no_other(self) -> None:
        asked = {text for parts in (mac_parts.PARTS, win_parts.PARTS, linux_parts.PARTS) for part in parts.values() for text in part.texts}
        here = {str(path.relative_to(REPO / "licences").as_posix()) for path in (REPO / "licences").rglob("*.txt")}
        assert asked <= here | set(licence_notice.MAC_LICENCE_FILES)
        where = f"{mac_parts.TEXTS}/WHERE-FROM.txt"
        assert {name for name in here if "/" in name} == {name for name in asked if "/" in name} | {where}
        told = (REPO / "licences" / where).read_text(encoding="utf-8")
        for name in here - {where}:
            if "/" in name:
                assert name.split("/")[1] in told, name

    @pytest.mark.parametrize("name", ["libogg", "libvorbis", "Opus", "FLAC", "Speex", "Theora", "libass", "dav1d",
                                      "libsamplerate", "libxml2"])
    def test_the_texts_have_a_copyright_line_and_the_terms(self, name) -> None:
        text = (REPO / "licences" / mac_parts.TEXTS / f"{name}.txt").read_text(encoding="utf-8").lower()
        assert "copyright" in text
        assert "redistribution" in text or "permission" in text


class TestWhatStopsTheBuild:
    def test_a_file_nobody_listed(self, tmp_path) -> None:
        for name in (plugin("brand_new"), "_sqlite3.cpython-312-darwin.so", "libncurses.6.dylib"):
            _carried, wrong = mac_parts.look_through(packed(tmp_path / name.replace("/", "-"), name))
            assert [Path(name).name in line for line in wrong] == [True]

    def test_a_library_we_know_in_a_file_that_is_not_listed_as_having_it(self, tmp_path) -> None:
        _carried, wrong = mac_parts.look_through(packed(tmp_path, plugin("wav"), inside=b" inflate 1.3.1 Copyright"))
        assert len(wrong) == 1 and "libwav_plugin.dylib has zlib inside" in wrong[0]

    def test_a_library_nobody_has_read_the_licence_of(self, tmp_path) -> None:
        _carried, wrong = mac_parts.look_through(packed(tmp_path, plugin("avcodec"), inside=b"x265 [info]"))
        assert len(wrong) == 1 and "x265" in wrong[0]

    def test_an_ffmpeg_with_its_gpl_parts(self, tmp_path) -> None:
        # As in VLC 3.0.23. The notice says LGPL since 3.0.24.
        inside = b"Update your FFmpeg version to the newest one from Git libavcodec license: GPL version 2 or later"
        _carried, wrong = mac_parts.look_through(packed(tmp_path, plugin("avcodec"), inside=inside))
        assert len(wrong) == 1 and "FFmpeg under the GPL" in wrong[0]

    def test_a_python_package_nobody_listed(self) -> None:
        own = frozenset({"json", "os"})
        assert mac_parts.packages_unaccounted({"json.decoder", "AppKit", "vlc", "wti_player.shelf"}, own) == []
        [wrong] = mac_parts.packages_unaccounted({"certifi.core", "certifi"}, own)
        assert "certifi" in wrong

    def test_a_text_that_was_left_behind(self, tmp_path) -> None:
        [wrong] = mac_parts.texts_missing(tmp_path, {"libpng"})
        assert "libraries/libpng.txt" in wrong
        (tmp_path / "libraries").mkdir()
        (tmp_path / "libraries" / "libpng.txt").write_text("terms", encoding="utf-8")
        assert mac_parts.texts_missing(tmp_path, {"libpng"}) == []

    def test_the_finished_app_is_held_against_the_list(self, monkeypatch, tmp_path) -> None:
        app = packed(tmp_path / "Goldwing.app", "Contents/Frameworks/pyexpat.cpython-312-darwin.so")
        inside, beside = app / "Contents" / "Resources" / build_exe.LICENCE_DEST, tmp_path / "licences"
        for folder in (inside, beside):
            folder.mkdir(parents=True)
            (folder / build_mac.NOTICE).write_text("from before the app was made", encoding="utf-8")
        modules = SimpleNamespace(toc={"json": (), "wti_player": ()})
        monkeypatch.setattr(build_mac.mac_import_proof, "python_modules", lambda _app: modules)
        monkeypatch.setattr(build_mac.mac_parts, "texts_missing", lambda _folder, _carried: [])
        here = {"python-vlc": "3.0.1"}
        monkeypatch.setattr(build_mac.metadata, "version", here.__getitem__)
        with pytest.raises(SystemExit, match=r"This python-vlc is not 3\.0\.21203"):
            build_mac.account_for(app, beside)
        here["python-vlc"] = mac_parts.PYTHON_VLC
        build_mac.account_for(app, beside)
        for folder in (inside, beside):
            assert "  Expat, in Python" in (folder / build_mac.NOTICE).read_text(encoding="utf-8")
        packed(app, "Contents/Frameworks/libsomething.dylib")
        with pytest.raises(SystemExit, match=r"libsomething\.dylib"):
            build_mac.account_for(app, beside)


def test_the_texts_keep_their_folder_in_the_app(tmp_path) -> None:
    (tmp_path / "licences" / "libraries").mkdir(parents=True)
    (tmp_path / "licences" / "GPL-3.0.txt").write_text("terms", encoding="utf-8")
    (tmp_path / "licences" / "libraries" / "zlib.txt").write_text("terms", encoding="utf-8")
    spec = build_mac.write_spec(tmp_path / "goldwing.spec", icon=tmp_path / "x.icns", licences=tmp_path / "licences")
    text = spec.read_text(encoding="utf-8")
    for name, folder in (("GPL-3.0.txt", Path("licences")), ("zlib.txt", Path("licences") / "libraries")):
        [source] = (tmp_path / "licences").rglob(name)
        assert repr((str(source), str(folder))) in text


# -- the same for Windows -----------------------------------------------------------


class TestWindowsHasANoticeOfItsOwn:
    def test_the_five_texts_and_those_of_the_libraries_are_packed(self) -> None:
        packed: dict[str, set[str]] = {}
        for source, where in build_exe.licence_datas():
            packed.setdefault(where, set()).add(Path(source).name)
        assert packed["licences"] == {
            "Apache-2.0.txt", "GPL-2.0.txt", "GPL-3.0.txt", "LGPL-2.1.txt", "LGPL-3.0.txt",
        }
        assert packed["licences/libraries"] == {path.name for path in (REPO / "licences" / "libraries").glob("*.txt")}
        assert packed.get(".", {"LICENSE-NOTICE.txt"}) == {"LICENSE-NOTICE.txt"}

    def test_the_notice_names_every_part_and_nothing_of_the_macs(self) -> None:
        text = licence_notice.notice()
        for key in win_parts.everything():
            part = win_parts.PARTS[key]
            assert f"  {part.name}\n    by {part.holder}\n    {part.licence}\n" in text
            assert part.said in text and all(name in text for name in part.texts)
        for name in ("LAME", "OpenJPEG", "libgsm", "GNU FriBidi", "HarfBuzz", "libkate", "libdvbpsi", "aribb24",
                     "libudfread", "libplacebo", "GNU libintl", "Speex and SpeexDSP", "Yadif", "PCRE2", "PyQt6-sip",
                     "python-vlc", "PyInstaller", "libgcrypt", "GNU libiconv", "Fontconfig", "zlib-ng", "Zstandard"):
            assert f"  {name}" in text, name
        for words in ("PyObjC", "codesign", "Apple's sample code", "forkfd", "Intel Macs", "Lua", "zvbi", "liba52", "libdca"):
            assert words not in text, words
        assert not set(text) & {"\u2014", "\u2013"}

    def test_the_sentences_that_are_asked_for(self) -> None:
        text = licence_notice.notice()
        assert "Code from FAAD2 is copyright (c) Nero AG, www.nero.com" in text
        assert "based in part on the work of the Independent JPEG Group" in text
        assert "The FreeType Project (www.freetype.org). All rights reserved." in text

    def test_where_the_source_is(self) -> None:
        text = licence_notice.notice()
        assert f"https://download.qt.io/archive/qt/{win_parts.QT.rpartition('.')[0]}/{win_parts.QT}/" in text
        assert f"https://download.videolan.org/pub/videolan/vlc/{licence_notice.fetch_vlc.VLC_VERSION}/" in text
        assert f"https://pypi.org/project/PyQt6/{win_parts.PYQT}/" in text

    def test_every_plugin_that_is_packed_is_listed_once_and_no_other(self) -> None:
        assert not win_parts.VLC_ALONE & win_parts.PLUGINS.keys()
        if not (build_exe.VENDOR_VLC / "libvlc.dll").is_file():
            pytest.skip("run: python tools/fetch_vlc.py")
        packed = {Path(source).name for source, _where in build_exe.vlc_datas() if source.endswith("_plugin.dll")}
        assert {f"lib{name}_plugin.dll" for name in win_parts.VLC_ALONE | win_parts.PLUGINS.keys()} == packed

    def test_every_part_that_is_listed_is_used(self) -> None:
        assert win_parts.everything() == win_parts.PARTS.keys()


def windows_program(root: Path) -> Path:
    """A folder with every file the list has, each with the words of what the list puts in it."""
    names = [f"lib{name}_plugin.dll" for name in win_parts.VLC_ALONE | win_parts.PLUGINS.keys()]
    for name in (*win_parts.FILES, *names):
        path = root / ("Player.exe" if name == "Player.exe" else f"_internal/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        marks = [win_parts.PARTS[key].mark for key in win_parts.listed(name) or ()]
        path.write_bytes(b"\0".join([b"MZ", win_parts.VERSIONS.get(name, b""), *marks]))
    return root


class TestWhatStopsTheWindowsBuild:
    @pytest.fixture
    def program(self, tmp_path) -> Path:
        return windows_program(tmp_path / "dist" / "Player")

    def test_nothing_when_the_list_is_right(self, program) -> None:
        carried, wrong = win_parts.look_through(program)
        assert wrong == [] and win_parts.not_packed(carried) == []

    @pytest.mark.parametrize("name", [
        "libbrand_new_plugin.dll", "libzvbi_plugin.dll", "libaribcam_plugin.dll", "sqlite3.dll", "_sqlite3.pyd", "opengl32sw.dll",
        "api-ms-win-crt-heap-l1-1-0.dll", "without-an-ending",
    ])
    def test_a_file_nobody_listed(self, program, name) -> None:
        (program / "_internal" / name).write_bytes(b"MZ")
        [wrong] = win_parts.look_through(program)[1]
        assert name in wrong and "does not say what is in the file" in wrong

    def test_a_library_in_a_file_that_is_not_listed_as_having_it(self, program) -> None:
        with (program / "_internal" / "libwav_plugin.dll").open("ab") as handle:
            handle.write(win_parts.PARTS["zlib"].mark)
        # Python's zlib-ng leaves the same words, so both are named.
        zlib, zlib_ng = win_parts.look_through(program)[1]
        assert "libwav_plugin.dll has zlib inside" in zlib and "zlib-ng" in zlib_ng

    def test_a_library_that_is_not_there_any_more(self, program) -> None:
        (program / "_internal" / "libcdda_plugin.dll").write_bytes(
            b"\0".join(win_parts.PARTS[key].mark for key in win_parts.listed("libcdda_plugin.dll") if key != "cddb")
        )
        [wrong] = win_parts.look_through(program)[1]
        assert "libcdda_plugin.dll does not have libcddb inside" in wrong
        (program / "_internal" / "libcdda_plugin.dll").unlink()
        [gone, *_more] = win_parts.not_packed(win_parts.look_through(program)[0])
        assert "no file in the program holds it" in gone

    def test_a_library_nobody_has_read_the_licence_of(self, program) -> None:
        with (program / "_internal" / "libavcodec_plugin.dll").open("ab") as handle:
            handle.write(b"x265 [info]")
        [wrong] = win_parts.look_through(program)[1]
        assert "x265" in wrong

    def test_another_qt_than_the_notice_names(self, program) -> None:
        core = program / "_internal" / "Qt6Core.dll"
        core.write_bytes(core.read_bytes().replace(win_parts.VERSIONS[core.name], b"Qt 6.12.0 ("))
        [wrong] = win_parts.look_through(program)[1]
        assert "Qt6Core.dll is not the version" in wrong

    def test_another_engine_than_the_notice_names(self, program) -> None:
        core = program / "_internal" / "libvlccore.dll"
        core.write_bytes(core.read_bytes().replace(win_parts.VERSIONS[core.name], b"(LibVLC 3.0.21)"))
        [wrong] = win_parts.look_through(program)[1]
        assert "libvlccore.dll is not the version" in wrong

    def test_the_installer_packs_no_program_that_would_be_refused(self, program, monkeypatch) -> None:
        import build_installer

        monkeypatch.setattr(build_installer, "PAYLOAD", program)
        monkeypatch.setattr(build_exe, "python_modules", lambda _exe: {"vlc", "PyQt6.QtCore"})
        monkeypatch.setattr(build_installer, "find_iscc", lambda: pytest.fail("it went on to pack it"))
        (program / "_internal" / "stray.dll").write_bytes(b"MZ")
        with pytest.raises(SystemExit, match=r"stray\.dll"):
            build_installer.main([])

    def test_a_refused_program_leaves_nothing_to_hand_out(self, program, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(build_exe, "BUILD", tmp_path / "build")
        licences = program / "_internal" / build_exe.LICENCE_DEST
        for name in {text for part in win_parts.PARTS.values() for text in part.texts}:
            (licences / name).parent.mkdir(parents=True, exist_ok=True)
            (licences / name).write_text("terms", encoding="utf-8")
        notice = program / "_internal" / build_exe.NOTICE
        notice.write_text(licence_notice.notice(), encoding="utf-8")
        modules = {"json", "vlc", "PyQt6.QtCore", "wti_player.shelf"}
        # A real engine whose Blu-ray reader is not the one the notice speaks of.
        [reader] = build_exe.unaccounted(program, modules)
        assert "liblibbluray_plugin.dll is not the mended one" in reader
        made = (program / "_internal" / "liblibbluray_plugin.dll").read_bytes()
        monkeypatch.setattr(build_exe.fetch_vlc, "READER_MENDED", hashlib.sha256(made).hexdigest())
        assert build_exe.unaccounted(program, modules) == []
        build_exe.account_for(program, modules)
        assert (program / "Player.exe").is_file()

        # Python's own list is in stdlib_module_names. This package is not on it.
        [wrong] = build_exe.unaccounted(program, modules | {"distro.distro"})
        assert "distro" in wrong and win_parts.HERE in wrong
        (licences / "libraries" / "libgcrypt.txt").unlink()
        notice.write_text("from the last build", encoding="utf-8")
        text, stale = build_exe.unaccounted(program, modules)
        assert "libraries/libgcrypt.txt is missing" in text and build_exe.NOTICE in stale
        older = program.parent / f"Player-{build_exe.VERSION}.zip"
        older.write_bytes(b"from the last build")
        with pytest.raises(SystemExit, match="libgcrypt"):
            build_exe.account_for(program, modules)
        assert not program.exists()
        assert (tmp_path / "build" / "refused" / "Player.exe").is_file()
        assert not older.exists() and (tmp_path / "build" / "refused" / older.name).is_file()

    def test_only_windows_own_folders_are_searched_for_libraries(self, monkeypatch, tmp_path) -> None:
        asked = []

        def run(_command, env, **_how):
            asked.append(env["PATH"])
            return SimpleNamespace(returncode=3)

        monkeypatch.setattr(build_exe.sys, "platform", "win32")
        monkeypatch.setattr(build_exe.licence_notice, "main", lambda _args: 0)
        monkeypatch.setattr(build_exe, "write_spec", lambda path, onefile: path)
        monkeypatch.setattr(build_exe.subprocess, "run", run)
        windows = tmp_path / "Windows"
        monkeypatch.setenv("SystemRoot", str(windows))
        monkeypatch.setenv("PATH", str(tmp_path / "Java" / "bin"))
        assert build_exe.main([]) == 3
        assert asked == [build_exe.os.pathsep.join([str(windows / "System32"), str(windows)])]


# -- a test that must not go red on an ordinary Windows account ----------------------


def test_an_account_that_may_not_make_links_skips_and_does_not_fail(monkeypatch, tmp_path) -> None:
    def refused(*_how, **_more):
        raise OSError(22, "A required privilege is not held by the client")

    monkeypatch.setattr(Path, "symlink_to", refused)
    with pytest.raises(pytest.skip.Exception, match="may not make links"):
        test_mac_runtime.TestTheRefusal().test_one_reached_through_links_is_refused_too(tmp_path, monkeypatch)


# -- the app itself, when it has been built ------------------------------------------


class TestTheBuiltWindowsProgram:
    def test_every_file_in_it_is_accounted_for(self) -> None:
        pytest.importorskip("PyInstaller")
        program = REPO / "dist" / "Player"
        if not (program / "Player.exe").is_file():
            pytest.skip("no build to check. Run: python tools/build_exe.py")
        assert build_exe.unaccounted(program, build_exe.python_modules(program / "Player.exe")) == []


@pytest.fixture(scope="module", params=("arm64", "x86_64"))
def built(request) -> tuple[Path, str]:
    app = REPO / "dist" / f"mac-{request.param}" / "Goldwing.app"
    if not app.is_dir():
        pytest.skip(f"no {request.param} build to check. Run: python tools/build_mac.py --test")
    return app, request.param


class TestTheBuiltApp:
    def test_every_file_in_it_is_accounted_for(self, built) -> None:
        app, _machine = built
        carried, wrong = mac_parts.look_through(app)
        assert wrong == []
        folder = app / "Contents" / "Frameworks" / build_exe.LICENCE_DEST
        assert mac_parts.texts_missing(folder, carried | set(mac_parts.ALWAYS)) == []
        assert (folder / build_mac.NOTICE).read_text(encoding="utf-8") == licence_notice.notice(app)

    @on_a_mac
    def test_the_intel_app_draws_on_one_thread(self, built) -> None:
        app, machine = built
        core = app / "Contents/Frameworks/PyQt6/Qt6/lib/QtCore.framework/Versions/A/QtCore"
        if machine != "x86_64":
            pytest.skip("only the Intel app has the older Qt")
        names = subprocess.run(["nm", "-gU", str(core)], check=True, capture_output=True, text=True).stdout
        at = next(int(line.split()[0], 16) for line in names.splitlines() if line.endswith(build_mac.HELPERS))
        assert core.read_bytes()[at:at + 3] == b"\x31\xc0\xc3"

    @on_a_mac
    def test_the_play_key_and_the_game_controller_can_be_asked_for(self, built) -> None:
        app, machine = built
        pytest.importorskip("PyInstaller")
        if not (app / "Contents" / "Frameworks" / "Python.framework" / "Versions"
                / f"{sys.version_info.major}.{sys.version_info.minor}").is_dir():
            pytest.skip("the app was built with another Python, and its files only load in that one")
        if platform.machine() != machine and subprocess.run(
            ["arch", f"-{machine}", sys.executable, "-c", "pass"], capture_output=True
        ).returncode != 0:
            pytest.skip(f"this Mac cannot run {machine} programs")
        build_mac.prove_the_modules_load(app, machine)
