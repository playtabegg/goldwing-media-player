"""Build Goldwing for Linux: the program, and the AppImage it travels in.

    python tools/build_linux.py --downloads DIR --out DIR --source

``tools/linux/build_app.sh`` runs this inside Ubuntu 22.04, with everything in
place. DIR holds appimagetool, the AppImage runtime and the source of the engine.

An AppImage is one file. Its front is a small program that opens the rest as a
folder, for as long as Goldwing runs, and starts what is in there. Nothing is
installed. The Linux half of ``build_exe.py`` makes the same promise as the
others: nothing here signs, and nothing here talks to anybody, save for the
sources ``--source`` has to fetch.

What is not packed matters as much. The parts that belong to a computer, such as
the graphics driver and what the driver needs, have to be that computer's own.
``linux_parts.py`` knows both lists, and holds them against what was packed.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import time
import urllib.request
from collections.abc import Iterable
from importlib import metadata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import build_exe  # noqa: E402
import build_mac  # noqa: E402
import fetch_vlc  # noqa: E402
import licence_notice  # noqa: E402
import linux_parts  # noqa: E402
import mac_parts  # noqa: E402
import publish  # noqa: E402

from wti_player.ui.x11 import DESKTOP_FILE  # noqa: E402
from wti_player.version import APP_NAME, COMPANY, SHORT_NAME, VERSION  # noqa: E402

RECIPE = REPO / "tools" / "linux"
NOTICE = build_exe.NOTICE

#: Where the program lies in the AppImage.
HOME = "usr/lib/goldwing"

#: Of Qt, what Goldwing uses. A list of what is kept, because Qt for Linux comes
#: whole, and a part nobody listed should stay out.
QT_LIBRARIES = frozenset(
    {f"libQt6{name}.so.6" for name in ("Core", "Gui", "Widgets", "DBus", "XcbQpa", "WaylandClient")}
    | {f"libicu{name}.so.73" for name in ("data", "i18n", "uc")}
)
#: ``xcb`` draws the window. ``offscreen`` and ``minimal`` need no screen: tests
#: use them. The Wayland ones are for one message, that Goldwing needs X11 and
#: this desktop has none. The portal is how a program asks a desktop for its own
#: window to choose a file.
QT_PLUGINS = frozenset(
    """
    platforms/libqxcb.so platforms/libqoffscreen.so platforms/libqminimal.so platforms/libqwayland-generic.so
    wayland-shell-integration/libxdg-shell.so wayland-decoration-client/libbradient.so
    platformthemes/libqxdgdesktopportal.so
    platforminputcontexts/libcomposeplatforminputcontextplugin.so
    platforminputcontexts/libibusplatforminputcontextplugin.so
    imageformats/libqgif.so imageformats/libqicns.so imageformats/libqico.so imageformats/libqjpeg.so
    imageformats/libqtga.so imageformats/libqtiff.so imageformats/libqwbmp.so imageformats/libqwebp.so
    """.split()
)
QT_MODULES = ("QtCore", "QtGui", "QtWidgets", "QtDBus")

UNUSED_MODULES = (
    *build_mac.UNUSED_MODULES, "distro", "sqlite3", "curses", "readline", "objc", "AppKit", "MediaPlayer", "GameController",
)

#: What a desktop calls the discs and files Goldwing opens. A disc image has one
#: name on newer systems and two on older ones.
KINDS = (
    "application/vnd.efi.iso", "application/x-cd-image", "application/x-iso9660-image",
    "x-content/video-dvd", "x-content/video-bluray", "x-content/audio-cdda",
)
SUMMARY = "Play DVDs, Blu-rays, audio CDs and disc images"


# -- what is packed ----------------------------------------------------------------


def is_kept(name: str) -> bool:
    """Is this one of the files PyInstaller found that belongs in the program? By its place in it."""
    path = name.replace("\\", "/")
    file = path.rpartition("/")[2]
    if "/plugins/" in path and path.startswith("PyQt6/"):
        return path.partition("/plugins/")[2] in QT_PLUGINS
    if path.startswith("PyQt6/Qt6/"):
        return file in QT_LIBRARIES
    if path.startswith("PyQt6/"):
        return file.startswith((*(f"{module}." for module in QT_MODULES), "sip."))
    if re.fullmatch(r"lib.+\.so[.\d]*", file):
        return file in QT_LIBRARIES or file in linux_parts.FROM_UBUNTU or file.startswith("libpython3")
    return True


def kept(entries: Iterable[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    return [entry for entry in entries if is_kept(entry[0])]


def refuse_another_builder() -> None:
    """The list of licences was read for these versions, and the program runs on what it was built on or newer."""
    wrong: list[str] = []
    if not sys.platform.startswith("linux") or platform.machine() != "x86_64":
        raise SystemExit("The AppImage is built on 64-bit Linux. See tools/linux/README.md.")
    glibc = tuple(int(part) for part in platform.libc_ver()[1].split(".")[:2])
    if glibc != linux_parts.GLIBC:
        wrong.append(f"glibc {platform.libc_ver()[1]}, and not Ubuntu 22.04's")
    if platform.python_version() != linux_parts.PYTHON:
        wrong.append(f"Python {platform.python_version()}, and not {linux_parts.PYTHON}")
    for name, number in (
        ("PyQt6", linux_parts.PYQT), ("PyQt6-Qt6", linux_parts.QT), ("PyQt6-sip", linux_parts.SIP),
        ("python-vlc", linux_parts.PYTHON_VLC), ("pyinstaller", linux_parts.PYINSTALLER),
    ):
        if metadata.version(name) != number:
            wrong.append(f"{name} {metadata.version(name)}, and not {number}")
    if wrong:
        raise SystemExit("Refusing to build here. This is " + ";\n  ".join(wrong) + "\nUse tools/linux/build_app.sh.")


def gather_licences(folder: Path) -> Path:
    """Every licence text the program has to travel with, and the notice that names them."""
    if folder.exists():
        shutil.rmtree(folder)
    shutil.copytree(REPO / "licences", folder)
    texts = {"Python-LICENSE.txt": Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"}
    for name, package, called in (("PyQt6-sip", "PyQt6-sip", "LICENSE"), ("PyInstaller", "pyinstaller", "COPYING")):
        for item in metadata.files(package) or ():
            if item.name.upper().startswith(called):
                texts[f"{name}-{called}.txt"] = Path(str(item.locate()))
    for name in licence_notice.LINUX_LICENCE_FILES:
        if name not in texts or not texts[name].is_file():
            raise SystemExit(f"{name} was not found. The build will not ship without it.")
        shutil.copyfile(texts[name], folder / name)
    (folder / NOTICE).write_text(licence_notice.notice(linux=True), encoding="utf-8")
    return folder


def write_spec(path: Path, *, licences: Path) -> Path:
    datas = build_exe.font_datas() + build_exe.mark_datas()
    datas += [
        (str(item), str(Path(build_exe.LICENCE_DEST) / item.relative_to(licences).parent))
        for item in sorted(licences.rglob("*")) if item.is_file()
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'''# Generated by tools/build_linux.py. Edit that, not this.
# ruff: noqa
import sys
sys.path.insert(0, {str(REPO / "tools")!r})
import build_linux

a = Analysis(
    [{str(REPO / "Player.pyw")!r}],
    pathex=[{str(REPO)!r}],
    datas={datas!r},
    hiddenimports=["vlc", "PyQt6.QtDBus"],
    excludes={list(UNUSED_MODULES)!r},
)
a.binaries = build_linux.kept(a.binaries)
a.datas = build_linux.kept(a.datas)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name={SHORT_NAME!r}, console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name={SHORT_NAME!r}, upx=False)
''',
        encoding="utf-8",
    )
    return path


def put_the_engine_in(program: Path, engine: Path) -> Path:
    """The engine's files as they are, with their dates: libvlc's list of plugins holds the date of each."""
    if not fetch_vlc.linux_is_installed(engine):
        raise SystemExit(f"{engine} is empty. Run: python tools/fetch_vlc.py")
    inside = program / "_internal" / "vlc"
    shutil.copytree(engine / "lib", inside / "lib")
    return inside


def python_modules(program: Path) -> set[str]:
    modules: set[str] = build_exe.python_modules(program / SHORT_NAME)
    return modules


def unaccounted(program: Path, modules: set[str]) -> list[str]:
    """What is wrong with the program in ``program``: the licences, what it needs, and what it must not have."""
    wrong: list[str]
    carried, wrong = linux_parts.look_through(program)
    wrong += linux_parts.not_packed(carried)
    wrong += linux_parts.not_found(program)
    wrong += linux_parts.lock_openers(program)
    wrong += mac_parts.packages_unaccounted(modules, sys.stdlib_module_names, linux_parts.PACKAGES, linux_parts.HERE)
    licences = program / "_internal" / build_exe.LICENCE_DEST
    wrong += mac_parts.texts_missing(licences, linux_parts.everything(), linux_parts.PARTS)
    notice = licences / NOTICE
    if not notice.is_file() or notice.read_text(encoding="utf-8") != licence_notice.notice(linux=True):
        wrong.append(f"The program does not carry the {NOTICE} of this build")
    return wrong


def account_for(program: Path, modules: set[str]) -> None:
    wrong = unaccounted(program, modules)
    if wrong:
        raise SystemExit("Refusing this build:\n  " + "\n  ".join(wrong) + f"\nIt is in {program}, to look at.")


# -- what a desktop reads ----------------------------------------------------------


def desktop_entry() -> str:
    """What puts Goldwing in a menu, once a program that looks after AppImages is there to read it."""
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        f"Name={APP_NAME}",
        "GenericName=Media player",
        f"Comment={SUMMARY}",
        f"Exec={SHORT_NAME} %f",
        f"Icon={DESKTOP_FILE}",
        "Terminal=false",
        "Categories=AudioVideo;Audio;Video;Player;",
        f"MimeType={';'.join(KINDS)};",
        # The second word of the window's WM_CLASS, which Qt makes of the name.
        f"StartupWMClass={APP_NAME}",
        "",
    ])


def appstream(day: str) -> str:
    """The same for a shop of programs, in AppStream's words."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>{DESKTOP_FILE}</id>
  <name>{APP_NAME}</name>
  <summary>{SUMMARY}</summary>
  <metadata_license>FSFAP</metadata_license>
  <project_license>GPL-3.0-or-later</project_license>
  <developer id="com.wetheindies">
    <name>{COMPANY.partition(',')[0]}</name>
  </developer>
  <description>
    <p>Goldwing plays unprotected DVDs and Blu-rays, audio CDs, album folders (WAV files with a cue sheet), disc folders and disc images, with the menus, chapters and artwork that came on the disc.</p>
    <p>Goldwing needs no account and no internet. Copy-protected commercial discs do not play.</p>
  </description>
  <launchable type="desktop-id">{DESKTOP_FILE}.desktop</launchable>
  <url type="homepage">https://github.com/playtabegg/goldwing-media-player</url>
  <url type="bugtracker">https://github.com/playtabegg/goldwing-media-player/issues</url>
  <content_rating type="oars-1.1" />
  <releases>
    <release version="{VERSION}" date="{day}" />
  </releases>
