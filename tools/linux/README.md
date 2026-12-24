# The engine of Goldwing for Linux

On Windows and on a Mac, Goldwing carries the engine VideoLAN hands out, less
the parts it does not want. VideoLAN hands out no engine for Linux, and the ones
the distributions build open locked discs as soon as libdvdcss or libaacs is on
the computer. So this one is built here, from VideoLAN's own source of
VLC 3.0.24 and VideoLAN's own list of libraries.

| | |
|---|---|
| `build_engine.sh` | makes the engine, and the archive with its source |
| `prove_engine.sh` | looks for a lock-opener in every file, and tries to lead the engine to one |
| `play_engine.py` | plays every sample disc with it, without a window or sound |
| `patches/` | what is changed in libbluray and in VLC |
| `engine/libraries.allow` | the libraries that are built. Any other stops the build |
| `engine/plugins.allow` | the plugins that are packed. Any other stops the build |
| `engine/plugins.left-out` | plugins that get built and stay out, and why |
| `engine/tarballs.sha256` | every source file by hash, and where it comes from |
| `engine/PARTS.md` | everything by others that is in the engine: version, file, licence |
| `build_app.sh` | makes the AppImage: Goldwing with this engine, and the source that goes beside it |
| `app/requirements.txt` | what the AppImage takes from pypi.org, by hash |
| `app/runtime-sources.sha256` | the source of the small program at the front of the AppImage |

## Building it

On any Linux with 15 GB free, as root, because it works inside a folder with
Ubuntu 22.04 in it. Nothing is installed on the Linux it runs on.

    sudo tools/linux/build_engine.sh WORK DOWNLOADS

`DOWNLOADS` holds two files. The script knows their hashes:

- `vlc-3.0.24.tar.xz` from https://get.videolan.org/vlc/3.0.24/
- `ubuntu-base-22.04.5-base-amd64.tar.gz` from
  https://cdimage.ubuntu.com/ubuntu-base/releases/22.04/release/

The rest is fetched by VideoLAN's recipes and checked twice, against the hash in
VLC's source and against ours. The compilers and Ubuntu's own packages come from
Ubuntu's archive of one day (`PACKAGES_OF`), so a build next year gets the same
ones. A stopped build goes on where it was when the script is started again. For
a build from nothing, remove `WORK/root` first.

Then the proofs. The second needs a machine that is there for trying things: it
puts stand-ins for the lock-openers into the system and takes them out again.

    tools/linux/prove_engine.sh ENGINE
    tools/linux/prove_engine.sh ENGINE --live WORK/trial tests/fixtures/_generated LOCKED

`ENGINE` is the unpacked archive, `LOCKED` a Blu-ray folder with a made-up `AACS`
folder in it.

The source archive that comes out holds all fetched files. Unpack it, and
`recipe/build_engine.sh WORK downloads` builds the engine from it without
fetching anything but Ubuntu's packages.

## What is changed, and why

**libbluray loads nothing** (`libbluray-1.4.1-loads-nothing.patch`). libbluray
asks the system for libaacs, libbdplus and libmmbd, or for what `LIBAACS_PATH`
and `LIBBDPLUS_PATH` name, and has no switch for that. The one function that
loads a library loads none now, nothing asks it any more, and the names are gone.
A locked disc is still recognised, and VLC says so. Java went through the same
function, for discs whose menus are Java programs. Goldwing has never run those,
and here libbluray says that there is no Java.

**Play after a pause does not end the program**
(`libbluray-1.4.1-play-after-pause.patch`). libbluray 1.4.1 looks at the current
clip when a paused film goes on, and once all of the film has been read there is
none. The Windows and Mac programs have the same mend, made in the finished file.

**The engine uses its own plugins and no others**
(`vlc-3.0.24-own-plugins-only.patch`). VLC reads `VLC_PLUGIN_PATH` as well. On a
computer with the distribution's VLC, that would bring its DVD plugins in.

**Two dead options are out of VLC's list** (`vlc-3.0.24-no-dvd-names.patch`), so
that a search of the engine for the names of lock-openers finds none to explain
away.

**FFmpeg takes nothing it was not told to take.** It looks at the computer it is
built on, and some of what it finds it loads by itself later.

## What the program has to do

- Load `vlc/lib/libvlccore.so.9` first, by its full path, then
  `vlc/lib/libvlc.so.5`.
