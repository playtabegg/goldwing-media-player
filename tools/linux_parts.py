"""Everything somebody else wrote that is inside the AppImage for Linux.

The Linux notice is written from this list, and ``build_linux.py`` holds the
list against the program it has just made. A file nobody listed stops the
build. So does a library found inside a file that is not listed as having it, a
listed library that is not in its file, another version of Qt or of the engine,
a library that is neither packed nor on every desktop, and anything that has to
do with opening a locked disc. So the notice names what is there, and nothing
that is not.

Much of it is on Windows and the Mac too. Those parts and their texts come from
``mac_parts.py`` and ``win_parts.py``.

How the list was made: the engine by ``tools/linux/engine/PARTS.md``; Qt by the
``qt_attribution.json`` files beside the source of qtbase and qtwayland 6.9.2;
Python by its own documentation and by the licences that come with the build of
it we use; what comes from Ubuntu by the file ``copyright`` in each package; the
start of the AppImage by its own licence and build scripts. Do the same for a
new version of any of them, then change the list.
"""

from __future__ import annotations

import re
import struct
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import mac_parts  # noqa: E402
import win_parts  # noqa: E402
from mac_parts import _LGPL_TEXT, BSD2, BSD3, LGPL, MIT, Part, _text  # noqa: E402

from wti_player.version import APP_NAME, VERSION  # noqa: E402

HERE = "tools/linux_parts.py"

#: The two files that go out, and the page they lie on. Named after the others.
APPIMAGE = f"{APP_NAME.replace(' ', '')}-{VERSION}-Linux-x86_64.AppImage"
SOURCE = f"{APP_NAME.replace(' ', '')}-{VERSION}-Linux-source.tar"
RELEASE = f"https://github.com/playtabegg/goldwing-media-player/releases/tag/v{VERSION}"

#: The versions this list was read for. Another one stops the build.
QT = "6.9.2"
PYQT = "6.9.1"
SIP = "13.10.2"
PYTHON = "3.12.16"
PYTHON_VLC = "3.0.21203"
PYINSTALLER = "6.22.0"
#: The Python is this project's, which builds one that runs from any folder.
PYTHON_BUILD = "https://github.com/astral-sh/python-build-standalone/releases/tag/20261215"
VLC = "3.0.24"

