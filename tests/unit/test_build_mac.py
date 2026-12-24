"""What Goldwing.app has to carry, and what must never be in it.

The Mac twin of ``test_build.py`` and of the build half of
``test_protected.py``. The checks at the top need no build, no VLC and no Mac.
The ones at the bottom read the built app when there is one.
"""

from __future__ import annotations

import hashlib
import plistlib
import ssl
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import build_exe  # noqa: E402
import build_mac  # noqa: E402
import fetch_vlc  # noqa: E402
import licence_notice  # noqa: E402

from wti_player.version import VERSION  # noqa: E402

#: The plugins that say, in their own words, that they are under the GPL with
#: no LGPL option. Read from each file's ``vlc_entry_license`` (VLC 3.0.23, and 3.0.24 on Windows).
GPL_ONLY = frozenset(
    """
    access_realrtsp audioscrobbler dolby_surround_decoder dummy export file_logger gestures
    headphone_channel_mixer hotkeys logger lua mediadirs mono motion mpc ncurses netsync oldrc
    podcast real rotate sap stats stream_out_cycle stream_out_rtp syslog t140 vod_rtsp
    x26410b x264 x265
    """.split()
)


class TestThePluginsThatAreKept:
    def test_nothing_that_opens_a_locked_dvd(self) -> None:
        assert not {name for name in build_mac.KEPT_PLUGINS if "dvd" in name.replace("dvdsub", "")}

    def test_nothing_the_windows_build_leaves_out(self) -> None:
        refused = {name[3:-len("_plugin.dll")] for name in build_exe.PLUGIN_EXCLUDES}
        assert not build_mac.KEPT_PLUGINS & refused

    def test_nothing_the_notice_does_not_name(self) -> None:
        # Windows does not carry these, so its notice has no line for them.
        assert not build_mac.KEPT_PLUGINS & {"taglib", "cdda"}

    def test_none_is_gpl_only(self) -> None:
        assert not build_mac.KEPT_PLUGINS & GPL_ONLY

    def test_nothing_that_reaches_out_or_looks_in(self) -> None:
        words = ("http", "tcp", "udp", "rtp", "ftp", "smb", "nfs", "srt", "rist", "upnp", "bonjour",
                 "chromecast", "capture", "screen", "stream_out", "access_output", "mux_", "adaptive")
        found = {n for n in build_mac.KEPT_PLUGINS for w in words if w in n and not n.startswith("demux")}
        assert not found

    def test_what_a_disc_needs_is_there(self) -> None:
        needed = {"libbluray", "access_concat", "imem", "prefetch", "filesystem", "ts", "ps", "avcodec", "auhal",
                  "caopengllayer", "vmem", "spudec", "freetype", "aiff", "flac", "videotoolbox"}
        assert needed <= build_mac.KEPT_PLUGINS


def test_a_descrambler_stops_the_build(tmp_path: Path) -> None:
    build_mac.refuse_a_descrambler(tmp_path)
    for name in ("libdvdnav_plugin.dylib", "libdvdread_plugin.dylib", "libdvdcss.2.dylib"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / name).write_bytes(b"")
        with pytest.raises(SystemExit, match="locked DVDs"):
            build_mac.refuse_a_descrambler(folder)


def test_a_blu_ray_reader_nobody_mended_stops_the_build(tmp_path: Path, monkeypatch) -> None:
    reader = tmp_path / build_mac.fetch_vlc.MAC_BLU_RAY_READER
    reader.parent.mkdir(parents=True)
    reader.write_bytes(b"as it came")
    monkeypatch.setattr(build_mac.fetch_vlc, "MAC_READER_MENDED", {})
    with pytest.raises(SystemExit, match="Play after a pause"):
        build_mac.refuse_a_reader_that_ends_the_program(tmp_path, "arm64")
    mended = {"arm64": hashlib.sha256(b"mended").hexdigest()}
    monkeypatch.setattr(build_mac.fetch_vlc, "MAC_READER_MENDED", mended)
    with pytest.raises(SystemExit, match="Play after a pause"):
        build_mac.refuse_a_reader_that_ends_the_program(tmp_path, "arm64")
    reader.write_bytes(b"mended")
    build_mac.refuse_a_reader_that_ends_the_program(tmp_path, "arm64")


