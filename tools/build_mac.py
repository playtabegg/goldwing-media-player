"""Build ``Goldwing.app`` and the disk image it travels in.

    python tools/build_mac.py --test      # a build for this desk
    python tools/build_mac.py --clean     # throw the caches away first
    python tools/build_mac.py --no-dmg    # stop at the app

The Mac half of ``build_exe.py``, and it makes the same promise: nothing here
signs, and nothing here talks to anybody. An app on Apple silicon will not run
at all without a seal on it, so the build is given the anonymous kind, which
names nobody and which macOS does not trust. A Mac that downloads the result
asks its owner to allow it by hand. Real signing is ``sign_mac.py``.

Builds are for one processor, the one this Python runs on. For the other::

    arch -x86_64 .venv-x86_64/bin/python tools/build_mac.py --test
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import plistlib
import re
import shutil
import ssl
import subprocess
import sys
import sysconfig
import time
from importlib import metadata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import build_exe  # noqa: E402
import fetch_vlc  # noqa: E402
import licence_notice  # noqa: E402
import mac_import_proof  # noqa: E402
import mac_parts  # noqa: E402

from wti_player.version import APP_NAME, COMPANY, SHORT_NAME, VERSION  # noqa: E402

BUNDLE_ID = "com.wetheindies.goldwing"

#: The part of VLC a disc player uses, by the middle of each file's name:
#: ``ts`` is ``libts_plugin.dylib``. A list of what is kept, because the
#: Mac runtime is one flat folder of 330 with no groups to pick from, and a
#: plugin nobody listed should stay out. No plugin here is for reaching a
#: network, a camera or a screen, or for writing a file. (FFmpeg, inside
#: avcodec, knows how to open an address. Goldwing gives the engine files.)
#: ``cdda`` is not here: a Mac hands over a CD's tracks as files, and that
#: plugin has a title lookup in it.
#: ``zvbi`` is not here either: two of its source files are under version 2 of
#: the GPL and no other, which does not go with version 3. ``telx`` reads the
#: same Teletext subtitles.
KEPT_PLUGINS = frozenset(
    """
    access_concat imem attachment filesystem libbluray vcd
    cache_block cache_read prefetch decomp inflate skiptags
    aiff asf au avi caf demux_cdg demux_stl demuxdump directory_demux diracsys es
    flacsys h26x image mjpeg mkv mp4 mpgv nsc nsv nuv ogg playlist ps pva rawaud
    rawdv rawvid subtitle tta ts ttml ty vc1 vobsub voc wav xa
    adpcm aes3 araw aribsub avcodec cc cdg cvdsub dav1d dvbsub faad flac g711 jpeg
    kate libass lpcm mad mpg123 oggspots opus png rawvideo scte18 scte27 speex
    spudec stl subsdec substx3g subsusf svcdsub telx textst theora uleaddvaudio
    videotoolbox vorbis webvtt
    packetizer_a52 packetizer_av1 packetizer_copy packetizer_dirac packetizer_dts
    packetizer_flac packetizer_h264 packetizer_hevc packetizer_mlp
    packetizer_mpeg4audio packetizer_mpeg4video packetizer_mpegaudio
    packetizer_mpegvideo packetizer_vc1
    audio_format equalizer float_mixer gain integer_mixer normvol samplerate scaletempo
    simple_channel_mixer spdif speex_resampler tospdif trivial_channel_mixer
    ugly_resampler
    auhal
    freetype tdummy
    chain cvpx grey_yuv i420_10_p010 i420_nv12 i420_rgb i420_yuy2 i422_i420 i422_yuy2
    rv32 swscale yuvp yuy2_i420 yuy2_i422
    blend deinterlace scale transform
    caopengllayer glconv_cvpx vdummy vmem vout_macosx
    xml
    """.split()
)

#: Of Qt and Python, what the app does not use. Matched against the path
#: inside the app. The first three are the ones build_exe.py takes out.
LEFT_OUT = ("QtPdf", "QtSvg", "QtNetwork", "qpdf", "qsvg", "iconengines", "/translations/")
UNUSED_MODULES = (
    "tkinter", "numpy", "matplotlib", "PyQt5", "PySide6", "test", "unittest", "PIL",
    "PyQt6.QtPdf", "PyQt6.QtSvg", "PyQt6.QtNetwork", "PyInstaller", "setuptools", "pip",
)

#: Read out by macOS the first time each folder is asked for.
READING = "Goldwing reads the disc, folder or image you open."

#: What Goldwing asks of macOS by name. Without any one of them the program
#: still runs and says nothing, so the build has to be the one to notice.
MAC_MODULES = ("objc", "AppKit", "MediaPlayer", "GameController")

#: What a copy needs while nobody has signed it. ``sign_mac.py`` makes the disk
#: image people download, and leaves this out.
_HOW_TO_OPEN = f"""1. Drag {SHORT_NAME} onto Applications.
2. Open {SHORT_NAME}. Your Mac says it could not check the program. Press Done.
3. Open System Settings, then Privacy & Security. Near the bottom, press Open Anyway.

