# Building Goldwing Media Player from source

These instructions are for contributors. The released Windows installer
already includes the Player and its playback libraries; normal users do not
need Python, a separate VLC installation or these commands.

## Run from source

```powershell
python -m pip install -e ".[dev]"
python tools/fetch_vlc.py
python Player.pyw
```

The VLC fetch checks the pinned version/hash and prepares the Player's
permitted runtime. A standard system VLC containing CSS-enabled DVD plugins
is refused; use the prepared runtime.

## Check and build

```powershell
python tools/make_fixtures.py
python -m pytest tests/unit -q
python -m ruff check .
python tools/licence_notice.py
python tools/build_exe.py --clean
python tools/build_installer.py
python tools/licence_notice.py --check
```

Media fixtures are generated locally and excluded from Git. Tests requiring
unavailable media/runtime skip with instructions; check the skip summary.
If testing alongside a website worktree, set `WTI_TEST_WEB_ROOT` to that
checkout's root to cross-check its public source link against the update feed.
Otherwise this optional cross-project check uses a sibling `wetheindies-web`.

`tools/win_parts.py` lists every library inside the Windows program, whose it is
and its licence. The notice is written from that list, and `build_exe.py` holds
the list against the files it packed. The build stops when a file or a library
is packed that the list does not have, or when no file holds a library that is
on the list, and the refused program goes to `build/refused`. The list was read for Python 3.14, PyQt6 6.11.0
and Qt 6.11.2 (`PyQt6-Qt6==6.11.2`). With other versions the build stops. Then
read what changed, and mend the list and the texts in `licences/libraries`.

Inno Setup 6 is required to build the Windows installer. Builds are unsigned
until the separate signing step in [RELEASING.md](RELEASING.md). Optional
showcase tools may need Pillow, OpenCV, FFmpeg or tsMuxeR; these are not Player
runtime dependencies.

## On a Mac

Use Python 3.12 from python.org. A newer Python packs files that
`tools/mac_parts.py` does not list yet, and the build stops until they are in it.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python tools/fetch_vlc.py
.venv/bin/python Player.pyw
```

`fetch_vlc.py` takes the libraries and plugins out of VideoLAN's own disk
image, pinned by version and hash, and leaves the DVD plugins behind. It mends
one jump in the reader of Blu-rays, which ended the program on Play after a
pause near the end of a film. No app is built with a reader that is not mended.
An installed VLC.app is refused, because its DVD plugins open locked DVDs.

```bash
.venv/bin/python tools/build_mac.py
.venv/bin/python -m pytest tests/unit -q
```

The tests also look through the app in `dist`, so build first. Tests that need
sample discs are skipped until `tools/make_fixtures.py` has made them. That
tool needs FFmpeg on the PATH and downloads tsMuxeR. Run it again when it has
changed: old samples fail new tests.

The app and its disk image go in `dist/mac-arm64` or `dist/mac-x86_64`, and only
once every check has passed. Each build is for one processor. On Apple silicon
the Intel one is made with an Intel Python:

```bash
arch -x86_64 /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 -m venv .venv-x86_64
arch -x86_64 .venv-x86_64/bin/python -m pip install -e ".[dev]"
arch -x86_64 .venv-x86_64/bin/python tools/fetch_vlc.py --arch x86_64
arch -x86_64 .venv-x86_64/bin/python tools/build_mac.py
```

An older Python carries an OpenSSL whose licence does not go with the GPL. The
build stops and says so, unless `--test` marks a build that will not be handed
out. The oldest macOS the app opens on is set by the Qt the app was built with.
`pyproject.toml` names a Qt for each kind of Mac: macOS 10.15 on Intel and
macOS 12 on Apple silicon. The build prints what the app needs, and an app that
needs a newer macOS than that is not signed.

`tools/mac_parts.py` lists every library inside the Mac app, whose it is and its
licence. The notice in the app is written from that list, and the build stops
when a file or a library is packed that the list does not have. After a new
VLC, Qt or Python, read what changed, then mend the list and the texts in
`licences/libraries`.

The build signs nothing. A Mac that downloaded an unsigned disk image asks
before opening the app; the steps are in "Read me first.txt" on the image.
Signing is a separate step in [RELEASING.md](RELEASING.md).

## On Linux

To run it from source, on 64-bit Linux with X11 or XWayland and Python 3.10 or
later:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python tools/fetch_vlc.py --zip goldwing-engine-3.0.24-linux-x86_64.tar.xz
.venv/bin/python Player.pyw
```

VideoLAN hands out no engine for Linux, and the VLC of a Linux system opens
locked discs when it finds the libraries for that. So Goldwing never uses that
one. Its own engine is built from VideoLAN's source, and the recipe is in
[tools/linux](tools/linux/README.md). `fetch_vlc.py` takes the archive that comes
out, if the hash is the one it knows. A build of the same recipe comes out the
same.

Qt on a plain Ubuntu also asks for
`sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xkb1`.
The AppImage brings those along.

The AppImage is built inside a folder with Ubuntu 22.04 in it, so that Goldwing
runs on that and on everything newer. Nothing is installed on the Linux you do it
on:

```bash
sudo tools/linux/build_app.sh WORK DOWNLOADS
GOLDWING_APPIMAGE=WORK/out/GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage \
    .venv/bin/python -m pytest tests/unit/test_linux_package.py tests/integration/test_linux_package.py
```

`tools/linux/README.md` says what has to be in `DOWNLOADS`. The commit that is
checked out is what gets built, and two builds of one commit come out the same.
Beside the AppImage and its `.sha256` comes an archive with the source of what is
in it.

`tools/linux_parts.py` lists every library in the AppImage, whose it is and its
licence. The notice is written from that list, and the build stops:

- when a file or a library is packed that the list does not have, or one on the
  list is not there;
- when something is missing that a plain Ubuntu 26.04 lacks, or something is
  packed that has to be the computer's own, such as what a graphics driver needs;
- when anything goes by the name of a library that opens locked discs, or speaks
  of one.

The sample discs are made on Windows or a Mac: `tools/make_fixtures.py` makes no
disc images on Linux. Copy `tests/fixtures/_generated` over. The tests with the
engine and the window want a screen: `xvfb-run -a python -m pytest tests/integration`.
