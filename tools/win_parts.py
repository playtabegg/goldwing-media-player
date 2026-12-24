"""Everything somebody else wrote that is inside the Windows program.

The Windows notice is written from this list, and ``build_exe.py`` holds the
list against the program it has just made. A file nobody listed stops the
build. So does a library found inside a file that is not listed as having it,
a listed library that is not in its file, and another Qt than the one named
here. So the notice names what is there, and nothing that is not.

Much of it is on the Mac too. Those parts, their texts and most of the bytes
they are known by come from ``mac_parts.py``.

How the list was made: VLC's files by VideoLAN's own build recipes for this
version (``contrib/src`` and ``modules/*/Makefile.am``), by the licence at the
head of each source file, and by the words each library leaves in the file; Qt
by the ``qt_attribution.json`` files beside its source; Python by the licence
file and the documentation that come with it, and by the versions its own
Windows build fetches (``PCbuild/get_externals.bat``). Do the same for a new
version of any of them, then change the list.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import fetch_vlc
import mac_parts
from mac_parts import _LGPL_TEXT, BSD2, BSD3, FREE, LGPL, MIT, Part, _text

HERE = "tools/win_parts.py"

#: The versions this list was read for. Another one stops the build.
QT = "6.11.2"
PYQT = "6.11.0"

#: Python's own licence file for Windows holds the terms of what its installer
#: brings along. The build puts it beside the notice.
_WITH_PYTHON = ("Python-LICENSE.txt",)
_IN_PYTHON = _text("Python-3.14-libraries")

#: Parts the Mac has too, known by other bytes in a Windows file.
_MARKS = {
    "zlib": b"incorrect header check",
    "openjpeg": b"set in openjpeg.h",
    "gsm": b"libgsm GSM",
    "dvbpsi": b"libdvbpsi debug",
    "cddb": b"libcddb: ",
    "md4c": b"Aborted from leave_span() callback.",
    "libtiff": b"TIFFReadDirectory",
    "libwebp": b"NULL VP8Io parameter in VP8Decode",
    # In the version block of both its files. A copy inside another file has the other words, below.
    "openssl": "The OpenSSL Authors".encode("utf-16-le"),
}
#: Never in this program: the Mac's own, and what only the two Mac Qts hold.
_ONLY_ON_A_MAC = {
    "forkfd", "apple", "mime", "dbus", "python-hashes", "openssl-old", "pyobjc",
}

PARTS: dict[str, Part] = {
    **{
        key: replace(part, mark=_MARKS.get(key, part.mark), sometimes=False, instead="")
        for key, part in mac_parts.PARTS.items() if key not in _ONLY_ON_A_MAC
    },
    # The same parts, with the words of the newer Python.
    "python-inside": replace(mac_parts.PARTS["python-inside"], texts=_IN_PYTHON),
    "expat": replace(mac_parts.PARTS["expat"], texts=_IN_PYTHON),
    "mpdecimal": replace(mac_parts.PARTS["mpdecimal"], texts=_IN_PYTHON),
    # -- only in VLC's Windows files
    "postproc": Part(
        "libpostproc", "Michael Niedermayer and the FFmpeg developers", "GPL version 2 or later", ("GPL-2.0.txt",),
        b"ffmpeg deinterlacer",
    ),
    "hqdn3d": Part(
        "hqdn3d, VLC's noise filter", "Daniel Moreno and the MPlayer project", "GPL version 2 or later", ("GPL-2.0.txt",),
    ),
    "rgb-mmx": Part("VLC's colour conversion for MMX", "the VideoLAN team", "GPL version 2 or later", ("GPL-2.0.txt",)),
    "gcrypt": Part(
        "libgcrypt", "the Free Software Foundation, g10 Code GmbH and others", LGPL,
        (*_LGPL_TEXT, *_text("libgcrypt")), b"This is Libgcrypt",
    ),
    "gpg-error": Part("libgpg-error", "g10 Code GmbH", LGPL, _LGPL_TEXT, b"This is Libgpg-error"),
    "iconv": Part("GNU libiconv", "the Free Software Foundation", LGPL, _LGPL_TEXT, b"GEORGIAN-ACADEMY"),
    "cddb": Part("libcddb", "Kris Verbeeck", "LGPL version 2 or later", _LGPL_TEXT, _MARKS["cddb"]),
    "regex": Part("GNU regex", "the Free Software Foundation", LGPL, _LGPL_TEXT, b"Invalid preceding regular expression"),
    "crystalhd": Part("The CrystalHD headers, in VLC", "Broadcom Corporation", "LGPL version 2.1", _LGPL_TEXT),
    "fontconfig": Part(
        "Fontconfig", "Keith Packard, Red Hat and others", "the Fontconfig Licence", _text("Fontconfig"), b"FONTCONFIG_FILE",
    ),
    "json-parser": Part("json-parser, in VLC", "James McLaughlin and others", BSD2, _text("json-parser"), b"Unexpected EOF in string"),
    "vpl": Part("The dispatcher of Intel VPL, in VLC", "Intel Corporation", MIT, _text("libvpl"), b"MFXInit"),
    "amf": Part("The AMF headers, in VLC", "Advanced Micro Devices, Inc.", MIT, _text("AMF"), b"amfrt64"),
    "speech": Part("VLC's speech output", "Moti Zilberman", MIT, _text("VLC-speech")),
    "freeverb": Part("Freeverb, in VLC's spatializer", "Jezar at Dreampoint", FREE),
    "mingw": Part(
        "The MinGW-w64 runtime, in VLC's files", "the mingw-w64 project and the people the file names",
        "the terms in the file", _text("MinGW-w64-runtime"), b"Mingw-w64 runtime failure:",
    ),
    "winpthreads": Part(
        "winpthreads, in VLC's files", "the mingw-w64 project and Lockless Inc.",
        f"{MIT} and {BSD3}", _text("winpthreads"), b"Error cleaning up spin_keys",
    ),
    "gcc": Part(
        "The runtime libraries of GCC, in VLC's files", "the Free Software Foundation",
        "the GPL version 3 or later, with an exception for the programs GCC makes",
        ("GPL-3.0.txt", *_text("GCC-exception")), b"libgcj",
    ),
    # -- only in the Windows Qt, or only in one this new
    "expected": Part("tl::expected, in Qt", "Sy Brand", "CC0 1.0"),
    "winrt": Part("C++/WinRT, in Qt", "Microsoft Corporation", MIT, _text("CppWinRT"), b"C++/WinRT version:"),
    "d3d12ma": Part(
        "D3D12 Memory Allocator, in Qt", "Advanced Micro Devices, Inc.", MIT, _text("D3D12MemoryAllocator"),
        b"D3D12 Memory Allocator",
    ),
    "vma": Part("Vulkan Memory Allocator, in Qt", "Advanced Micro Devices, Inc.", MIT, _text("VulkanMemoryAllocator")),
    "miniengine": Part("The picture scaler from MiniEngine, in Qt", "Microsoft Corporation", MIT, _text("MiniEngine")),
    "khronos": Part("The OpenGL headers, in Qt", "the Khronos Group", MIT, _text("Khronos")),
    "vulkan": Part("The Vulkan registry, in Qt", "the Khronos Group", "the Apache License 2.0", ("Apache-2.0.txt",)),
    "wintab": Part("The Wintab headers, in Qt", "LCS/Telegraphics", "the terms in the file", _text("Wintab"), b"WTInfo"),
    # -- only in the Windows Python, or only in one this new
    "zlib-ng": Part(
        "zlib-ng, in Python", "Jean-loup Gailly, Mark Adler and the zlib-ng team", "the zlib Licence", _text("zlib-ng"),
        _MARKS["zlib"],
    ),
    "bzip2": Part("bzip2, in Python", "Julian Seward", "the bzip2 Licence", _WITH_PYTHON, b"bzip2/libbzip2"),
    "zstd": Part("Zstandard, in Python", "Meta Platforms, Inc.", BSD3, _WITH_PYTHON, b"Frame requires too much memory for decoding"),
    "ffi": Part("libffi, in Python", "Anthony Green, Red Hat and others", MIT, _WITH_PYTHON),
    "msvc": Part(
        "The Microsoft Visual C++ runtime, unchanged", "Microsoft Corporation",
        "Microsoft's terms for its Distributable Code", _WITH_PYTHON,
    ),
}

#: In every file VideoLAN builds for Windows.
VLC = ("vlc", "mingw", "gcc")

#: What the Mac app has and this program does not.
_MAC_PLUGINS = frozenset("auhal caopengllayer cvpx decomp glconv_cvpx telx videotoolbox vout_macosx".split())

#: What each plugin holds beside VideoLAN's own code and the two runtimes. One
#: that is not here holds nothing else, and must be in ``VLC_ALONE``.
PLUGINS: dict[str, tuple[str, ...]] = {
    **{name: parts for name, parts in mac_parts.PLUGINS.items() if name not in _MAC_PLUGINS},
    "avcodec": (*mac_parts.PLUGINS["avcodec"], "winpthreads"),
    "cdda": ("cddb", "regex", "json-parser", "gcrypt", "gpg-error"),
    "crystalhd": ("crystalhd",),
    "direct3d11": ("amf",),
    "gl": ("placebo", "mpv-ta"),
    "glwin32": ("placebo", "mpv-ta"),
    "hqdn3d": ("hqdn3d",),
    "i420_rgb_mmx": ("rgb-mmx",),
    "libass": (*mac_parts.PLUGINS["libass"], "fontconfig", "iconv"),
    "postproc": ("ffmpeg", "postproc", "winpthreads"),
    "qsv": ("vpl",),
    "sapi": ("speech",),
    "spatializer": ("freeverb",),
    "swscale": (*mac_parts.PLUGINS["swscale"], "winpthreads"),
    "wgl": ("placebo", "mpv-ta"),
}

VLC_ALONE = (mac_parts.VLC_ALONE - _MAC_PLUGINS) | frozenset(
    """
    access_imem access_wasapi idummy imem timecode
    audiobargraph_a chorus_flanger compressor karaoke param_eq remap scaletempo_pitch stereo_widen
    adummy afile amem directsound mmdevice wasapi waveout
    d3d11va ddummy dmo dxva2 edummy mft rtpvideo
    dmxmus noseek smf
    audiobargraph_v logo marq mosaic rss subsdelay
    adf
    i420_rgb_sse2 i420_yuy2_mmx i420_yuy2_sse2 i422_yuy2_mmx i422_yuy2_sse2
    adjust alphamask anaglyph antiflicker ball blendbench bluescreen canvas colorthres croppadd
    edgedetection erase extract fps freeze gaussianblur gradfun gradient grain invert magnify mirror
    motionblur motiondetect oldmovie posterize psychedelic puzzle ripple scene sepia sharpen vhs wave
    direct3d9 directdraw drawable glinterop_dxva2 wingdi winhibit yuv
    """.split()
)

#: Every other program file, by its name.
FILES: dict[str, tuple[str, ...]] = {
    "Player.exe": ("pyinstaller", "zlib"),
    "libvlc.dll": VLC,
    "libvlccore.dll": (*VLC, "intl", "iconv", "gcrypt", "gpg-error", "memrchr"),
    "Qt6Core.dll": (
        "qt", "qt-small", "expected", "double-conversion", "easing", "pcre2", "sljit", "rfc6234", "brg-endian",
        "tinycbor", "tika", "unicode", "zlib", "winrt",
    ),
    "Qt6Gui.dll": (
        "qt", "freetype", "harfbuzz", "libpng", "emoji", "md4c", "srgb", "imlib2", "x11", "aglfn", "webgradients",
        "d3d12ma", "vma", "miniengine", "khronos", "vulkan",
    ),
    "Qt6Widgets.dll": ("qt",),
    "qwindows.dll": ("qt", "winrt", "wintab"),
    "qjpeg.dll": ("qt", "jpeg-turbo", "libjpeg"),
    "qtiff.dll": ("qt", "libtiff"),
    "qwebp.dll": ("qt", "libwebp"),
    **dict.fromkeys(
        """qgif.dll qicns.dll qico.dll qtga.dll qwbmp.dll qminimal.dll qoffscreen.dll qmodernwindowsstyle.dll
        qtuiotouchplugin.dll""".split(),
        ("qt",),
    ),
    **dict.fromkeys("QtCore.pyd QtGui.pyd QtWidgets.pyd".split(), ("pyqt",)),
    "sip.pyd": ("sip",),
    "python3.dll": ("python",),
    "python314.dll": ("python", "python-inside", "hacl", "zlib-ng"),
    **dict.fromkeys(
        "_ctypes.pyd _hashlib.pyd _socket.pyd _ssl.pyd _uuid.pyd _wmi.pyd select.pyd".split(),
        ("python", "python-inside"),
    ),
    "_bz2.pyd": ("python", "bzip2"),
    "_decimal.pyd": ("python", "mpdecimal"),
    "_lzma.pyd": ("python", "xz"),
    "_zstd.pyd": ("python", "python-inside", "zstd"),
    "pyexpat.pyd": ("python", "expat"),
    "unicodedata.pyd": ("python", "unicode"),
    "libcrypto-3.dll": ("openssl",),
    "libssl-3.dll": ("openssl",),
    "libffi-8.dll": ("ffi",),
    **dict.fromkeys(
        "MSVCP140.dll MSVCP140_1.dll MSVCP140_2.dll VCRUNTIME140.dll VCRUNTIME140_1.dll".split(), ("msvc",),
    ),
}

#: The one that is packed. A Python package has no program file to read it from.
PYTHON_VLC = "3.0.21203"

#: Bytes that show the version of a file the notice gives the number of.
VERSIONS = {
    "Qt6Core.dll": f"Qt {QT} (".encode(),
    "QtCore.pyd": PYQT.encode(),
    "libvlccore.dll": f"(LibVLC {fetch_vlc.VLC_VERSION})".encode(),
}

#: The Python packages in the program that are neither Python's own nor Goldwing's.
PACKAGES = {"PyQt6": "pyqt", "vlc": "python-vlc", "_pyi_rth_utils": "pyinstaller"}

#: In the program, and in no program file of their own.
ALWAYS = ("python-vlc", "fonts")

#: As on the Mac, less the four that Windows does carry.
NOT_CARRIED = {
    **{name: mark for name, mark in mac_parts.NOT_CARRIED.items()
       if name not in ("bzip2", "Zstandard", "libgcrypt", "Fontconfig")},
    "a second OpenSSL": b"crypto/evp/digest.c",
    "zvbi": b"libzvbi",
    "aribb25": b"WinSCard",
    "Mesa": b"llvmpipe",
    # The words of the lock-breaker itself, which carries its name nowhere.
    "a breaker of DVD locks": b"disc key",
}

_PROGRAMS = (".dll", ".pyd", ".exe")
_PLUGIN = re.compile(r"lib(.+)_plugin\.dll")


def programs(root: Path) -> Iterator[tuple[Path, bytes]]:
    """Every program file under ``root`` with its contents, whatever its name ends in."""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        with path.open("rb") as handle:
            if path.suffix.lower() in _PROGRAMS or handle.read(2) == b"MZ":
                handle.seek(0)
                yield path, handle.read()


def listed(name: str) -> tuple[str, ...] | None:
    """What the file called ``name`` is listed as holding, or None if nobody listed it."""
    plugin = _PLUGIN.fullmatch(name)
    if plugin:
        if plugin[1] in VLC_ALONE:
            return VLC
        inside = PLUGINS.get(plugin[1])
        return None if inside is None else (*VLC, *inside)
    return FILES.get(re.sub(r"\.cp\d+-win_amd64(?=\.pyd$)", "", name))


def everything() -> set[str]:
    """Every part the list puts in the program, which is what the notice names."""
    return {*VLC, *ALWAYS, *(key for parts in (*PLUGINS.values(), *FILES.values()) for key in parts)}


def look_through(root: Path) -> tuple[set[str], list[str]]:
    """The parts in the program files under ``root``, and what is wrong with the list."""
    gone: list[str] = []

    def files() -> Iterator[tuple[Path, bytes]]:
        for path, inside in programs(root):
            yield path, inside
            for key in listed(path.name) or ():
                if PARTS[key].mark not in inside:
                    gone.append(f"{path.name} does not have {PARTS[key].name} inside, and {HERE} says it does")
            version = VERSIONS.get(path.name, b"")
            if version not in inside:
                gone.append(f"{path.name} is not the version that {HERE} was read for")

    carried, wrong = mac_parts.hold(files(), listed, PARTS, NOT_CARRIED, HERE)
    return carried, wrong + gone


def not_packed(carried: set[str]) -> list[str]:
    """Parts the notice names that no file in the finished program holds."""
    return [f"{PARTS[key].name} is in {HERE}, and no file in the program holds it"
            for key in sorted(everything() - carried - set(ALWAYS))]


def in_order(carried: set[str]) -> list[Part]:
    """The parts to name, in the order they are listed above."""
    return [part for key, part in PARTS.items() if key in carried]