The licences are in the Licences folder here, and inside the program too:
Help, then Open the licences.
"""
FIRST_OPEN = f"""{APP_NAME} {VERSION}

This is a test build. Nobody has signed it, so your Mac asks before it opens.

{_HOW_TO_OPEN}"""
NOT_SIGNED_YET = f"""{APP_NAME} {VERSION}

Nobody has signed this copy yet, so your Mac asks before it opens.

{_HOW_TO_OPEN}"""


#: What the notice is called, beside the licences.
NOTICE = "LICENSE-NOTICE.txt"


def runtime_source(machine: str) -> Path:
    source = fetch_vlc.mac_target(machine)
    if not fetch_vlc.mac_is_installed(source):
        raise SystemExit(f"{source} is empty. Run: python tools/fetch_vlc.py --arch {machine}")
    return source


def trimmed_runtime(source: Path, target: Path, machine: str) -> Path:
    """The kept plugins and the two libraries, with a plugin list of their own."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source / "lib", target / "lib", symlinks=True)
    (target / "plugins").mkdir()
    for name in sorted(KEPT_PLUGINS):
        plugin = source / "plugins" / f"lib{name}_plugin.dylib"
        if not plugin.is_file():
            raise SystemExit(f"{plugin.name} is not in {source}. Did VLC rename it?")
        shutil.copy2(plugin, target / "plugins")
    refuse_a_descrambler(target)
    refuse_a_reader_that_ends_the_program(target, machine)
    if not fetch_vlc.mac_write_cache(target, machine):
        raise SystemExit("libvlc would not start on the plugins that were kept.")
    return target


def refuse_a_descrambler(folder: Path) -> None:
    """Stop, if anything that opens a locked DVD is anywhere in ``folder``."""
    found = sorted(
        path.name for path in folder.rglob("*")
        if path.name.lower() in fetch_vlc.MAC_LEFT_OUT or "dvdcss" in path.name.lower()
    )
    if found:
        raise SystemExit(f"Refusing to build with {', '.join(found)}: it would open locked DVDs.")


def refuse_a_reader_that_ends_the_program(runtime: Path, machine: str) -> None:
    """Stop, unless libbluray is the one that somebody has mended and tried."""
    reader = runtime / fetch_vlc.MAC_BLU_RAY_READER
    mended = fetch_vlc.MAC_READER_MENDED.get(machine)
    if mended is None or hashlib.sha256(reader.read_bytes()).hexdigest() != mended:
        raise SystemExit(
            f"{reader.name} of VLC {fetch_vlc.VLC_VERSION} ends the program on Play after a pause, "
            "and this one is not mended. If the engine here is an older one, fetch it again: "
            f"python tools/fetch_vlc.py --force --arch {machine}. If not, see mac_mend_the_blu_ray_reader in that file."
        )