PARTS: dict[str, Part] = {
    # -- the engine
    **{
        key: replace(mac_parts.PARTS[key], sometimes=False, instead="")
        for key in """vlc ffmpeg yadif mad faad gsm bluray udfread dvbpsi aribb24 matroska utfcpp mpg123 placebo mpv-ta
        fribidi libass dav1d samplerate ogg vorbis theora flac opus opus-header speex kate libxml2""".split()
    },
    "gsm": replace(mac_parts.PARTS["gsm"], mark=win_parts.PARTS["gsm"].mark),
    "dvbpsi": replace(mac_parts.PARTS["dvbpsi"], mark=win_parts.PARTS["dvbpsi"].mark),
    **{key: win_parts.PARTS[key] for key in ("hqdn3d", "rgb-mmx", "json-parser", "freeverb")},
    "gcc": replace(win_parts.PARTS["gcc"], mark=b""),
    # -- in the engine and in Qt too
    **{
        key: replace(mac_parts.PARTS[key], sometimes=False)
        for key in "libjpeg libpng harfbuzz unicode".split()
    },
    # -- Qt, and what is inside it
    **{
        key: replace(mac_parts.PARTS[key], sometimes=False, instead="")
        for key in """qt qt-small double-conversion easing forkfd pcre2 sljit rfc6234 brg-endian tinycbor tika dbus emoji
        srgb imlib2 x11 aglfn webgradients jpeg-turbo""".split()
    },
    "libtiff": win_parts.PARTS["libtiff"],
    "libwebp": win_parts.PARTS["libwebp"],
    **{key: win_parts.PARTS[key] for key in ("md4c", "vma", "khronos", "vulkan")},
    "raster": Part(
        "The rasterizer from FreeType, in Qt", "David Turner, Robert Wilhelm and Werner Lemberg", "the FreeType Licence",
        _text("FreeType"),
        said="Portions of this software are copyright (c) 2000-2016 The FreeType Project (www.freetype.org). All rights reserved.",
    ),
    "xinput": Part(
        "XCB-XInput, in Qt", "Bart Massey, Jamey Sharp, Josh Triplett, Peter Hutterer and Daniel Martin", MIT, _text("xcb-xinput"),
    ),
    "wayland": Part(
        "The descriptions of Wayland's protocols, in Qt", "the people the file names", f"{MIT} and the HPND Licence",
        _text("Wayland-protocols"),
    ),
    "wayland-menu": Part("The description of KDE's menu protocol, in Qt", "David Edmundson", LGPL, _LGPL_TEXT),
    "icu": Part(
        "ICU 73, which Qt uses", "Unicode, Inc., IBM and others", "the Unicode License, and the terms in the file", _text("ICU"),
        b"icudt73",
    ),
    # -- Python, and what is inside it
    **{
        key: mac_parts.PARTS[key]
        for key in "python python-inside expat mpdecimal hacl python-hashes xz openssl pyqt sip python-vlc pyinstaller fonts".split()
    },
    "zlib": replace(mac_parts.PARTS["zlib"], mark=win_parts.PARTS["zlib"].mark),
    "bzip2": replace(win_parts.PARTS["bzip2"], texts=_text("bzip2")),
    "ffi": replace(win_parts.PARTS["ffi"], texts=_text("libffi")),
    "uuid": Part("libuuid, in Python", "Theodore Ts'o", BSD3, _text("libuuid")),
    # -- from Ubuntu 22.04, because not every desktop has them
    "xcb": Part("libxcb-xkb", "Bart Massey, Jamey Sharp, Josh Triplett and others", MIT, _text("libxcb")),
    "xcb-util": Part(
        "The XCB helpers: libxcb-cursor, -icccm, -image, -keysyms, -render-util and -util",
        "Bart Massey, Jamey Sharp, Josh Triplett, Ian Osgood, Michael Stapelberg and others", MIT, _text("xcb-util"),
    ),
    "xkbcommon": Part(
        "libxkbcommon and libxkbcommon-x11", "Ran Benita, Daniel Stone, Red Hat and others", MIT, _text("libxkbcommon"),
    ),
    # -- the small program at the front of the AppImage
    "runtime": Part("The AppImage runtime, which opens the package", "probonopd and others", MIT, _text("AppImage-runtime")),
    "fuse": Part("libfuse, in the AppImage runtime", "Miklos Szeredi, Nikolaus Rath and others", "LGPL version 2.1", _LGPL_TEXT),
    "squashfuse": Part("squashfuse, in the AppImage runtime", "Dave Vasilevsky and others", BSD2, _text("squashfuse")),
    "zstd": Part("Zstandard, in the AppImage runtime", "Meta Platforms, Inc.", BSD3, _text("Zstandard")),
    "mimalloc": Part("mimalloc, in the AppImage runtime", "Microsoft Corporation and Daan Leijen", MIT, _text("mimalloc")),
    "musl": Part("musl, in the AppImage runtime", "Rich Felker and others", MIT, _text("musl")),
}

#: In every file of the engine.
_ENGINE = ("vlc", "gcc")

#: Of the other lists' plugins, what this engine does not have, and of what is in
#: them, what is another's here: these come from the system, or VLC was built
#: without them.
_NOT_HERE = frozenset("zlib freetype lame openjpeg winpthreads fontconfig iconv cddb regex gcrypt gpg-error postproc".split())
_NO_PLUGIN = frozenset("crystalhd direct3d11 glwin32 postproc qsv sapi wgl inflate mp4".split())

#: What each plugin holds beside VLC's own code. One that is not here holds
#: nothing else, and must be in ``VLC_ALONE``.
PLUGINS: dict[str, tuple[str, ...]] = {
    name: tuple(part for part in parts if part not in _NOT_HERE)
    for name, parts in win_parts.PLUGINS.items() if name not in _NO_PLUGIN
}