</component>
"""


def icons(ico: Path = build_exe.ICON) -> dict[int, bytes]:
    """The pictures inside the Windows icon, by their size. Each is a PNG file as it is."""
    inside = ico.read_bytes()
    found = {}
    for number in range(struct.unpack_from("<H", inside, 4)[0]):
        width, *_rest, size, at = struct.unpack_from("<BBBBHHII", inside, 6 + 16 * number)
        picture = inside[at:at + size]
        if not picture.startswith(b"\x89PNG"):
            raise SystemExit(f"{ico.name} holds a picture that is not a PNG. Run: python tools/make_icon.py")
        found[width or 256] = picture
    return found


def make_appdir(program: Path, folder: Path, day: str) -> Path:
    """The folder the AppImage opens. Its start is the program itself.

    There is no script in front of it, so nothing is set that a web browser or a
    file manager opened from Goldwing would be given along.
    """
    if folder.exists():
        shutil.rmtree(folder)
    (folder / HOME).parent.mkdir(parents=True)
    # Links stay links. Dates stay too.
    shutil.copytree(program, folder / HOME, symlinks=True)
    (folder / "AppRun").symlink_to(f"{HOME}/{SHORT_NAME}")
    share = folder / "usr" / "share"
    entry = share / "applications" / f"{DESKTOP_FILE}.desktop"
    told = share / "metainfo" / f"{DESKTOP_FILE}.appdata.xml"
    pictures = icons()
    for path, content in (
        (entry, desktop_entry().encode()),
        (told, appstream(day).encode()),
        *((share / "icons" / "hicolor" / f"{size}x{size}" / "apps" / f"{DESKTOP_FILE}.png", picture)
          for size, picture in pictures.items()),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    # At the top as well, where a file manager and appimagetool look.
    (folder / entry.name).symlink_to(entry.relative_to(folder))
    (folder / f"{DESKTOP_FILE}.png").write_bytes(pictures[max(pictures)])
    (folder / ".DirIcon").symlink_to(f"{DESKTOP_FILE}.png")
    return folder


def settle(folder: Path, when: int) -> None:
    """One date and plain permissions on everything, so that two builds come out the same.

    The engine keeps its dates, which its list of plugins holds.
    """
    engine = folder / HOME / "_internal" / "vlc"
    for path in [*sorted(folder.rglob("*"), reverse=True), folder]:
        if not path.is_symlink():
            starts = path.is_dir() or path.name == SHORT_NAME
            path.chmod(0o755 if starts else 0o644)
        if engine in path.parents and path.is_file():
            if path.stat().st_mtime > when:
                raise SystemExit(f"{path.name} is newer than the commit that is built, and its date would not be kept.")
            continue
        os.utime(path, (when, when), follow_symlinks=False)


# -- the AppImage ------------------------------------------------------------------

#: Both are pinned here too, because the notice speaks of what is in the runtime.
APPIMAGETOOL = ("appimagetool-x86_64.AppImage", "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0")
RUNTIME = ("runtime-x86_64", "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d")


def given(downloads: Path, name: str, sha256: str) -> Path:
    path = downloads / name
    if not path.is_file() or build_exe.sha256(path) != sha256:
        raise SystemExit(f"{name} is not in {downloads}, or is another one than the hash in the recipe.")
    return path


def make_appimage(folder: Path, out: Path, downloads: Path, work: Path, when: int) -> Path:
    # Through a copy, so that nobody has to allow the download itself to run.
    tool = work / "appimagetool"
    shutil.copyfile(given(downloads, *APPIMAGETOOL), tool)
    tool.chmod(0o755)
    out.unlink(missing_ok=True)
    subprocess.run(["desktop-file-validate", str(folder / f"{DESKTOP_FILE}.desktop")], check=True)
    subprocess.run(
        [str(tool), "--appimage-extract-and-run", "--runtime-file", str(given(downloads, *RUNTIME)),
         "--comp", "zstd", "--mksquashfs-opt", "-Xcompression-level", "--mksquashfs-opt", "19",
         str(folder), str(out)],
        check=True, cwd=work, env={**os.environ, "ARCH": "x86_64", "VERSION": VERSION, "SOURCE_DATE_EPOCH": str(when)},
    )
    out.chmod(0o755)
    return out


# -- the source --------------------------------------------------------------------

SOURCE_README = f"""The source that belongs to {linux_parts.APPIMAGE}
{'=' * (len(linux_parts.APPIMAGE) + 27)}