def gather_licences(folder: Path, runtime: Path) -> Path:
    """Every licence text the app has to travel with, and the notice that names them."""
    if folder.exists():
        shutil.rmtree(folder)
    shutil.copytree(REPO / "licences", folder)
    # These ask for their own words, and are not in the repository: they come
    # with the copies being packed, so they are always the right ones.
    texts = {"Python-LICENSE.txt": Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"}
    for name, package, called in (
        ("PyObjC", "pyobjc-framework-Cocoa", "LICENSE"),
        ("PyQt6-sip", "PyQt6-sip", "LICENSE"),
        ("PyInstaller", "pyinstaller", "COPYING"),
    ):
        for item in metadata.files(package) or ():
            if item.name.upper().startswith(called):
                texts[f"{name}-{called}.txt"] = Path(str(item.locate()))
    for name in licence_notice.MAC_LICENCE_FILES:
        if name not in texts or not texts[name].is_file():
            raise SystemExit(f"{name} was not found. The build will not ship without it.")
        shutil.copyfile(texts[name], folder / name)
    # The rest of the app is not made yet. account_for writes this again when it is.
    stop_for_licences(mac_parts.look_through(runtime)[1])
    (folder / NOTICE).write_text(licence_notice.notice(runtime), encoding="utf-8")
    return folder


def stop_for_licences(wrong: list[str]) -> None:
    if wrong:
        raise SystemExit("Refusing to build. The licences are not all accounted for:\n  " + "\n  ".join(wrong))


def account_for(app: Path, licences: Path) -> None:
    """Hold the notice against the finished app, and write down what is really there."""
    carried, wrong = mac_parts.look_through(app)
    modules = set(mac_import_proof.python_modules(app).toc)
    wrong += mac_parts.packages_unaccounted(modules, sys.stdlib_module_names)
    if metadata.version("python-vlc") != mac_parts.PYTHON_VLC:
        wrong.append(f"This python-vlc is not {mac_parts.PYTHON_VLC}, whose source {NOTICE} leads to")
    inside = app / "Contents" / "Resources" / build_exe.LICENCE_DEST
    wrong += mac_parts.texts_missing(inside, carried | set(mac_parts.ALWAYS))
    stop_for_licences(wrong)
    # In the app, and in the folder that goes on the disk image beside the app.
    for folder in (inside, licences):
        (folder / NOTICE).write_text(licence_notice.notice(app), encoding="utf-8")


def size_on_disk(folder: Path) -> int:
    """A Mac app is full of links to its own files. Each file counts once."""
    return sum(
        path.lstat().st_size for path in folder.rglob("*") if path.is_file() and not path.is_symlink()
    )


def write_icon(out: Path) -> Path:
    """The gold bird at the size and margin a Mac expects, in Apple's format."""
    import make_icon

    Image, _draw = make_icon._pillow()
    # Apple's grid: the plate is 824 of 1024, and the rest is clear.
    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    canvas.alpha_composite(make_icon.draw(824), (100, 100))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, format="ICNS")
    return out


def info_plist(minimum_macos: str = "") -> dict[str, object]:
    """What the app tells macOS about itself."""
    told: dict[str, object] = {
        "CFBundleName": SHORT_NAME,
        "CFBundleDisplayName": SHORT_NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHumanReadableCopyright": f"{COMPANY}. Under the GNU General Public License v3.",
        "LSApplicationCategoryType": "public.app-category.video",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "GCSupportsControllerUserInteraction": True,
        # Offered under Open With, and taking a disc dropped on the icon.
        # Alternate: a double-click on an image still does what it did before.
        "CFBundleDocumentTypes": [
            {
                "CFBundleTypeName": "Disc image",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.iso-image"],
            },
            {
                "CFBundleTypeName": "Disc or folder",
                "CFBundleTypeRole": "Viewer",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["public.volume", "public.folder"],
            },
        ],
    }
    for folder in ("RemovableVolumes", "DesktopFolder", "DocumentsFolder", "DownloadsFolder", "NetworkVolumes"):
        told[f"NS{folder}UsageDescription"] = READING
    if minimum_macos:
        told["LSMinimumSystemVersion"] = minimum_macos
    return told


