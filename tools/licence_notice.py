"""Write the notice that ships with the Player.

Generated rather than hand-kept, because the thing it describes changes: a
plugin gets excluded, a library gets added, and a hand-written notice quietly
stops being true. The words come from the list in ``win_parts.py``, and
``build_exe.py`` holds that list against the files it has packed. The Mac and
Linux have a notice of their own, from ``mac_parts.py`` and ``linux_parts.py``.

    python tools/licence_notice.py            # write dist/LICENSE-NOTICE.txt
    python tools/licence_notice.py --check    # fail if the shipped one is stale

What it is for: everything in the Player that somebody else wrote, what
licence it came under, and — for the copyleft ones — where to get its source.
Getting this wrong is not a style problem. Shipping a GPL library while
telling people it is LGPL is a licence breach, and it was true of this
program until it was checked.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import fetch_vlc  # noqa: E402
import linux_parts  # noqa: E402
import mac_parts  # noqa: E402
import win_parts  # noqa: E402

from wti_player.strings import SUPPORT_EMAIL  # noqa: E402
from wti_player.version import APP_NAME, COMPANY, VERSION  # noqa: E402

VENDOR = REPO / "vendor" / "vlc"
OUT = REPO / "dist" / "LICENSE-NOTICE.txt"

#: Where the Player's own source lives, for the GPL's "corresponding source"
#: requirement. The website's /player/source page (wetheindies-web, W19): it
#: is live regardless of the download curtain, names the public repository
#: and the tagged release, and the web suite pins it to this exact string.
#: ``tests/unit/test_public_readiness.py`` proves the page's repository link
#: is the one the update feed is published from.
SOURCE_URL = "https://wetheindies.com/player/source"

#: Licences that come with the copies being packed, so they are always the right
#: ones. The Mac build puts these beside the notice, or it does not build. The
#: rest of what a Mac build carries is in ``mac_parts.py``.
MAC_LICENCE_FILES = (
    "Python-LICENSE.txt", "PyObjC-LICENSE.txt", "PyQt6-sip-LICENSE.txt", "PyInstaller-COPYING.txt",
)


#: The same for Windows. ``build_exe.py`` puts them beside the texts.
WINDOWS_LICENCE_FILES = ("Python-LICENSE.txt", "PyQt6-sip-LICENSE.txt", "PyInstaller-COPYING.txt")
#: And for Linux, by ``build_linux.py``.
LINUX_LICENCE_FILES = WINDOWS_LICENCE_FILES


def _gpl_line(part: mac_parts.Part) -> str:
    return f"{part.name}, {part.licence}"


def gpl_plugins_present() -> list[str]:
    """What is under the GPL in the plugins that are both in the vendored runtime and in the program."""
    packed = [win_parts.listed(path.name) for path in (VENDOR / "plugins").rglob("*.dll")]
    keys = {key for parts in packed for key in parts or ()}
    return [_gpl_line(part) for part in win_parts.in_order(keys) if part.is_gpl]


def notice(mac_files: Path | None = None, *, linux: bool = False) -> str:
    """The whole notice. With ``mac_files``, the one for a Mac build of what is in that folder."""
    #: On these two the notice lies among the licences, and on Windows beside their folder.
    beside = bool(mac_files) or linux
    if mac_files:
        carried = mac_parts.in_order(mac_parts.look_through(mac_files)[0])
    elif linux:
        carried = linux_parts.in_order(linux_parts.everything())
    else:
        carried = win_parts.in_order(win_parts.everything())
    lines = [
        f"{APP_NAME} {VERSION}",
        COMPANY,
        "",
        "This build plays discs. It does not phone anywhere or keep an account.",
        "It checks for a new version only when you ask it to, from the Help menu,",
        "and remembers only the number of the newest version it has seen.",
        "",
        "Copy-protected commercial discs will not play: AACS Blu-rays, and DVDs",
        "with CSS. We would rather pay for the key than break the lock, and this",
        "build carries neither licence and no code that breaks either one.",
        "",
        "This program's licence",
        "----------------------",
        f"{APP_NAME} is built on libraries under the GNU General Public License,",
        "so the program as a whole is under the GNU General Public License,",
        "version 3 or later. The full text is installed beside this file as",
        "GPL-3.0.txt." if beside else "licences\\GPL-3.0.txt.",
        "",
        "That gives you the right to the complete source of this program. It is",
        f"at {SOURCE_URL}. If that address ever stops working, write to",
        f"{COMPANY}, at {SUPPORT_EMAIL}, and we will send it to you.",
        "",
        "Software under the GPL in this build",
        "------------------------------------",
        "The user interface uses Qt through PyQt6, copyright Riverbank Computing,",
        "under the GNU General Public License version 3.",
        "",
    ]

    gpl = [_gpl_line(part) for part in carried if part.is_gpl]
    if gpl:
        lines.append(f"Playback uses these {'decoders' if mac_files else 'parts'}, each under the GPL:")
        lines += [f"  - {item}" for item in gpl]
    else:
        lines.append("No GPL-licensed decoders are included in this build.")
    lines += [
        "",
        *(LINUX_SOURCES if linux else VIDEOLAN_SOURCES),
        *(MAC_SOURCES if mac_files else () if linux else WINDOWS_SOURCES),
        "",
        "Everything else",
        "---------------",
    ]
    if linux:
        lines += linux_everything_else(carried)
    else:
        lines += mac_everything_else(carried) if mac_files else windows_everything_else(carried)
    lines += [
        "",
        "The GPL version 3, GPL version 2, LGPL version 3, LGPL version 2.1 and",
        *(LINUX_LIBVLC if linux else MAC_LIBVLC if mac_files else WINDOWS_LIBVLC),
        "",
    ]
    if beside:
        also = LINUX_LICENCE_FILES if linux else MAC_LICENCE_FILES
        lines += ["Also beside this file: " + ", ".join(also) + ".", ""]
    else:
        lines += ["Also in the folder licences:", *(f"  {name}" for name in WINDOWS_LICENCE_FILES), ""]
    return "\n".join(lines)


WINDOWS_LIBVLC = (
    "Apache 2.0 texts are all installed in the folder licences. libVLC is a separate library",
    "that this program calls, and it can be replaced with another build of the same version.",
    "We changed two bytes of one of its files, liblibbluray_plugin.dll, on 23 December 2026,",
    "so that Play after a pause near the end of a Blu-ray does not end the program. VideoLAN's",
    "signature is off that file for this reason. tools/fetch_vlc.py in our source makes the",
    "change, in mend_the_blu_ray_reader. The rest of libVLC is not modified.",
)
#: A signed app loads only libraries with the same signature on them, so
#: whoever puts another one in has to sign their own copy.
MAC_LIBVLC = (
    "Apache 2.0 texts are all installed beside this file. libVLC is a separate library",
    f"that this program calls, from VLC {fetch_vlc.VLC_VERSION}. We changed one jump in one of its files,",
    "liblibbluray_plugin.dylib, on 23 December 2026, so that Play after a pause near the",
    "end of a Blu-ray does not end the program. tools/fetch_vlc.py in our source makes the",
    "change, in mac_mend_the_blu_ray_reader. The rest of the code of libVLC is not modified.",
    "Signing Goldwing changes only the signature inside each file. Another build of the",
    "same version can take its place in Contents/Resources/vlc. Afterwards, sign your copy",
    "for your own Mac:",
    "  codesign --force --deep --sign - /Applications/Goldwing.app",
)
#: An AppImage opens into a folder, and starts from there as well.
LINUX_LIBVLC = (
    "Apache 2.0 texts are all installed beside this file. libVLC is a separate library",
    f"that this program calls. We built it from VideoLAN's source of VLC {linux_parts.VLC}, and changed",
    "four things in that source on 23 December 2026. libbluray loads no other library. In",
    "libbluray, Play after a pause does not end the program. libVLC reads no plugins but its",
    "own. Two options for DVDs are out of its list. The four changes are in the source",
    "archive, in the engine's own archive, under recipe/patches.",
    "",
    "Another build of the same version can take its place, and so can another Qt. Take the",
    "program apart, change the files in squashfs-root/usr/lib/goldwing/_internal, and start it:",
    f"  ./{linux_parts.APPIMAGE} --appimage-extract",
    "  ./squashfs-root/AppRun",
)


#: Which Qt each Mac app carries: the ones pyproject.toml names. The archive
#: keeps every version. The address of current releases loses the older ones.
MAC_QT = (("Intel Macs", "6.4.3"), ("Apple silicon", "6.9.2"))
#: And which PyQt6.
MAC_PYQT = (("Intel Macs", "6.4.2"), ("Apple silicon", "6.9.1"))


def qt_source(number: str) -> str:
    return f"https://download.qt.io/archive/qt/{number.rpartition('.')[0]}/{number}/"


#: Where the source of the parts under the GPL is.
VIDEOLAN_SOURCES = (
    "Their source is available from VideoLAN at",
    "https://www.videolan.org/vlc/download-sources.html, and from us on the",
    "same terms as above.",
)
#: On Linux the engine is built by us, so its source is handed out by us.
LINUX_SOURCES = (
    f"Their source is in {linux_parts.SOURCE}. That archive lies beside",
    f"this program, at {linux_parts.RELEASE}.",
    "It holds the source of the whole engine as it was fetched, what we changed, and the",
    "scripts that build it.",
    f"The source of PyQt6 {linux_parts.PYQT} is at https://pypi.org/project/PyQt6/{linux_parts.PYQT}/#files.",
)
#: VideoLAN's own build of VLC, on Windows and on a Mac.
VLC_SOURCES = (
    f"https://download.videolan.org/pub/videolan/vlc/{fetch_vlc.VLC_VERSION}/. The recipes in its folder",
    "contrib/src name each library VLC is built with, with the version and the address",
    "of the source. VideoLAN keeps copies of most at https://download.videolan.org/pub/contrib/.",
)
MAC_SOURCES = (
    f"The source of VLC {fetch_vlc.VLC_VERSION}, with its Mac parts, is at",
    *VLC_SOURCES,
    *(f"The source of PyQt6 {number}, in the app for {macs}, is at\n"
      f"https://pypi.org/project/PyQt6/{number}/#files." for macs, number in MAC_PYQT),
)
WINDOWS_SOURCES = (
    f"The source of VLC {fetch_vlc.VLC_VERSION}, with its Windows parts, is at",
    *VLC_SOURCES,
    f"The source of PyQt6 {win_parts.PYQT} is at https://pypi.org/project/PyQt6/{win_parts.PYQT}/#files.",
)


def _named(carried: list[mac_parts.Part]) -> list[str]:
    """Each part, whose it is, which file has its words, and the sentences that were asked for."""
    lines = ["Each name is followed by the files that hold its licence and copyright lines.", ""]
    for part in carried:
        lines.append(f"  {part.name}")
        lines.append(f"    by {part.holder}")
        lines.append(f"    {part.licence}")
        if part.texts:
            lines.append(f"    {', '.join(part.texts)}")
    said = [part.said for part in carried if part.said]
    if said:
        lines += ["", "Some of those licences ask for these words:", *(f"  {words}" for words in said)]
    return lines


def mac_everything_else(carried: list[mac_parts.Part]) -> list[str]:
    """Each part of a Mac build, whose it is, and which file has its words."""
    return [
        *_named(carried),
        "",
        "The source of the parts under the LGPL is at the addresses above, except these.",
        *(f"The source of Qt {number}, in the app for {macs}, is at\n  {qt_source(number)}" for macs, number in MAC_QT),
        f"The source of python-vlc is at\n  https://pypi.org/project/python-vlc/{mac_parts.PYTHON_VLC}/#files",
        "In the app for Intel Macs we changed one function of QtCore on 23 December 2026,",
        "so that Qt draws without helper threads. tools/build_mac.py in our source makes",
        "that change, in draw_on_one_thread.",
    ]


def windows_everything_else(carried: list[mac_parts.Part]) -> list[str]:
    """Each part of the Windows program, whose it is, and which file has its words."""
    return [
        "The files are in the folder licences.",
        *_named(carried),
        "",
        "The source of the parts under the LGPL is at the addresses above, except these two.",
        f"The source of Qt {win_parts.QT} is at\n  {qt_source(win_parts.QT)}",
        f"The source of python-vlc is at\n  https://pypi.org/project/python-vlc/{win_parts.PYTHON_VLC}/#files",
    ]


def linux_everything_else(carried: list[mac_parts.Part]) -> list[str]:
    """Each part of the Linux program, whose it is, and which file has its words."""
    return [
        *_named(carried),
        "",
        f"The archive {linux_parts.SOURCE} also holds the source of what comes from",
        "Ubuntu, as Ubuntu hands it out, and of the AppImage runtime with its libfuse.",
        f"The source of Qt {linux_parts.QT} is at\n  {qt_source(linux_parts.QT)}",
        f"The source of PyQt6-sip and python-vlc is at\n  https://pypi.org/project/PyQt6-sip/{linux_parts.SIP}/#files\n"
        f"  https://pypi.org/project/python-vlc/{linux_parts.PYTHON_VLC}/#files",
        f"The source of Python {linux_parts.PYTHON} is at\n  https://www.python.org/ftp/python/{linux_parts.PYTHON}/\n"
        f"and how it was built, with the libraries in it, at\n  {linux_parts.PYTHON_BUILD}",
        f"The source of PyInstaller is at\n  https://pypi.org/project/pyinstaller/{linux_parts.PYINSTALLER}/#files",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the shipped file is stale")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    text = notice()
    if args.check:
        try:
            current = args.out.read_text(encoding="utf-8")
        except OSError:
            print(f"{args.out} is not there. Run this without --check.")
            return 1
        if current != text:
            print(f"{args.out} does not match what the build would write.")
            return 1
        print(f"{args.out} is current.")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out} ({len(text)} bytes)")
    print(f"  {len(win_parts.everything())} parts named")
    return 0


if __name__ == "__main__":
    sys.exit(main())
