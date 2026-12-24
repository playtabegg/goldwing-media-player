"""Everything somebody else wrote that is inside ``Goldwing.app``.

The Mac notice is written from this list, and ``build_mac.py`` holds the list
against the app it has just made. A file nobody listed stops the build, and so
does a library found inside a file that is not listed as having it. So the
notice names what is there, and nothing that is not.

Qt is 6.9.2 in the app for Apple silicon and 6.4.3 in the one for Intel, and
the two do not hold the same.

How the list was made: the plugins by VideoLAN's own build recipes for this
version of VLC (``contrib/src`` and ``modules/*/Makefile.am``) and by the words
each library leaves in the file; Qt by the ``qt_attribution.json`` files beside
its source; Python by the list in its own documentation. Do the same for a new
version of any of them, then change the list.

The texts are in ``licences/libraries``. ``win_parts.py`` takes the parts from
here and adds what only the Windows program holds.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: Where the texts are: in the repository under ``licences``, and in the app
#: beside the notice.
TEXTS = "libraries"


@dataclass(frozen=True)
class Part:
    """One library, whose it is, and the licence it comes under."""

    name: str
    holder: str
    licence: str
    #: The files with its words in them. One with no folder is beside the notice.
    texts: tuple[str, ...] = ()
    #: Bytes only this library leaves in a file. Empty when it leaves none.
    mark: bytes = b""
    #: A sentence the licence asks for in the papers of the program.
    said: str = ""
    #: In some builds of the file that carries it and not in others.
    sometimes: bool = False
    #: Not there in a file that holds this other part instead.
    instead: str = ""

    @property
    def is_gpl(self) -> bool:
        """A decoder under the GPL. PyQt6 is too, and the notice names it by itself."""
        return self.licence.startswith("GPL")


def _text(*names: str) -> tuple[str, ...]:
    return tuple(f"{TEXTS}/{name}.txt" for name in names)


LGPL = "LGPL version 2.1 or later"
BSD2 = "the 2-clause BSD Licence"
BSD3 = "the 3-clause BSD Licence"
MIT = "the MIT Licence"
ISC = "the ISC Licence"
FREE = "no licence: given to the public domain"
_LGPL_TEXT = ("LGPL-2.1.txt",)
XIPH = "the Xiph.Org Foundation"

PARTS: dict[str, Part] = {
    # -- VLC, and what its plugins are built with
    "vlc": Part("libVLC, libVLCcore and VLC's plugins", "the VideoLAN team", LGPL, _LGPL_TEXT),
    "ffmpeg": Part(
        "FFmpeg (libavcodec, libavformat, libavutil, libswscale)",
        "the FFmpeg developers",
        # Since VLC 3.0.24 VideoLAN builds it without --enable-gpl.
        LGPL,
        (*_LGPL_TEXT, *_text("FFmpeg", "FFmpeg-notices")),
        b"Update your FFmpeg version to the newest one from Git",
    ),
    "yadif": Part("Yadif, in VLC's deinterlacer", "Michael Niedermayer", "GPL version 2 or later", ("GPL-2.0.txt",)),
    "mad": Part("libmad", "Underbit Technologies", "GPL version 2 or later", ("GPL-2.0.txt",), b"bad main_data_begin pointer"),
    "faad": Part(
        "FAAD2", "Nero AG", "GPL version 2 or later", ("GPL-2.0.txt",), b"Gain control not yet implemented",
        said="Code from FAAD2 is copyright (c) Nero AG, www.nero.com",
    ),
    "lame": Part("LAME", "the LAME developers", "LGPL version 2 or later", _LGPL_TEXT, b"LAME3."),
    "openjpeg": Part("OpenJPEG", "the Université catholique de Louvain and others", BSD2, _text("OpenJPEG"), b"Created by OpenJPEG"),
    "gsm": Part("libgsm", "Jutta Degener and Carsten Bormann, Technische Universität Berlin", "the libgsm Licence", _text("libgsm"), b"Gsm_Preprocess"),
    "bluray": Part("libbluray", "the VideoLAN team", LGPL, _LGPL_TEXT, b"LIBBLURAY_"),
    "udfread": Part("libudfread", "the VideoLAN team", LGPL, _LGPL_TEXT, b"udfread ERROR"),
    "dvbpsi": Part("libdvbpsi", "the VideoLAN team", LGPL, _LGPL_TEXT, b"dvbpsi_AttachDemux"),
    "aribb24": Part("aribb24", "Naohiro Koriyama and the VideoLAN team", "LGPL version 2.1 or later", _LGPL_TEXT, b"arib parser was created"),
    "matroska": Part("libmatroska and libebml", "the Matroska project", LGPL, _LGPL_TEXT, b"KaxSegment"),
    "utfcpp": Part("UTF8-CPP, in libebml", "Nemanja Trifunovic", "the Boost Software License 1.0", _text("utfcpp")),
    "mpg123": Part("mpg123", "the mpg123 project", "LGPL version 2.1", _LGPL_TEXT, b"libmpg123"),
    "placebo": Part("libplacebo", "Niklas Haas and the mpv developers", LGPL, _LGPL_TEXT, b"libplacebo: ABI mismatch"),
    "mpv-ta": Part("TA, in libplacebo", "the mpv developers", ISC, _text("mpv-ta")),
    "fribidi": Part("GNU FriBidi", "Behdad Esfahbod, Dov Grobgeld and others", LGPL, _LGPL_TEXT, b"(GNU FriBidi)"),
    "intl": Part("GNU libintl", "the Free Software Foundation", LGPL, _LGPL_TEXT, b"GETTEXT_LOG_UNTRANSLATED"),
    "memrchr": Part("memrchr, in libVLCcore", "Todd C. Miller", ISC, _text("memrchr")),
    "libass": Part("libass", "the libass authors", ISC, _text("libass"), b"libass/ass_"),
    "dav1d": Part("dav1d", "the VideoLAN team and the dav1d authors", BSD2, _text("dav1d"), b"dav1d_"),
    "samplerate": Part("libsamplerate", "Erik de Castro Lopo", BSD2, _text("libsamplerate"), b"Best Sinc Interpolator"),
    "ogg": Part("libogg", XIPH, BSD3, _text("libogg")),
    "vorbis": Part("libvorbis", XIPH, BSD3, _text("libvorbis"), b"Xiph.Org libVorbis"),
    "theora": Part("Theora", XIPH, BSD3, _text("Theora"), b"Xiph.Org libtheora"),
    "flac": Part("FLAC", "Josh Coalson and the Xiph.Org Foundation", BSD3, _text("FLAC"), b"reference libFLAC"),
    "opus": Part("Opus", "Xiph.Org, Skype, Octasic, CSIRO and others", BSD3, _text("Opus"), b"libopus 1."),
    "opus-header": Part("The Opus header reader, in VLC", XIPH, BSD2, _text("Opus-header")),
    "speex": Part("Speex and SpeexDSP", "the Xiph.Org Foundation, Jean-Marc Valin and others", BSD3, _text("Speex")),
    "kate": Part("libkate", "Vincent Penquerc'h", BSD3, _text("libkate"), b"libkate"),
    "libxml2": Part("libxml2", "Daniel Veillard and contributors", MIT, _text("libxml2", "libxml2-notices"), b"program compiled against libxml"),
    "zlib": Part("zlib", "Jean-loup Gailly and Mark Adler", "the zlib Licence", _text("zlib"), b" inflate 1."),
    # -- in VLC and in Qt too
    "libjpeg": Part(
        "libjpeg", "Thomas G. Lane, Guido Vollbeding and the Independent JPEG Group", "the IJG Licence",
        _text("libjpeg"), b"JPEGMEM",
        said="This software is based in part on the work of the Independent JPEG Group.",
    ),
    "libpng": Part("libpng", "the PNG Reference Library Authors", "the libpng Licence", _text("libpng"), b"length exceeds libpng limit"),
    "freetype": Part(
        "FreeType", "David Turner, Robert Wilhelm and Werner Lemberg", "the FreeType Licence",
        _text("FreeType", "FreeType-BDF", "FreeType-PCF"), b"FREETYPE_PROPERTIES",
        said="Portions of this software are copyright (c) 1996-2026 The FreeType Project (www.freetype.org). All rights reserved.",
    ),
    "harfbuzz": Part("HarfBuzz", "Google, Red Hat, Behdad Esfahbod and others", "the Old MIT Licence", _text("HarfBuzz"), b"HB_SHAPER_LIST"),
    # -- Qt, and what is inside it
    "qt": Part("Qt", "The Qt Company", "LGPL version 3", ("LGPL-3.0.txt", "GPL-3.0.txt")),
    "qt-small": Part(
        "MD4, MD5, SHA-1, Keccak, BLAKE2 and SipHash, in Qt",
        "their authors", "CC0 1.0, or no licence: given to the public domain",
    ),
    "double-conversion": Part("double-conversion, in Qt", "the V8 project authors", BSD3, _text("double-conversion")),
    "easing": Part("Easing equations, in Qt", "Robert Penner", BSD3, _text("Easing-equations")),
    "forkfd": Part("forkfd, in Qt", "Intel Corporation and Klarälvdalens Datakonsult AB", MIT, _text("forkfd")),
    "pcre2": Part("PCRE2, in Qt", "the University of Cambridge, Philip Hazel and Zoltan Herczeg", BSD3, _text("PCRE2"), b"PCRE2_"),
    "sljit": Part("SLJIT, in PCRE2", "Zoltan Herczeg", BSD2, _text("SLJIT"), b"bit (little endian + unaligned)", sometimes=True),
    "rfc6234": Part("SHA-2 from RFC 6234, in Qt", "the IETF Trust and the authors of the code", BSD3, _text("RFC-6234")),
    "brg-endian": Part("brg_endian.h, in Qt", "Brian Gladman", BSD2, _text("brg_endian")),
    "tinycbor": Part("TinyCBOR, in Qt", "Intel Corporation", MIT, _text("TinyCBOR")),
    "apple": Part("Apple's sample code, in Qt", "Apple, Inc.", BSD3, _text("Apple-samples")),
    "tika": Part("Apache Tika's list of file types, in Qt", "the Apache Software Foundation", "the Apache License 2.0", ("Apache-2.0.txt",), instead="mime"),
    "mime": Part(
        "The freedesktop.org list of file types, in Qt", "the authors of the shared MIME database",
        "the GPL version 2 or later", ("GPL-2.0.txt", *_text("freedesktop-MIME")), b"update-mime-info said", sometimes=True,
    ),
    "unicode": Part(
        "Unicode character data", "Unicode, Inc.", "the Unicode License, version 3 or the one before", _text("Unicode", "Unicode-before-3"),
    ),
    "dbus": Part("The libdbus-1 headers, in Qt", "CodeFactory AB and Red Hat, Inc.", "the GPL version 2 or later", ("GPL-2.0.txt",)),
    "emoji": Part("Emoji Segmenter, in Qt", "Google LLC", "the Apache License 2.0", ("Apache-2.0.txt",), b"QT_DISABLE_EMOJI_SEGMENTER", sometimes=True),
    "md4c": Part("MD4C, in Qt", "Martin Mitáš", MIT, _text("MD4C"), b"mity/md4c"),
    "srgb": Part("The sRGB2014 colour profile, in Qt", "the International Color Consortium, 2015", "the ICC's own terms", _text("sRGB-profile"), b"sRGB2014"),
    "imlib2": Part("Smooth image scaling, in Qt", "Daniel M. Duley, Carsten Haitzler and others", "the 2-clause BSD Licence and the Imlib2 Licence", _text("Imlib2")),
    "x11": Part("Region code from the X server, in Qt", "the X Consortium and Digital Equipment Corporation", "the X11 Licence", _text("X-Consortium")),
    "aglfn": Part("The Adobe Glyph List, in Qt", "Adobe Systems, 2002 to 2015", BSD3, _text("Adobe-Glyph-List")),
    "webgradients": Part("WebGradients, in Qt", "itmeo", MIT, _text("WebGradients")),
    "jpeg-turbo": Part("libjpeg-turbo, in Qt", "D. R. Commander and others", BSD3, _text("libjpeg-turbo", "libjpeg-turbo-2.1"), b"libjpeg-turbo version"),
    "libtiff": Part("libtiff, in Qt", "Sam Leffler and Silicon Graphics, Inc.", "the libtiff Licence", _text("libtiff"), b"LIBTIFF, Version"),
    "libwebp": Part("libwebp, in Qt", "Google Inc.", BSD3, _text("libwebp"), b"SharpYuv"),
    # -- Python, and what is inside it
    "python": Part("Python", "the Python Software Foundation", "the PSF Licence", ("Python-LICENSE.txt",)),
    "python-inside": Part(
        "Code by others inside Python", "the people the file names", "the terms in the file", _text("Python-libraries"),
    ),
    "expat": Part("Expat, in Python", "James Clark and the Expat maintainers", MIT, _text("Python-libraries"), b"expat_2."),
    "mpdecimal": Part("libmpdec, in Python", "Stefan Krah", BSD2, _text("Python-libraries"), b"libmpdec"),
    "hacl": Part("HACL*, in Python", "INRIA, CMU, Microsoft and the HACL* contributors", MIT, _text("HACL")),
    "python-hashes": Part("BLAKE2 and older hashes, in Python", "their authors", FREE),
    "xz": Part("liblzma, in Python", "Lasse Collin and contributors", FREE, mark=b"liblzma"),
    "openssl": Part("OpenSSL (libssl, libcrypto)", "the OpenSSL Project", "the Apache License 2.0", ("Apache-2.0.txt",), b"crypto/evp/digest.c"),
    # Only ever in a test build, which refuse_an_old_openssl keeps on this desk.
    "openssl-old": Part("OpenSSL 1.1 (libssl, libcrypto)", "the OpenSSL Project", "the OpenSSL and SSLeay Licences", mark=b"crypto/evp/digest.c"),
    "pyqt": Part("PyQt6", "Riverbank Computing", "the GPL version 3", ("GPL-3.0.txt",)),
    "sip": Part("PyQt6-sip", "Riverbank Computing", BSD2, ("PyQt6-sip-LICENSE.txt",)),
    "pyobjc": Part("PyObjC", "Ronald Oussoren and contributors", MIT, ("PyObjC-LICENSE.txt",)),
    "python-vlc": Part("python-vlc", "the VideoLAN team and Olivier Aubert", LGPL, _LGPL_TEXT),
    "pyinstaller": Part(
        "PyInstaller, the part that starts the program", "the PyInstaller Development Team",
        "the GPL version 2 or later, with an exception for the programs it starts", ("PyInstaller-COPYING.txt",),
    ),
    "fonts": Part("Playfair Display and Outfit", "their designers", "the SIL Open Font Licence 1.1, in the program beside the typefaces"),
}

#: What each plugin holds beside VideoLAN's own code. One that is not here
#: holds nothing else, and must be in ``VLC_ALONE``.
PLUGINS: dict[str, tuple[str, ...]] = {
    "aribsub": ("aribb24", "libpng", "zlib"),
    "avcodec": ("ffmpeg", "lame", "openjpeg", "gsm", "zlib"),
    "caopengllayer": ("placebo", "mpv-ta"),
    "dav1d": ("dav1d",),
    "deinterlace": ("yadif",),
    "faad": ("faad",),
    "flac": ("flac", "ogg"),
    "freetype": ("freetype", "fribidi", "harfbuzz", "unicode", "zlib"),
    "inflate": ("zlib",),
    "jpeg": ("libjpeg",),
    "kate": ("kate", "ogg"),
    "libass": ("libass", "freetype", "fribidi", "harfbuzz", "unicode", "zlib"),
    "libbluray": ("bluray", "udfread", "libxml2", "freetype", "zlib"),
    "mad": ("mad",),
    "mkv": ("matroska", "utfcpp", "zlib"),
    "mp4": ("zlib",),
    "mpg123": ("mpg123",),
    "ogg": ("ogg", "vorbis"),
    "oggspots": ("ogg",),
    "opus": ("opus", "opus-header", "ogg"),
    "png": ("libpng", "zlib"),
    "samplerate": ("samplerate",),
    "speex": ("speex", "ogg"),
    "speex_resampler": ("speex",),
    "swscale": ("ffmpeg",),
    "theora": ("theora", "ogg"),
    "ts": ("dvbpsi", "aribb24", "opus-header", "libpng", "zlib"),
    "vorbis": ("vorbis", "ogg"),
    "vout_macosx": ("placebo", "mpv-ta"),
    "xml": ("libxml2",),
}

VLC_ALONE = frozenset(
    """
    access_concat imem attachment filesystem vcd cache_block cache_read prefetch decomp skiptags
    aiff asf au avi caf demux_cdg demux_stl demuxdump directory_demux diracsys es flacsys h26x
    image mjpeg mpgv nsc nsv nuv playlist ps pva rawaud rawdv rawvid subtitle tta ttml ty vc1
    vobsub voc wav xa adpcm aes3 araw cc cdg cvdsub dvbsub g711 lpcm rawvideo scte18 scte27
    spudec stl subsdec substx3g subsusf svcdsub telx textst uleaddvaudio videotoolbox webvtt
    packetizer_a52 packetizer_av1 packetizer_copy packetizer_dirac packetizer_dts packetizer_flac
    packetizer_h264 packetizer_hevc packetizer_mlp packetizer_mpeg4audio packetizer_mpeg4video
    packetizer_mpegaudio packetizer_mpegvideo packetizer_vc1
    audio_format equalizer float_mixer gain integer_mixer normvol scaletempo simple_channel_mixer
    spdif tospdif trivial_channel_mixer ugly_resampler auhal tdummy
    chain cvpx grey_yuv i420_10_p010 i420_nv12 i420_rgb i420_yuy2 i422_i420 i422_yuy2 rv32 yuvp
    yuy2_i420 yuy2_i422 blend scale transform glconv_cvpx vdummy vmem
    """.split()
)

#: Every other program file in the app, by its name less the ending.
FILES: dict[str, tuple[str, ...]] = {
    "Goldwing": ("pyinstaller",),
    "libvlc.5": ("vlc",),
    "libvlccore.9": ("vlc", "intl", "memrchr"),
    "QtCore": (
        "qt", "qt-small", "double-conversion", "easing", "forkfd", "pcre2", "sljit", "rfc6234", "brg-endian",
        "tinycbor", "apple", "tika", "mime", "unicode",
    ),
    "QtDBus": ("qt", "dbus"),
    "QtGui": (
        "qt", "freetype", "harfbuzz", "libpng", "emoji", "md4c", "srgb", "imlib2", "x11", "aglfn", "webgradients",
    ),
    "QtWidgets": ("qt",),
    "libqcocoa": ("qt", "apple"),
    "libqjpeg": ("qt", "jpeg-turbo", "libjpeg"),
    "libqtiff": ("qt", "libtiff", "jpeg-turbo", "libjpeg"),
    "libqwebp": ("qt", "libwebp"),
    **dict.fromkeys(
        """libqgif libqicns libqico libqmacheif libqmacjp2 libqtga libqwbmp libqmacstyle libqminimal
        libqoffscreen libqtuiotouchplugin""".split(),
        ("qt",),
    ),
    **dict.fromkeys("QtCore.abi3 QtDBus.abi3 QtGui.abi3 QtWidgets.abi3".split(), ("pyqt",)),
    "sip": ("sip",),
    **dict.fromkeys(
        """_objc _inlines _machsignals _AppKit _AVFAudio _AVFoundation _CoreAudio _CoreFoundation _CoreMedia
        _Foundation _GameController _MediaPlayer""".split(),
        ("pyobjc",),
    ),
    "Python": ("python", "python-inside"),
    # The first two use the copy of zlib, bzip2 or libffi that macOS has.
    **dict.fromkeys(
        """zlib binascii _bz2 _ctypes _asyncio _bisect _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp
        _codecs_kr _codecs_tw _contextvars _csv _datetime _elementtree _heapq _json _multibytecodec
        _multiprocessing _opcode _pickle _posixshmem _posixsubprocess _queue _random _scproxy _socket
        _statistics _struct _typing _uuid _zoneinfo array cmath fcntl grp math mmap resource select syslog
        termios _hashlib _ssl _md5 _sha1 _sha3""".split(),
        ("python", "python-inside"),
    ),
    "_sha2": ("python", "hacl"),
    "_blake2": ("python", "python-hashes"),
    "_sha256": ("python", "python-hashes"),
    "_sha512": ("python", "python-hashes"),
    "_decimal": ("python", "mpdecimal"),
    "_lzma": ("python", "xz"),
    "pyexpat": ("python", "expat"),
    "unicodedata": ("python", "unicode"),
    "libssl.3": ("openssl",),
    "libcrypto.3": ("openssl",),
    "libssl.1.1": ("openssl-old",),
    "libcrypto.1.1": ("openssl-old",),
}

#: The Python packages in the app that are neither Python's own nor Goldwing's.
PACKAGES: dict[str, str] = {
    "PyQt6": "pyqt",
    "vlc": "python-vlc",
    "_pyi_rth_utils": "pyinstaller",
    **dict.fromkeys(
        """objc PyObjCTools AppKit AVFAudio AVFoundation CoreAudio CoreFoundation CoreMedia Foundation
        GameController MediaPlayer""".split(),
        "pyobjc",
    ),
}
OURS = frozenset({"wti_player", "Player"})

#: The one both Mac apps carry. The notice leads to its source.
PYTHON_VLC = "3.0.21203"

#: In every Mac build, whatever else is.
ALWAYS = ("vlc", "qt", "pyqt", "sip", "python", "pyobjc", "python-vlc", "pyinstaller", "fonts")

#: Libraries that media players and Python programs often carry and this app
#: does not, by the words they leave. One turning up means a new version of VLC,
#: Qt or Python was built with it, and nobody has read its licence yet.
NOT_CARRIED: dict[str, bytes] = {
    "x264": b"x264 [",
    "x265": b"x265 [",
    "libvpx": b"WebM Project VP",
    "libaom": b"AOMedia Project AV1",
    "bzip2": b"bzip2/libbzip2",
    "Brotli": b"rotli",
    "Zstandard": b"zstd",
    "SQLite": b"SQLite format 3",
    "Fontconfig": b"FONTCONFIG_FILE",
    "libgcrypt": b"libgcrypt",
    "GnuTLS": b"GnuTLS",
    "Lua": b"LUA_PATH",
    "TagLib": b"TagLib",
    "libssh2": b"libssh2",
    "ncurses": b"TERMINFO",
    "ICU": b"icudt",
    "Cairo": b"cairo_",
    "Tiger": b"tiger_",
    "Rust's own library": b"rust_panic",
    "libdvdcss": b"dvdcss",
}

_MACH_O = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
_PLUGIN = re.compile(r"lib(.+)_plugin\.dylib")


def programs(root: Path) -> Iterator[tuple[Path, bytes]]:
    """Every program file under ``root`` with its contents, each file once."""
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        named = path.suffix in (".dylib", ".so")
        with path.open("rb") as handle:
            if named or handle.read(4) in _MACH_O:
                handle.seek(0)
                yield path, handle.read()


def listed(name: str) -> tuple[str, ...] | None:
    """What the file called ``name`` is listed as holding, or None if nobody listed it."""
    plugin = _PLUGIN.fullmatch(name)
    if plugin:
        if plugin[1] in VLC_ALONE:
            return ("vlc",)
        inside = PLUGINS.get(plugin[1])
        return None if inside is None else ("vlc", *inside)
    name = re.sub(r"(\.cpython-\d+-darwin)?\.so$|\.dylib$", "", name)
    return FILES.get(name)


def look_through(root: Path) -> tuple[set[str], list[str]]:
    """The parts in the program files under ``root``, and what is wrong with the list."""
    # PARTS says that FFmpeg is under the LGPL. Built with its GPL parts, it said this
    # until VLC 3.0.23. The files of 3.0.24 say nothing either way, so silence proves
    # nothing: read VideoLAN's recipe for FFmpeg (contrib/src/ffmpeg) at each new VLC.
    never = {**NOT_CARRIED, "FFmpeg under the GPL": b"license: GPL version"}
    return hold(programs(root), listed, PARTS, never, "tools/mac_parts.py")


def hold(
    files: Iterable[tuple[Path, bytes]],
    listed: Callable[[str], tuple[str, ...] | None],
    known: Mapping[str, Part],
    not_carried: Mapping[str, bytes],
    here: str,
) -> tuple[set[str], list[str]]:
    """Hold a list against the files. ``here`` is the file somebody has to mend when the two differ."""
    carried: set[str] = set()
    wrong: list[str] = []
    for path, inside in files:
        parts = listed(path.name)
        if parts is None:
            wrong.append(f"{path.name} is packed, and {here} does not say what is in the file")
            continue
        for key in parts:
            part = known[key]
            other = known[part.instead].mark if part.instead else b""
            if (part.mark in inside) if part.sometimes else not (other and other in inside):
                carried.add(key)
        for key, part in known.items():
            # Both OpenSSLs leave the same words. The file's name tells them apart.
            if part.mark and part.mark in inside and key not in parts and part.mark not in {known[k].mark for k in parts}:
                wrong.append(f"{path.name} has {part.name} inside, and {here} does not say so")
        for name, mark in not_carried.items():
            if mark in inside:
                wrong.append(f"{path.name} has {name} inside, and no licence for {name} is accounted for")
    return carried, wrong


def packages_unaccounted(
    modules: set[str], own: frozenset[str], known: Mapping[str, str] = PACKAGES, here: str = "tools/mac_parts.py",
) -> list[str]:
    """Python packages in the app that are nobody's we know. ``own`` is Python's list of its own."""
    tops = {name.split(".")[0] for name in modules}
    return [
        f"The Python package {name} is packed, and {here} does not name the licence"
        for name in sorted(tops - own - OURS - known.keys())
    ]


def texts_missing(folder: Path, carried: set[str], known: Mapping[str, Part] = PARTS) -> list[str]:
    """Licence texts the parts ask for that are not in ``folder``, beside the notice."""
    asked = {text: known[key].name for key in sorted(carried) for text in known[key].texts}
    return [f"{text} is missing, and {name} asks for that text" for text, name in asked.items()
            if not (folder / text).is_file()]


def in_order(carried: set[str]) -> list[Part]:
    """The parts to name, in the order they are listed above."""
    return [part for key, part in PARTS.items() if key in carried or key in ALWAYS]