def write_spec(path: Path, *, icon: Path, licences: Path) -> Path:
    datas = build_exe.font_datas() + build_exe.mark_datas()
    datas += [
        (str(item), str(Path(build_exe.LICENCE_DEST) / item.relative_to(licences).parent))
        for item in sorted(licences.rglob("*")) if item.is_file()
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'''# Generated by tools/build_mac.py. Edit that, not this.
# ruff: noqa
a = Analysis(
    [{str(REPO / "Player.pyw")!r}],
    pathex=[{str(REPO)!r}],
    datas={datas!r},
    hiddenimports=["vlc", "objc", "AppKit", "MediaPlayer", "GameController"],
    excludes={list(UNUSED_MODULES)!r},
)
LEFT_OUT = {LEFT_OUT!r}
kept = lambda entries: [e for e in entries if not any(word in "/" + e[0] for word in LEFT_OUT)]
a.binaries = kept(a.binaries)
a.datas = kept(a.datas)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name={SHORT_NAME!r}, console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name={SHORT_NAME!r}, upx=False)
app = BUNDLE(
    coll,
    name={SHORT_NAME + ".app"!r},
    icon={str(icon)!r},
    bundle_identifier={BUNDLE_ID!r},
    version={VERSION!r},
    info_plist={info_plist()!r},
)
''',
        encoding="utf-8",
    )
    return path


#: The oldest macOS each app is handed out for. The README says the same. Only
#: Intel Macs have Catalina, and nobody has tried Goldwing on a Mac older than it.
OLDEST_MACOS = {"arm64": "12.0", "x86_64": "10.15"}


def minimum_macos(app: Path, machine: str) -> str:
    """The oldest macOS every part of the app will load on, read from the parts.

    Never older than the one it is handed out for. Newer means that a part is
    of the wrong kind, most likely Qt: such an app still runs here, and
    ``sign_mac.py`` will not sign it.
    """
    from macholib.mach_o import LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
    from macholib.MachO import MachO

    major, minor = OLDEST_MACOS[machine].split(".")
    newest = (int(major), int(minor))
    for path in app.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            headers = MachO(str(path)).headers
        except (ValueError, OSError):
            continue  # not a program
        for header in headers:
            for load, command, _data in header.commands:
                if load.cmd == LC_BUILD_VERSION:
                    needs = int(command.minos)
                elif load.cmd == LC_VERSION_MIN_MACOSX:
                    needs = int(command.version)
                else:
                    continue
                newest = max(newest, (needs >> 16, needs >> 8 & 0xFF))
    return f"{newest[0]}.{newest[1]}"


def use_the_macs_own_frameworks(app: Path) -> list[Path]:
    """Mend each file that looks in the app for a Swift library the app does not have.

    PyObjC's Intel files for CoreMedia are made this way, and MediaPlayer needs
    them. What they want of ``libswiftCoreMedia`` is two plain functions that
    macOS keeps in CoreMedia itself, not in its own ``libswiftCoreMedia``, so
    the files are pointed at the framework. A file that wanted Swift from the
    library would not load after this, and prove_the_modules_load would say so.
    """
    mended = []
    for path, inside in mac_parts.programs(app):
        if b"@rpath/libswift" not in inside:
            continue
        told = subprocess.run(["otool", "-l", str(path)], check=True, capture_output=True, text=True).stdout
        asked = set(re.findall(r"^\s+name (@rpath/\S+) ", told, re.MULTILINE))
        change: list[str] = []
        for library in sorted(asked):
            name = re.fullmatch(r"@rpath/libswift(\w+)\.dylib", library)
            if name and not any(app.rglob(Path(library).name)):
                change += ["-change", library, f"/System/Library/Frameworks/{name[1]}.framework/Versions/A/{name[1]}"]
                asked.remove(library)
        if change:
            # The longer name only fits in the room the list of folders to look
            # in takes up, and with nothing left to look for, nobody reads that.
            if not asked:
                for folder in sorted(set(re.findall(r"^\s+path (\S+) \(offset", told, re.MULTILINE))):
                    change += ["-delete_rpath", folder]
            subprocess.run(["install_name_tool", *change, str(path)], check=True, capture_output=True)
            subprocess.run(["codesign", "--force", "--sign", "-", str(path)], check=True, capture_output=True)
            mended.append(path)
    return mended


#: The one place in Qt where drawing gets its helper threads, by its name in QtCore.
HELPERS = "__ZN18QThreadPoolPrivate13qtGuiInstanceEv"
#: The Qt whose every use of it somebody has read. All 41 can take none for an answer.
QT_READ = b"Qt 6.4.3 (x86_64"