VLC_ALONE = frozenset(
    """
    access_concat access_imem attachment filesystem idummy imem timecode vcd
    audio_format audiobargraph_a chorus_flanger compressor equalizer gain karaoke normvol param_eq remap scaletempo
    scaletempo_pitch simple_channel_mixer stereo_widen tospdif trivial_channel_mixer ugly_resampler
    float_mixer integer_mixer adummy afile alsa amem pulse
    adpcm aes3 araw cc cdg cvdsub ddummy dvbsub g711 lpcm rawvideo scte18 scte27 spdif spudec stl subsdec substx3g
    subsusf svcdsub textst ttml uleaddvaudio webvtt
    aiff asf au avi caf demux_cdg demux_stl demuxdump diracsys directory_demux dmxmus es flacsys h26x image mjpeg mp4
    mpgv noseek nsc nsv nuv playlist ps pva rawaud rawdv rawvid smf subtitle tta ty vc1 vobsub voc wav xa
    packetizer_a52 packetizer_av1 packetizer_copy packetizer_dirac packetizer_dts packetizer_flac packetizer_h264
    packetizer_hevc packetizer_mlp packetizer_mpeg4audio packetizer_mpeg4video packetizer_mpegaudio
    packetizer_mpegvideo packetizer_vc1
    audiobargraph_v logo marq mosaic rss subsdelay
    adf cache_block cache_read inflate prefetch skiptags tdummy
    chain grey_yuv i420_10_p010 i420_nv12 i420_rgb i420_rgb_sse2 i420_yuy2 i420_yuy2_mmx i420_yuy2_sse2 i422_i420
    i422_yuy2 i422_yuy2_mmx i422_yuy2_sse2 rv32 yuvp yuy2_i420 yuy2_i422
    adjust alphamask anaglyph antiflicker ball blend blendbench bluescreen canvas colorthres croppadd edgedetection
    erase extract fps freeze gaussianblur gradfun gradient grain invert magnify mirror motionblur motiondetect
    oldmovie posterize psychedelic puzzle ripple scale scene sepia sharpen transform vhs wave
    egl_x11 glx vdummy vmem xcb_window xcb_x11 yuv
    """.split()
)

#: From Ubuntu, by the name of the file: a plain Ubuntu 26.04 has no package that
#: brings them, save the last two. libxcb-util is so small that nobody promises
#: it. libxkbcommon has to be of the same version as libxkbcommon-x11, which
#: reaches into it. The build stops when one of these is not in the program.
FROM_UBUNTU: dict[str, tuple[str, str]] = {
    "libxcb-cursor.so.0": ("libxcb-cursor0", "xcb-util"),
    "libxcb-icccm.so.4": ("libxcb-icccm4", "xcb-util"),
    "libxcb-image.so.0": ("libxcb-image0", "xcb-util"),
    "libxcb-keysyms.so.1": ("libxcb-keysyms1", "xcb-util"),
    "libxcb-render-util.so.0": ("libxcb-render-util0", "xcb-util"),
    "libxcb-xkb.so.1": ("libxcb-xkb1", "xcb"),
    "libxkbcommon-x11.so.0": ("libxkbcommon-x11-0", "xkbcommon"),
    "libxcb-util.so.1": ("libxcb-util1", "xcb-util"),
    "libxkbcommon.so.0": ("libxkbcommon0", "xkbcommon"),
}

#: Every other program file, by its name.
FILES: dict[str, tuple[str, ...]] = {
    "Goldwing": ("pyinstaller",),
    "libvlc.so.5": _ENGINE,
    "libvlccore.so.9": _ENGINE,
    "libvlc_pulse.so.0": _ENGINE,
    "libvlc_xcb_events.so.0": _ENGINE,
    "libQt6Core.so.6": (
        "qt", "qt-small", "double-conversion", "easing", "forkfd", "pcre2", "sljit", "rfc6234", "brg-endian", "tinycbor",
        "tika", "unicode",
    ),
    "libQt6Gui.so.6": (
        "qt", "raster", "harfbuzz", "libpng", "emoji", "md4c", "srgb", "imlib2", "x11", "aglfn", "webgradients", "vma",
        "khronos", "vulkan",
    ),
    "libQt6Widgets.so.6": ("qt",),
    "libQt6DBus.so.6": ("qt", "dbus"),
    "libQt6XcbQpa.so.6": ("qt", "xinput"),
    "libQt6WaylandClient.so.6": ("qt", "wayland", "wayland-menu"),
    "libxdg-shell.so": ("qt", "wayland"),
    "libqjpeg.so": ("qt", "jpeg-turbo", "libjpeg"),
    "libqtiff.so": ("qt", "libtiff"),
    "libqwebp.so": ("qt", "libwebp"),
    **dict.fromkeys(
        """libqxcb.so libqoffscreen.so libqminimal.so libqwayland-generic.so libbradient.so libqxdgdesktopportal.so
        libcomposeplatforminputcontextplugin.so libibusplatforminputcontextplugin.so libqgif.so libqicns.so libqico.so
        libqtga.so libqwbmp.so""".split(),
        ("qt",),
    ),
    **dict.fromkeys("libicudata.so.73 libicui18n.so.73 libicuuc.so.73".split(), ("icu",)),
    **dict.fromkeys("QtCore QtGui QtWidgets QtDBus".split(), ("pyqt",)),
    "sip": ("sip",),
    # _ssl and _hashlib are in it, and OpenSSL with them.
    f"libpython{PYTHON.rpartition('.')[0]}.so.1.0": ("python", "python-inside", "openssl"),
    **dict.fromkeys(
        """_asyncio _bisect _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp _codecs_kr _codecs_tw _contextvars _csv
        _datetime _elementtree _heapq _json _multibytecodec _multiprocessing _opcode _pickle _posixshmem
        _posixsubprocess _queue _random _socket _statistics _struct _zoneinfo array binascii fcntl grp math mmap
        resource select syslog termios _md5 _sha1 _sha3""".split(),
        ("python", "python-inside"),
    ),
    "_sha2": ("python", "hacl"),
    "_blake2": ("python", "python-hashes"),
    "_uuid": ("python", "uuid"),
    "_ctypes": ("python", "python-inside", "ffi"),
    "_bz2": ("python", "bzip2"),
    "_decimal": ("python", "mpdecimal"),
    "_lzma": ("python", "xz"),
    "pyexpat": ("python", "expat"),
    "unicodedata": ("python", "unicode"),
    "zlib": ("python", "zlib"),
    **{name: (part,) for name, (_package, part) in FROM_UBUNTU.items()},
}