def test_a_plugin_that_changed_its_name_stops_the_build(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "lib").mkdir(parents=True)
    (source / "plugins").mkdir()
    with pytest.raises(SystemExit, match="rename"):
        build_mac.trimmed_runtime(source, tmp_path / "out", "arm64")


def test_an_old_openssl_makes_a_test_build_or_none(monkeypatch, capsys) -> None:
    monkeypatch.setattr(ssl, "OPENSSL_VERSION_INFO", (1, 1, 1, 20, 15))
    with pytest.raises(SystemExit, match="does not go with the GPL"):
        build_mac.refuse_an_old_openssl(test=False)
    build_mac.refuse_an_old_openssl(test=True)
    assert "not to be handed out" in capsys.readouterr().out
    monkeypatch.setattr(ssl, "OPENSSL_VERSION_INFO", (3, 0, 13, 0, 0))
    build_mac.refuse_an_old_openssl(test=False)


class TestTheDiskImage:
    @pytest.fixture
    def tries(self, monkeypatch) -> list[str]:
        """What ``hdiutil`` says, one line for each time it is asked. Nothing said is an image made."""
        answers: list[str] = []

        def run(command, **_options) -> subprocess.CompletedProcess:
            said = answers.pop(0)
            return subprocess.CompletedProcess(command, 1 if said else 0, "", said)

        monkeypatch.setattr(build_mac.subprocess, "run", run)
        monkeypatch.setattr(build_mac.time, "sleep", lambda _seconds: None)
        return answers

    def test_a_busy_one_is_tried_again(self, tries, tmp_path, capsys) -> None:
        tries += ["hdiutil: create failed - Resource busy", ""]
        build_mac.image_of(tmp_path, tmp_path / "x.dmg")
        assert tries == []
        assert "Resource busy" in capsys.readouterr().out

    def test_one_that_stays_busy_stops_the_build(self, tries, tmp_path) -> None:
        tries += ["hdiutil: create failed - Resource busy"] * (build_mac.IMAGE_TRIES + 1)
        with pytest.raises(subprocess.CalledProcessError):
            build_mac.image_of(tmp_path, tmp_path / "x.dmg")
        assert len(tries) == 1

    def test_any_other_fault_stops_it_at_once_and_is_said(self, tries, tmp_path, capsys) -> None:
        tries += ["hdiutil: create failed - No space left on device", ""]
        with pytest.raises(subprocess.CalledProcessError):
            build_mac.image_of(tmp_path, tmp_path / "x.dmg")
        assert tries == [""]
        assert "No space left" in capsys.readouterr().out


def test_the_build_never_publishes() -> None:
    text = (REPO / "tools" / "build_mac.py").read_text(encoding="utf-8")
    for word in ("import publish", "publish.py", "notarytool", "Developer ID", "altool"):
        assert word not in text
    assert '"--sign", "-"' in text


class TestWhatTheAppSaysOfItself:
    def test_every_folder_question_has_an_answer(self) -> None:
        told = build_mac.info_plist("10.15")
        asked = [key for key in told if key.endswith("UsageDescription")]
        assert len(asked) == 5
        assert told["LSMinimumSystemVersion"] == "10.15"
        assert told["CFBundleShortVersionString"] == VERSION

    def test_it_never_takes_disc_images_from_the_mac(self) -> None:
        ranks = {kind["LSHandlerRank"] for kind in build_mac.info_plist()["CFBundleDocumentTypes"]}
        assert ranks == {"Alternate"}

    def test_the_notice_names_what_a_mac_build_adds(self, tmp_path: Path) -> None:
        (tmp_path / "plugins").mkdir()
        (tmp_path / "plugins" / "libavcodec_plugin.dylib").write_bytes(b"")
        text = licence_notice.notice(tmp_path)
        assert "FFmpeg" in text
        assert "PyObjC" in text and "Python Software Foundation" in text
        for name in licence_notice.MAC_LICENCE_FILES:
            assert name in text
        # Windows says exactly what it said before.
        assert "PyObjC" not in licence_notice.notice()

    def test_the_words_with_the_disk_image(self) -> None:
        text = build_mac.FIRST_OPEN
        assert "Privacy & Security" in text
        assert "\u2014" not in text and "\u2013" not in text