def draw_on_one_thread(app: Path) -> Path:
    """Change one function of the Intel app's Qt, so that drawing gets no helper threads.

    Qt 6.4 shares the drawing of a larger shape among threads and waits for
    them. In an Intel app on an Apple chip that wait failed now and then while
    the threads were new ("condition_variable wait failed: Invalid argument"),
    and Goldwing was gone in its first seconds: in about one start of twenty.
    Whether a real Intel Mac does it too, nobody here can say. Qt has no switch
    for this. Every place in QtGui that asks for the helpers draws by itself
    when the answer is none, so the function now answers none. The rings of a
    disc are drawn twice as fast that way. The notice in the app says so.
    """
    core = app / "Contents/Frameworks/PyQt6/Qt6/lib/QtCore.framework/Versions/A/QtCore"
    names = subprocess.run(["nm", "-gU", str(core)], check=True, capture_output=True, text=True).stdout
    at = [int(line.split()[0], 16) for line in names.splitlines() if line.split()[-1] == HELPERS]
    inside = bytearray(core.read_bytes())
    # Last, the usual first two steps of a function on an Intel processor, so
    # that this cuts where a function begins.
    if QT_READ not in inside or len(at) != 1 or inside[at[0]:at[0] + 4] != b"\x55\x48\x89\xe5":
        raise SystemExit("This Qt is not the one whose helper threads we know how to turn off. See draw_on_one_thread.")
    inside[at[0]:at[0] + 3] = b"\x31\xc0\xc3"  # xor eax, eax; ret
    core.write_bytes(inside)
    subprocess.run(["codesign", "--force", "--sign", "-", str(core)], check=True, capture_output=True)
    return core


def prove_the_modules_load(app: Path, machine: str) -> None:
    """Stop, if the finished app has a Mac module in it that macOS will not load."""
    proof = [sys.executable, "-I", str(REPO / "tools" / "mac_import_proof.py"), str(app), *MAC_MODULES]
    done = subprocess.run(["arch", f"-{machine}", *proof], capture_output=True, text=True, check=False, timeout=300)
    if done.returncode != 0:
        raise SystemExit(
            "The app would run without part of itself: no play key, or no game controller, and not a word "
            f"about it.\n{(done.stdout + done.stderr)[-2000:]}"
        )


def finish(app: Path, runtime: Path, licences: Path, machine: str) -> None:
    """Put VLC in, mend and check the parts, write down which macOS it all needs, and seal the app."""
    refuse_a_descrambler(app)
    contents = app / "Contents"
    # Beside the rest of the resources, with a link where the program looks.
    # Copied as they are, so each file is byte for byte VideoLAN's own. Only the
    # reader of Blu-rays is not: see mac_mend_the_blu_ray_reader in fetch_vlc.py.
    shutil.copytree(runtime, contents / "Resources" / "vlc", symlinks=True)
    (contents / "Frameworks" / "vlc").symlink_to("../Resources/vlc")
    use_the_macs_own_frameworks(app)
    if machine == "x86_64":
        draw_on_one_thread(app)
    account_for(app, licences)
    told = contents / "Info.plist"
    plist = plistlib.loads(told.read_bytes())
    plist["LSMinimumSystemVersion"] = minimum_macos(app, machine)
    told.write_bytes(plistlib.dumps(plist))
    print(f"needs macOS {plist['LSMinimumSystemVersion']} or later")
    # "-" is nobody. The parts were sealed as they were made; this is the lid.
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True, capture_output=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    prove_the_modules_load(app, machine)


def make_dmg(app: Path, licences: Path, out: Path, staging: Path, read_me: str | None) -> Path:
    """The app, a way into Applications, the licences, and how to open it when nobody has signed it."""
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    # ditto, not copytree: it keeps the seal, the links and the dates.
    subprocess.run(["ditto", str(app), str(staging / app.name)], check=True)
    (staging / "Applications").symlink_to("/Applications")
    shutil.copytree(licences, staging / "Licences")
    if read_me is not None:
        (staging / "Read me first.txt").write_text(read_me, encoding="utf-8")
    image_of(staging, out)
    shutil.rmtree(staging)
    return out


#: Now and then macOS finds the image it is making busy, mostly when the Mac is. It passes.
IMAGE_TRIES = 5