#: Bytes that show the version of a file the notice gives the number of.
VERSIONS = {
    "libQt6Core.so.6": f"Qt {QT} (".encode(),
    "QtCore": PYQT.encode(),
    "libvlccore.so.9": f"(LibVLC {VLC})".encode(),
    f"libpython{PYTHON.rpartition('.')[0]}.so.1.0": PYTHON.encode(),
}

#: The Python packages in the program that are neither Python's own nor Goldwing's.
PACKAGES = win_parts.PACKAGES

#: In the AppImage, and in no program file of the folder it opens.
RUNTIME = ("runtime", "fuse", "squashfuse", "zstd", "zlib", "mimalloc", "musl")
ALWAYS = ("python-vlc", "fonts", *RUNTIME)

#: As on Windows, less what this program does carry.
NOT_CARRIED = {
    **{name: mark for name, mark in win_parts.NOT_CARRIED.items() if name not in ("a second OpenSSL", "ICU")},
    # The three have their names in a program that could use them and does not.
    "Brotli": b"BrotliDecoder",
    "Zstandard": win_parts.PARTS["zstd"].mark,
    "libgcrypt": win_parts.PARTS["gcrypt"].mark,
    "GnuTLS": b"GnuTLS",
    "PulseAudio's library": b"PULSE_SERVER",
    "Fontconfig": win_parts.PARTS["fontconfig"].mark,
    "FreeType": mac_parts.PARTS["freetype"].mark,
    "LAME": mac_parts.PARTS["lame"].mark,
    "readline": b"readline-editing-mode",
}

#: Not packed, and on every plain Ubuntu desktop from 22.04 to 26.04, by Ubuntu's
#: own lists (releases.ubuntu.com, the files that end in ``.manifest``): the name
#: a program asks for, and Ubuntu's package. A library that is neither packed nor
#: here stops the build. libOpenGL.so.0 is not here on purpose: 26.04 lacks it.
FROM_THE_SYSTEM = {
    **dict.fromkeys(
        """ld-linux-x86-64.so.2 libc.so.6 libm.so.6 libdl.so.2 libpthread.so.0 librt.so.1 libutil.so.1""".split(), "libc6",
    ),
    "libgcc_s.so.1": "libgcc-s1",
    "libstdc++.so.6": "libstdc++6",
    "libz.so.1": "zlib1g",
    "libzstd.so.1": "libzstd1",
    "libglib-2.0.so.0": "libglib2.0-0",
    "libgthread-2.0.so.0": "libglib2.0-0",
    "libdbus-1.so.3": "libdbus-1-3",
    "libfreetype.so.6": "libfreetype6",
    "libfontconfig.so.1": "libfontconfig1",
    "libasound.so.2": "libasound2",
    "libpulse.so.0": "libpulse0",
    "libEGL.so.1": "libegl1",
    "libGL.so.1": "libgl1",
    "libX11.so.6": "libx11-6",
    "libX11-xcb.so.1": "libx11-xcb1",
    "libxcb.so.1": "libxcb1",
    "libxcb-randr.so.0": "libxcb-randr0",
    "libxcb-render.so.0": "libxcb-render0",
    "libxcb-shape.so.0": "libxcb-shape0",
    "libxcb-shm.so.0": "libxcb-shm0",
    "libxcb-sync.so.1": "libxcb-sync1",
    "libxcb-xfixes.so.0": "libxcb-xfixes0",
    "libwayland-client.so.0": "libwayland-client0",
    "libwayland-cursor.so.0": "libwayland-cursor0",
}
#: The newest glibc a file in the program may ask for: Ubuntu 22.04's.
GLIBC = (2, 35)

