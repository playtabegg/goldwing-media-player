# Goldwing Media Player

**A free media player for films, music and compatible game discs.**

Goldwing brings playback, chapters and your disc's artwork into one app, for
Windows, Mac and Linux. Goldwing uses **VLC's libVLC playback engine** and is free
software under the **GNU General Public License, version 3 or later**.

Play films, albums and compatible Windows game discs made and distributed
through [We the Indies](https://wetheindies.com), an independent physical
publisher for games, films and music. That includes compatible discs built
with [Rialto](https://wetheindies.com/resources/rialto), the free disc-making
software for independent developers, filmmakers and musicians. Goldwing also
plays supported unprotected discs you already own.

## Download for Windows

[**Download Goldwing Media Player 1.1.0**](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-Setup-1.1.0.exe)

Windows 10 (1809 or later) or Windows 11, 64-bit. **The installer includes the
Player and its playback libraries. You do not need to install VLC, Python or
other prerequisites, or run terminal commands.**

Run the installer. At the end, leave **Open Goldwing Media Player** selected
to open it, or use its Start menu shortcut later. Choose **Open a folder**,
**Open a disc image**, or a disc in your drive. Install for your Windows user;
the installer does not take over file associations.

The installer is code-signed by **We The Indies, LLC**. Check the publisher and
the [published SHA-256](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-Setup-1.1.0.exe.sha256)
before installing. A new signed installer can still prompt Windows SmartScreen.

## Download for Mac

- [**Goldwing 1.1.0 for Apple silicon**](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Mac-Apple-silicon.dmg):
  a Mac with an Apple chip.
- [**Goldwing 1.1.0 for Intel**](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Mac-Intel.dmg):
  a Mac with an Intel chip.

Not sure which one? Open the Apple menu, then **About This Mac**. A Mac with an
Apple chip has a line called **Chip**. An Intel Mac has a line called
**Processor**. An Intel Mac needs macOS 10.15 (Catalina) or later. A Mac with an
Apple chip needs macOS 12 (Monterey) or later.

Open the download and drag **Goldwing** onto **Applications**. Everything
Goldwing needs is inside the app. The app is signed by We the Indies, LLC and
checked by Apple. Each download has a published SHA-256 beside it on the
[release page](https://github.com/playtabegg/goldwing-media-player/releases/tag/v1.1.0).

## Download for Linux

[**Goldwing 1.1.0 for Linux**](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage),
for a 64-bit PC with an Intel or AMD processor. The file is an AppImage: Goldwing
in one file. On most desktops there is nothing else to install.

1. Download the file.
2. Right-click the file and open its **Properties**. Allow the file to run as a
   program. Ubuntu 24.04 calls this **Executable as Program**. On other systems the
   line is under **Permissions**.
3. Double-click the file.

Or in a terminal:

```bash
chmod +x GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage
./GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage
```

Goldwing needs Ubuntu 22.04 or later, or another Linux with glibc 2.35 or later.
Goldwing was tried on Ubuntu 24.04. On a Wayland desktop, Goldwing needs XWayland,
and disc images need `udisks2`. Most desktops have both.

If the file does not open, install `fuse3` with your system's own software and try
again. Or unpack the file in a folder of your own and start what comes out:

```bash
./GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage --appimage-extract
./squashfs-root/AppRun
```

Two more files lie beside it on the
[release page](https://github.com/playtabegg/goldwing-media-player/releases/tag/v1.1.0):
its SHA-256, and an archive with the source of the libraries inside. Nobody needs
the archive to play a disc.

## What it plays

- **Films:** unprotected DVD-Video and Blu-ray, with chapters and supported
  menus. Blu-ray HDMV menus are supported; Java-based BD-J menus are not.
- **Music:** audio CDs, and album folders with WAV files and a cue sheet, such
  as the album copies from We the Indies. Other music files open in your own
  music program. Track names come from the disc's CD-TEXT when the disc has it.
  On a Mac, the names the Mac already knows come first.
- **We the Indies and Rialto discs:** supported films, music and Windows
  game launchers, with the title, chapters and actual case/disc artwork
  supplied on the disc.
- **Game discs, on Windows:** open a compatible launcher or menu to install or
  start the game. The game keeps its own system requirements; Goldwing is
  not a console emulator.
- **Game discs, on a Mac:** Goldwing shows the disc and its artwork. If the
  disc has a Mac version of the game, Goldwing opens that version. A version
  packed in one file is copied to your Downloads folder instead. A Windows game
  needs Windows, and Goldwing says so.
- **Game discs, on Linux:** the same. If the disc has a Linux version of the
  game, Goldwing shows the folder, or copies the file to your Downloads folder.
- **Images, folders and archives:** open supported ISO images, BDMV and
  VIDEO_TS folders, or browse files on data and M-Disc archives.

A readable disc and matching optical drive are needed for physical media;
folders and images play without a drive. Compatibility depends on the disc's
format and content.

## Your copies and updates

Keep a disc folder on your shelf to open the same copy again. Playback needs
no account, and Goldwing has no telemetry or automatic update nag.

Use **Help > Check for a new Goldwing** when you want to check for updates.
Goldwing verifies the signed feed before offering an update. On Windows,
Goldwing asks before downloading, then checks the installer's signature and
checksum. On a Mac, Goldwing opens the download page, and you put the new app
in Applications yourself. On Linux, Goldwing opens the download page too, and the
new file takes the place of the old one.

## Protected commercial discs and the roadmap

**CSS-protected DVDs and AACS-protected Blu-rays do not play in Goldwing.**
Goldwing does not include a descrambler or claim licensed protected playback.
Code-signing the installer does not grant disc-content licences.

Officially licensed protected-disc playback is planned for a future update.
We will obtain the appropriate licences and meet their requirements before
offering it. See [DVD CCA](https://www.dvdcca.org/) and
[AACS licensing](https://aacsla.com/license-aacs/) for those processes.

**Ultimately, the hurdle for me is affording the licences that let me offer
official protected-disc playback.**

## Source and contributors

Goldwing is free software under the **GNU General Public License, version 3
or later**. See [LICENSE](LICENSE). VLC's playback libraries and other bundled
components retain their own licences, listed in the installed notices.

[Building from source](BUILDING.md) is for contributors; nobody else needs
those steps. Maintainers can use the [release guide](RELEASING.md).
The version's release tag identifies its corresponding source. Signing keys,
vendored runtime binaries and private disc libraries are excluded from Git.