def image_of(folder: Path, out: Path) -> None:
    """The disk image itself. A busy one is tried again, and what went wrong is always said."""
    command = ["hdiutil", "create", "-volname", f"{SHORT_NAME} {VERSION}", "-srcfolder", str(folder),
               "-fs", "HFS+", "-format", "UDZO", str(out)]
    for left in reversed(range(IMAGE_TRIES)):
        out.unlink(missing_ok=True)
        made = subprocess.run(command, capture_output=True, text=True)
        if made.returncode == 0:
            return
        print((made.stderr or made.stdout).strip())
        if not left or "busy" not in made.stderr:
            made.check_returncode()
        time.sleep(10)


#: Packed in the app, and not looked at by the stamp both systems share.
ALSO_PACKED = ("Player.pyw", "licences", "pyproject.toml")


def stamp() -> str:
    """The commit and the day, with a ``+`` after the commit when anything packed is not in it."""
    commit, _, day = build_exe.build_stamp_text().partition(" ")
    if not commit.endswith("+") and commit != "unknown":
        unsaved = subprocess.run(
            ["git", "status", "--porcelain", "--", *ALSO_PACKED],
            capture_output=True, text=True, check=True, cwd=str(build_exe.REPO), timeout=10,
        ).stdout.strip()
        commit += "+" if unsaved else ""
    return f"{commit} {day}"


def refuse_an_old_openssl(test: bool) -> None:
    """OpenSSL before 3 is under terms the GPL does not allow it to be handed out with."""
    if ssl.OPENSSL_VERSION_INFO[0] >= 3:
        return
    said = (
        f"This Python carries {ssl.OPENSSL_VERSION}. Its licence does not go with the GPL, and it gets "
        "no more fixes. Build with Python 3.12 from python.org."
    )
    if not test:
        raise SystemExit(said + "\nFor a build that stays on this desk, add --test.")
    print(f"TEST BUILD, not to be handed out. {said}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clean", action="store_true", help="clear build caches first")
    parser.add_argument("--no-dmg", action="store_true", help="stop once the app is made")
    parser.add_argument("--test", action="store_true", help="a build that will not be handed out")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        raise SystemExit("An app for a Mac is built on a Mac.")
    refuse_an_old_openssl(args.test)

    machine = platform.machine()
    build, dist = REPO / "build" / f"mac-{machine}", REPO / "dist" / f"mac-{machine}"
    if args.clean and build.exists():
        shutil.rmtree(build)
    app, image = dist / f"{SHORT_NAME}.app", dist / f"{SHORT_NAME}-{VERSION}-mac-{machine}{'-test' if args.test else ''}.dmg"
    # An app in dist is one that passed. The last one goes before anything
    # else, so a build that stops leaves nothing there to sign by mistake.
    shutil.rmtree(app, ignore_errors=True)
    for old in dist.glob(f"{SHORT_NAME}-*.dmg"):
        old.unlink()
    made = build / "made"
    shutil.rmtree(made, ignore_errors=True)
    started = time.monotonic()

    runtime = trimmed_runtime(runtime_source(machine), build / "vlc", machine)
    licences = gather_licences(build / "licences", runtime)
    icon = write_icon(build / "Goldwing.icns")
    built_from = stamp()
    build_exe.write_build_stamp(built_from)
    print(f"build stamp {built_from}")
    spec = write_spec(build / "goldwing.spec", icon=icon, licences=licences)

    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
         "--distpath", str(made), "--workpath", str(build / "work"), str(spec)],
        cwd=str(REPO), check=False,
    )
    if result.returncode != 0:
        return result.returncode
    finish(made / app.name, runtime, licences, machine)
    dist.mkdir(parents=True, exist_ok=True)
    (made / app.name).rename(app)
    # PyInstaller leaves the unwrapped folder beside the app. Only the app goes out.
    shutil.rmtree(made)
    print(f"{app}\n  {size_on_disk(app) / 1_048_576:.1f} MB, in {time.monotonic() - started:.0f}s")

    if not args.no_dmg:
        make_dmg(app, licences, image, build / "dmg", FIRST_OPEN if args.test else NOT_SIGNED_YET)
        print(f"{image}\n  {image.stat().st_size / 1_048_576:.1f} MB\n  sha256 {build_exe.sha256(image)}")
    print("Unsigned. Signing is a publish step, never a build step.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