# -- the app itself, when it has been built ---------------------------------------


@pytest.fixture(scope="module", params=("arm64", "x86_64"))
def app(request) -> Path:
    built = REPO / "dist" / f"mac-{request.param}" / "Goldwing.app"
    if not built.is_dir():
        pytest.skip(f"no {request.param} build to check. Run: python tools/build_mac.py --test")
    return built


class TestTheBuiltApp:
    def test_it_cannot_open_a_locked_dvd(self, app: Path) -> None:
        build_mac.refuse_a_descrambler(app)
        plugins = app / "Contents" / "Resources" / "vlc" / "plugins"
        carried = {path.name for path in plugins.glob("*.dylib")}
        assert carried == {f"lib{name}_plugin.dylib" for name in build_mac.KEPT_PLUGINS}
        for path in plugins.glob("*.dylib"):
            assert b"libdvdcss" not in path.read_bytes(), path.name

    def test_the_licences_and_the_notice_are_inside(self, app: Path) -> None:
        folder = app / "Contents" / "Frameworks" / build_exe.LICENCE_DEST
        inside = {path.name for path in folder.iterdir()}
        assert {path.name for path in (REPO / "licences").glob("*.txt")} < inside
        assert set(licence_notice.MAC_LICENCE_FILES) < inside
        assert "PyObjC" in (folder / "LICENSE-NOTICE.txt").read_text(encoding="utf-8")

    def test_the_typefaces_the_bird_and_the_engine_are_where_goldwing_looks(self, app: Path) -> None:
        root = app / "Contents" / "Frameworks"
        assert any((root / build_exe.FONT_DEST).glob("*.ttf"))
        assert (root / build_exe.MARK_DEST / "goldwing.png").is_file()
        assert fetch_vlc.mac_is_installed(root / "vlc")
        assert (root / "vlc" / "plugins" / "plugins.dat").is_file()

    def test_what_was_left_out_is_out(self, app: Path) -> None:
        inside = [str(path.relative_to(app)) for path in app.rglob("*")]
        for word in ("QtNetwork", "QtPdf", "QtSvg", "numpy", "/PIL/"):
            assert not [name for name in inside if word in name], word

    def test_it_says_which_macos_it_needs(self, app: Path) -> None:
        told = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        assert told["CFBundleIdentifier"] == build_mac.BUNDLE_ID
        # As promised, and no more: a build made with a newer Qt asks for more.
        machine = app.parent.name.removeprefix("mac-")
        assert told["LSMinimumSystemVersion"] == build_mac.OLDEST_MACOS[machine]

    @pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac can read the seal on an app")
    def test_the_seal_is_whole_and_names_nobody(self, app: Path) -> None:
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        said = subprocess.run(["codesign", "-dv", str(app)], capture_output=True, text=True, check=True)
        assert "Signature=adhoc" in said.stderr


def test_a_file_reached_through_links_is_counted_once(tmp_path: Path) -> None:
    (tmp_path / "Resources" / "vlc").mkdir(parents=True)
    (tmp_path / "Resources" / "vlc" / "libvlc.dylib").write_bytes(b"\0" * 1000)
    try:
        (tmp_path / "Frameworks").symlink_to(tmp_path / "Resources", target_is_directory=True)
        (tmp_path / "again.dylib").symlink_to(tmp_path / "Resources" / "vlc" / "libvlc.dylib")
    except OSError:
        pytest.skip("this Windows account may not make links")
    assert build_mac.size_on_disk(tmp_path) == 1000