Goldwing itself is at https://github.com/playtabegg/goldwing-media-player, under
the tag v{VERSION}. This archive holds the source of what others wrote and we hand
out with it, where the licence asks for that.

  engine/    the video engine, libVLC with its libraries, which we built and
             changed. The archive in it has a README.txt of its own.
  ubuntu/    the source packages of the libraries that are packed from Ubuntu
             22.04, as Ubuntu hands them out: {', '.join(sorted({package for package, _part in linux_parts.FROM_UBUNTU.values()}))}
  runtime/   the small program at the front of the AppImage, and the libraries
             in it. ADDRESSES.txt says where each file came from. libfuse is under
             the LGPL. The scripts that build the runtime are in type2-runtime.

SHA256SUMS has the hash of every file.

The rest is where its makers keep it. LICENSE-NOTICE.txt, in the program under
Help, Open the licences, has the addresses for Qt, PyQt6 and Python.

To build the program again: tools/linux/README.md in Goldwing's source.
"""


def runtime_sources(recipe: Path = RECIPE / "app" / "runtime-sources.sha256") -> list[tuple[str, str, str]]:
    """Hash, name and address of each file."""
    lines = (line.split("#")[0].split() for line in recipe.read_text(encoding="utf-8").splitlines())
    return [(line[0], line[1], line[2]) for line in lines if line]


def fetch(address: str, path: Path, sha256: str, downloads: Path) -> None:
    """From ``downloads`` if somebody has put the file there, or from its address."""
    if (downloads / path.name).is_file():
        shutil.copyfile(downloads / path.name, path)
    else:
        for left in reversed(range(3)):
            try:
                with urllib.request.urlopen(address, timeout=120) as response, path.open("wb") as handle:
                    shutil.copyfileobj(response, handle)
                break
            except OSError as error:
                print(f"{address}: {error}")
                if not left:
                    raise SystemExit(f"{path.name} did not come. Fetch it by hand into the downloads and start again.") from error
                time.sleep(10)
    if build_exe.sha256(path) != sha256:
        raise SystemExit(f"{address} is not the file it was. Look at it before its hash goes into the recipe.")


def ubuntu_sources() -> list[str]:
    """The source package and its version of everything that is packed from Ubuntu, as ``name=version``."""
    packages = sorted({package for package, _part in linux_parts.FROM_UBUNTU.values()})
    told = subprocess.run(
        ["dpkg-query", "-W", "-f", "${source:Package}=${source:Version}\\n", *packages],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    if len(told) != len(packages):
        raise SystemExit("Not every library from Ubuntu has a source package here.")
    return sorted(set(told))


def make_source(out: Path, downloads: Path, work: Path, when: int) -> Path:
    """Everything beside the AppImage that a licence asks for, as one archive."""
    folder = work / out.stem
    if folder.exists():
        shutil.rmtree(folder)
    for name in ("engine", "ubuntu", "runtime"):
        (folder / name).mkdir(parents=True)
    engine = f"{fetch_vlc.LINUX_NAME}-source.tar"
    shutil.copyfile(downloads / engine, folder / "engine" / engine)
    # apt checks what it fetches against the lists Ubuntu signs.
    subprocess.run(
        ["apt-get", "-qq", "source", "--download-only", *ubuntu_sources()], check=True, cwd=folder / "ubuntu",
    )
    for sha256, name, address in runtime_sources():
        fetch(address, folder / "runtime" / name, sha256, downloads)
    (folder / "runtime" / "ADDRESSES.txt").write_text(
        "".join(f"{name}  {address}\n" for _hash, name, address in runtime_sources()), encoding="utf-8")
    (folder / "README.txt").write_text(SOURCE_README, encoding="utf-8")
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    (folder / "SHA256SUMS").write_text(
        "".join(f"{build_exe.sha256(path)}  {path.relative_to(folder)}\n" for path in files), encoding="utf-8")
    subprocess.run(
        ["tar", "--sort=name", "--numeric-owner", "--owner=0", "--group=0", "--mode=u=rwX,go=rX", f"--mtime=@{when}",
         "-cf", str(out), "-C", str(folder.parent), folder.name],
        check=True,
    )
    shutil.rmtree(folder)
    return out


def engine_source_fits(downloads: Path) -> None:
    """The engine's archive and its source come out of one build, which writes the hash of both."""
    told = downloads / f"{fetch_vlc.LINUX_NAME}.sha256"
    lines = (line.split() for line in told.read_text(encoding="utf-8").splitlines() if line.strip())
    hashes = {name: sha256 for sha256, name in lines}
    for name in (fetch_vlc.LINUX_ARCHIVE, f"{fetch_vlc.LINUX_NAME}-source.tar"):
        if hashes.get(name) != build_exe.sha256(downloads / name):
            raise SystemExit(f"{name} is not the one that {told.name} was written for.")
    if hashes[fetch_vlc.LINUX_ARCHIVE] != fetch_vlc.LINUX_SHA256:
        raise SystemExit("The engine in the program is not the one whose source lies here.")


