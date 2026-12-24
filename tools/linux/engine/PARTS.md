# What is in the engine of Goldwing for Linux

Everything by others that is inside its files, for the licence notice. All of it
is in the plugins named here and nowhere else: each library is linked into the
plugin that uses it. The source of every one is in the source archive beside the
program, as it was fetched, and the terms are in it under the name given last.

The list was made by comparing the names of the functions in each built library
with those in each plugin before it was stripped (`nm`), and by the words the
libraries leave behind. `prove_engine.sh` does not check it.

| Part | Version | In these files | Licence | Its terms |
|---|---|---|---|---|
| VLC: libVLC, libVLCcore and the plugins | 3.0.24, changed | all | LGPL 2.1 or later. hqdn3d, yadif and the colour conversion for MMX (i420_rgb_mmx) in it are GPL 2 or later | COPYING.LIB, COPYING |
| libbluray | 1.4.1, changed | libbluray | LGPL 2.1 or later | COPYING |
| libudfread | 1.2.0, inside libbluray's source | libbluray | LGPL 2.1 or later | contrib/libudfread/COPYING |
| libxml2 | 2.15.3 | libbluray, xml | MIT | Copyright |
| FFmpeg: libavcodec, libavformat, libavutil, libswscale | 8.1.2 | avcodec, swscale | LGPL 2.1 or later: built without its GPL parts | LICENSE.md, COPYING.LGPLv2.1 |
| libgsm | 1.0.13 | avcodec | libgsm's own | COPYRIGHT |
| dav1d | 1.5.4 | dav1d | BSD, 2 clauses | COPYING |
| FAAD2 | 2.11.3 | faad | GPL 2 or later, with a sentence to show | COPYING |
| libmad | 0.16.4 | mad | GPL 2 or later | COPYING, COPYRIGHT |
| mpg123 | 1.33.6 | mpg123 | LGPL 2.1 | COPYING |
| FLAC | 1.4.2 | flac | BSD, 3 clauses | COPYING.Xiph |
| libogg | 1.3.6 | flac, ogg, vorbis | BSD, 3 clauses | COPYING |
| libvorbis | 1.3.7 | ogg, vorbis | BSD, 3 clauses | COPYING |
| libtheora | 1.1.1 | theora | BSD, 3 clauses | COPYING, LICENSE |
| Opus | 1.6.1 | opus | BSD, 3 clauses | COPYING |
| Speex | 1.2.1 | speex | BSD, 3 clauses | COPYING |
| SpeexDSP | 1.2.1 | speex_resampler | BSD, 3 clauses | COPYING |
| libkate | 0.4.1 | kate | BSD, 3 clauses | COPYING |
| libsamplerate | 0.1.9 | samplerate | BSD, 2 clauses | COPYING |
| libebml, libmatroska | 1.4.6, 1.7.2 | mkv | LGPL 2.1 or later | LICENSE.LGPL |
| UTF8-CPP | 3.2.5 | mkv, through libebml | Boost 1.0 | LICENSE |
| libdvbpsi | 1.3.3 | ts | LGPL 2.1 or later | COPYING |
| aribb24 | 1.0.3 | aribsub, ts | LGPL 2.1 or later, by the head of each source file. The COPYING beside them is the GPL 3 | src/*.c, src/*.h |
| libpng | 1.6.58 | aribsub, png, ts | libpng's own | LICENSE |
| libjpeg | 10 | jpeg | the IJG's own, with a sentence to show | README |
| libass | 0.17.5 | libass | ISC | COPYING |
| HarfBuzz | 14.2.1 | freetype, libass | Old MIT | COPYING |
| GNU FriBidi | 1.0.12 | freetype, libass | LGPL 2.1 or later | COPYING |
| libplacebo, with TA from mpv | 0.2.1 | gl | LGPL 2.1 or later, TA is ISC | LICENSE |
| libgcc and libstdc++, small parts the compiler adds | 11 | all | GPL 3 with the runtime exception | |

VLC's own source also holds smaller things by others. The lists of the Windows
and the Mac program name them (`tools/win_parts.py`, `tools/mac_parts.py`), and
they are the same here: Opus's header reader, json-parser in the plugin for audio
CDs, Freeverb in the spatializer. memrchr comes from glibc here.

**From the person's computer, linked and not in the engine:** glibc, libstdc++,
libgcc, zlib, FreeType, Fontconfig, PulseAudio's library, ALSA's library, Xlib,
XCB, OpenGL and EGL.

**Built, in the source archive, and not in any file:** OpenJPEG. VideoLAN's recipe
for FFmpeg asks for it, and only the part of FFmpeg that writes pictures uses it.

**In the Windows program and not here:** OpenJPEG, LAME, libgcrypt, libgpg-error,
libcddb, GNU regex, GNU libiconv, GNU libintl, libpostproc, zlib, FreeType,
Fontconfig.