# -- what opens locked discs -------------------------------------------------------

_LOCKS = ("dvdcss", "dvdread", "dvdnav", "aacs", "bdplus", "mmbd", "aribcam", "aribb25")
_LOCK = re.compile("|".join(_LOCKS), re.IGNORECASE)
_LOCK_INSIDE = re.compile("|".join(_LOCKS).encode(), re.IGNORECASE)
_NOT_WORDS = re.compile(rb"[^\x20-\x7e]")
#: What VLC says to a person with a locked Blu-ray. In this one file, word for word.
_BLU_RAY = "liblibbluray_plugin.so"
SENTENCES = frozenset(
    {
        "AACS Host certificate revoked.",
        "AACS MMC failed.",
        "Disc is using AACS",
        "Missing AACS configuration file!",
        "No valid host certificate found in AACS config file.",
        "No valid processing key found in AACS config file.",
        "This Blu-ray Disc needs a library for AACS decoding, and your system does not have it.",
    }
)
#: AAC with SBR is a kind of sound, and FFmpeg names its files after it.
_A_SOUND = frozenset({"src/libavcodec/aacsbr.c", "src/libavcodec/aacsbr_template.c"})
#: The reader of broadcast files asks for a part of VLC called this, which is not built.
_ASKED_FOR_IN_VAIN = ("libts_plugin.so", "aribcam")
#: VLC keeps how it was built. This is us, leaving it out.
_LEFT_OUT = ("libvlccore.so.9", b"'--disable-aribb25'")


def _words_about_locks(inside: bytes) -> set[str]:
    """Each piece of text in a file that has one of the names in it, whole."""
    words = set()
    for found in _LOCK_INSIDE.finditer(inside):
        # Far enough for any sentence. A whole file of text would be one long word.
        before, after = inside[max(0, found.start() - 200):found.start()], inside[found.end():found.end() + 200]
        end = _NOT_WORDS.search(after)
        words.add((_NOT_WORDS.split(before)[-1] + found.group() + after[:end.start() if end else None]).decode("ascii"))
    return words


def lock_openers(root: Path) -> list[str]:
    """Whatever in the program goes by the name of something that opens a locked disc, or speaks of it.

    Our own notice and the licences are not read: they say that nothing here does.
    """
    wrong = [f"{path.relative_to(root)} has the name of what opens locked discs"
             for path in sorted(root.rglob("*")) if _LOCK.search(path.name)]
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.suffix in (".txt", ".md"):
            continue
        inside = path.read_bytes()
        if path.name == _LEFT_OUT[0]:
            inside = inside.replace(_LEFT_OUT[1], b"")
        for words in sorted(_words_about_locks(inside)):
            if (path.name, words) == _ASKED_FOR_IN_VAIN:
                continue
            if words in _A_SOUND and path.name == "libavcodec_plugin.so":
                continue
            if words in SENTENCES and path.name == _BLU_RAY:
                continue
            wrong.append(f'{path.relative_to(root)} speaks of what opens locked discs: "{words[:120]}"')
    return wrong


# -- program files -----------------------------------------------------------------


@dataclass(frozen=True)
class Asks:
    """What a program file asks the system for."""

    needed: tuple[str, ...] = ()
    #: The newest version of glibc it names.
    glibc: tuple[int, ...] = ()