- Set `VLC_PLUGIN_PATH` to the empty string. The engine does not read it, but
  python-vlc fills it in when it is not there, and another program may.
- Keep the dates of the files when they are copied. `plugins.dat` holds the size
  and the date of every plugin, and one that does not match is opened again at
  every start. When a file has to change, run
  `tools/vlc-cache-gen vlc/lib/vlc/plugins` from the engine's archive after the
  last change. It needs the folder beside it as it is in the archive. Do not pack
  `tools`.

## Choices that are easy to undo by mistake

- **The prefix is `/opt/goldwing-engine-none`.** When VLC cannot find out where it
  is, it falls back to the folder it was built for. That one must exist nowhere.
- **RPATH, not RUNPATH.** Both make a file look beside itself. Only RPATH comes
  before `LD_LIBRARY_PATH`, and the distribution's VLC has a `libvlc_pulse.so.0`
  and a `libvlc_xcb_events.so.0` too. With RUNPATH and that VLC on
  `LD_LIBRARY_PATH`, both came from there when it was tried.
- **The audio CD plugin can still ask MusicBrainz.** VLC has no switch for that in
  the build. It asks only when `metadata-network-access` is on, which Goldwing
  switches off, and there is no plugin here that can open a web address.
- **fontconfig, freetype and zlib are the system's.** VideoLAN's own fontconfig
  would look for its settings in a folder of the computer it was built on, and
  find none of a person's fonts by name.
- **Few `-dev` packages.** VideoLAN's recipes leave out what they find on the
  system, and VLC then links to a library that a person may not have. That is why
  `libxcb-keysyms1-dev` and `libxcb-xv0-dev` are not there: a plain Ubuntu 26.04
  has neither library.
- **No VA-API, no VDPAU.** With them the main decoder does not load at all on a
  system without libva, and a packed libva is too old for tomorrow's drivers.
  Films are decoded by the processor.
- **No D-Bus.** VLC uses it to keep the screen on and to be told to pause by the
  desktop. Goldwing does the first by itself, for films and not for menus.
- **The names dvdread and dvdnav go into configure through a file** and not on its
  command line, because VLC keeps that line in the program.

## A newer VLC

Change the version, both hashes and the names of the patches. Then the build stops
at everything that is new: a library, a file, a plugin. Read what each of them is
before it goes on a list. Do the same with libbluray's `dl_dlopen`: search its
source for `dlopen` again.

## The AppImage

    sudo tools/linux/build_app.sh WORK DOWNLOADS

As root again, inside a folder of its own with Ubuntu 22.04 in it, and with 5 GB
free. `WORK` must not be the engine's. `DOWNLOADS` holds seven files. The script
knows the hashes of the first four, and `tools/fetch_vlc.py` that of the engine:

- `ubuntu-base-22.04.5-base-amd64.tar.gz`, as above
- `cpython-3.12.16+20261215-x86_64-unknown-linux-gnu-install_only.tar.gz` from
  https://github.com/astral-sh/python-build-standalone/releases/tag/20261215
- `appimagetool-x86_64.AppImage` from
  https://github.com/AppImage/appimagetool/releases/tag/1.9.1
- `runtime-x86_64` from
  https://github.com/AppImage/type2-runtime/releases/tag/20251108
- the engine, its source archive and the `.sha256` of both, from `build_engine.sh`

The commit that is checked out gets built, not what lies in the folder. The work is
done by `tools/build_linux.py`, and `tools/linux_parts.py` holds what came out
against the list of licences.

Choices that are easy to undo by mistake:

- **What is packed from Ubuntu is only what a plain Ubuntu 26.04 lacks**, and
  libxkbcommon, which has to be of the same version as libxkbcommon-x11. The rest
  comes from the computer. A graphics driver loads into Goldwing, and has to find
  the libraries it was built with, not older ones of ours.
- **There is no script in front of the program.** `AppRun` is a link to it. What a
  script sets, a web browser opened from Goldwing would be given along.
- **People choose files in their own desktop's window**, through its portal
  (`wti_player/ui/x11.py`). Qt's other way needs GTK, and all of GNOME with it.
- **Wayland's plugin is in the package for one message**: that this desktop has no
  X11 to show a film with.
- **The dates of the engine's files stay**, for the reason above. Everything else
  has the date of the commit, so two builds are the same.