# -- all of it ---------------------------------------------------------------------


def git(*asked: str) -> str:
    return subprocess.run(["git", *asked], check=True, capture_output=True, text=True, cwd=REPO).stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--downloads", type=Path, required=True, help="where appimagetool and the runtime are")
    parser.add_argument("--out", type=Path, default=REPO / "dist" / "linux", help="where the AppImage goes")
    parser.add_argument("--source", action="store_true", help="make the archive with the source too")
    args = parser.parse_args(argv)
    refuse_another_builder()
    downloads, out = args.downloads.resolve(), args.out.resolve()
    if args.source:
        engine_source_fits(downloads)

    build = REPO / "build" / "linux"
    out.mkdir(parents=True, exist_ok=True)
    image, source = out / linux_parts.APPIMAGE, out / linux_parts.SOURCE
    # What lies in the folder passed. The last ones go before anything else, so
    # a build that stops leaves nothing there to hand out by mistake.
    for old in (image, image.with_name(image.name + ".sha256"), source):
        old.unlink(missing_ok=True)
    shutil.rmtree(build / "made", ignore_errors=True)
    started = time.monotonic()

    when, day = git("show", "-s", "--format=%ct %cs", "HEAD").split()
    # The day of the commit and not today, or no two builds would be the same.
    built_from = f"{build_mac.stamp().partition(' ')[0]} {day}"
    build_exe.write_build_stamp(built_from)
    print(f"build stamp {built_from}")
    spec = write_spec(build / "goldwing.spec", licences=gather_licences(build / "licences"))
    result = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
         "--distpath", str(build / "made"), "--workpath", str(build / "work"), str(spec)],
        cwd=str(REPO), check=False, env={**os.environ, "SOURCE_DATE_EPOCH": when, "PYTHONHASHSEED": "0"},
    )
    if result.returncode != 0:
        return result.returncode
    program = build / "made" / SHORT_NAME
    put_the_engine_in(program, fetch_vlc.linux_target())
    account_for(program, python_modules(program))
    print("every file in the program is in the licence notice")

    folder = make_appdir(program, build / "AppDir", day)
    settle(folder, int(when))
    make_appimage(folder, image, downloads, build, int(when))
    _sidecar, digest = publish.write_sha256(image)
    print(f"{image}\n  {image.stat().st_size / 1_048_576:.1f} MB, in {time.monotonic() - started:.0f}s\n  sha256 {digest}")
    if args.source:
        make_source(source, downloads, build, int(when))
        print(f"{source}\n  {source.stat().st_size / 1_048_576:.1f} MB\n  sha256 {build_exe.sha256(source)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