def asks(inside: bytes) -> Asks:
    """Read out of the file itself, so that it can be asked on any system. For 64-bit files of Linux."""
    table, size, count = struct.unpack_from("<Q", inside, 32)[0], *struct.unpack_from("<HH", inside, 54)
    loads, dynamic = [], (0, 0)
    for at in range(table, table + size * count, size):
        kind, _flags, offset, address, _physical, length = struct.unpack_from("<IIQQQQ", inside, at)
        if kind == 1:
            loads.append((address, offset, length))
        elif kind == 2:
            dynamic = (offset, length)
    entries = [struct.unpack_from("<QQ", inside, at) for at in range(dynamic[0], sum(dynamic), 16)]
    strings = next((value for tag, value in entries if tag == 5), None)
    if strings is None:
        return Asks()
    strings = next(strings - address + offset for address, offset, length in loads if address <= strings < address + length)

    def name(at: int) -> str:
        return inside[strings + at:inside.index(b"\0", strings + at)].decode("utf-8")

    versions = {tuple(map(int, found.split(b"."))) for found in re.findall(rb"\0GLIBC_(\d+(?:\.\d+)+)(?=\0)", inside)}
    return Asks(tuple(name(value) for tag, value in entries if tag == 1), max(versions, default=()))


def programs(root: Path) -> Iterator[tuple[Path, bytes]]:
    """Every program file under ``root`` with its contents, each file once, whatever its name ends in."""
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as handle:
            if re.search(r"\.so(\.\d+)*$", path.name) or handle.read(4) == b"\x7fELF":
                handle.seek(0)
                yield path, handle.read()


_PLUGIN = re.compile(r"lib(.+)_plugin\.so")


def _short(name: str) -> str:
    return re.sub(r"\.(cpython-\d+-x86_64-linux-gnu|abi3)\.so$", "", name)


def listed(name: str) -> tuple[str, ...] | None:
    """What the file called ``name`` is listed as holding, or None if nobody listed it."""
    plugin = _PLUGIN.fullmatch(name)
    if plugin:
        if plugin[1] in VLC_ALONE:
            return _ENGINE
        inside = PLUGINS.get(plugin[1])
        return None if inside is None else (*_ENGINE, *inside)
    return FILES.get(_short(name))


def everything() -> set[str]:
    """Every part the list puts in the AppImage, which is what the notice names."""
    return {*ALWAYS, *_ENGINE, *(key for parts in (*PLUGINS.values(), *FILES.values()) for key in parts)}


def look_through(root: Path) -> tuple[set[str], list[str]]:
    """The parts in the program files under ``root``, and what is wrong with the list."""
    gone: list[str] = []

    def files() -> Iterator[tuple[Path, bytes]]:
        for path, inside in programs(root):
            yield path, inside
            for key in listed(path.name) or ():
                if PARTS[key].mark not in inside:
                    gone.append(f"{path.name} does not have {PARTS[key].name} inside, and {HERE} says it does")
            if VERSIONS.get(_short(path.name), b"") not in inside:
                gone.append(f"{path.name} is not the version that {HERE} was read for")

    carried, wrong = mac_parts.hold(files(), listed, PARTS, NOT_CARRIED, HERE)
    return carried, wrong + gone


def not_packed(carried: set[str]) -> list[str]:
    """Parts the notice names that no file in the finished program holds."""
    return [f"{PARTS[key].name} is in {HERE}, and no file in the program holds it"
            for key in sorted(everything() - carried - set(ALWAYS))]


def not_found(root: Path) -> list[str]:
    """Libraries that somebody's desktop would not have, and that the program lacks."""
    packed = {path.name for path in root.rglob("*") if path.is_symlink() or path.is_file()}
    wrong = [f"{name} is not in the program. Ubuntu's package {package} has it, and a plain Ubuntu 26.04 does not"
             for name, (package, _part) in FROM_UBUNTU.items() if name not in packed]
    for path, inside in programs(root):
        asked = asks(inside)
        wrong += [f"{path.name} needs {name}, which is neither in the program nor on every desktop"
                  for name in asked.needed if name not in packed and name not in FROM_THE_SYSTEM]
        if asked.glibc > GLIBC:
            wrong.append(f"{path.name} needs glibc {'.'.join(map(str, asked.glibc))}, which is newer than Ubuntu 22.04's")
    wrong += [f"{name} is in the program, and every desktop has its own, which has to be the one that is used"
              for name in sorted(packed & FROM_THE_SYSTEM.keys())]
    return wrong


def in_order(carried: set[str]) -> list[Part]:
    """The parts to name, in the order they are listed above."""
    return [part for key, part in PARTS.items() if key in carried]
