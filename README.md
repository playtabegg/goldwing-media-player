# Goldwing Media Player

**Put a disc in. It plays.**

Goldwing is a free player for films, music and compatible game discs, for
Windows, Mac and Linux. You need no account, and no internet to play.

![Goldwing playing Night of the Living Dead from a Blu-ray, with its cover and chapters beside the film](docs/pictures/film.png)

## Download

| Your computer | File |
|---|---|
| **Windows** 10 (1809 or later) or 11, 64-bit | [Goldwing 1.1.0 for Windows](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-Setup-1.1.0.exe) |
| **Mac with an Apple chip**, macOS 12 (Monterey) or later | [Goldwing 1.1.0 for Apple silicon](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Mac-Apple-silicon.dmg) |
| **Mac with an Intel chip**, macOS 10.15 (Catalina) or later | [Goldwing 1.1.0 for Intel](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Mac-Intel.dmg) |
| **Linux**, 64-bit, Ubuntu 22.04 or later, or another Linux with glibc 2.35 or later | [Goldwing 1.1.0 for Linux](https://github.com/playtabegg/goldwing-media-player/releases/download/v1.1.0/GoldwingMediaPlayer-1.1.0-Linux-x86_64.AppImage) |

- **On Windows,** run the installer. Everything Goldwing needs is inside.
- **On a Mac,** open the download and drag **Goldwing** onto **Applications**.
  Not sure which Mac you have? Open the Apple menu, then **About This Mac**. A Mac
  with an Apple chip has a line called **Chip**. An Intel Mac has a line called
  **Processor**.
- **On Linux,** right-click the file, open its **Properties** and allow the file to
  run as a program. Then double-click the file. If the file does not open, install
  `fuse3` and try again. Disc images need `udisks2`, and a Wayland desktop needs
  XWayland. Most desktops have both.

The Windows installer is signed by **We The Indies, LLC**. The Mac apps are signed
by We the Indies, LLC and checked by Apple. Every download has its SHA-256 beside
it on the [release page](https://github.com/playtabegg/goldwing-media-player/releases/tag/v1.1.0).

## What it plays

- **Films:** unprotected DVDs and Blu-rays, with their chapters and menus. Java
  menus on Blu-rays (BD-J) do not open; the films on those discs still play.
- **Music:** audio CDs, and album folders with WAV files and a cue sheet.
- **Game discs:** compatible discs from [We the Indies](https://wetheindies.com)
  and discs made with [Rialto](https://wetheindies.com/resources/rialto) open their
  own menu on Windows. If a disc has a Mac or Linux version of the game, Goldwing
  takes you to that version.
- **Folders and disc images:** ISO images, BDMV and VIDEO_TS folders, and the files
  on a data disc.

![A DVD menu in Goldwing: Carnival of Souls, with Play and Chapters](docs/pictures/menu.png)

Real discs need a disc drive. Folders and disc images do not.

**Commercial DVDs and Blu-rays with copy protection (CSS and AACS) do not play.**
Officially licensed playback is planned. Ultimately, the hurdle for me is
affording the licences.

## Updates

Choose **Help > Check for a new Goldwing** when you want to look for a new version.
Goldwing never checks by itself, and has no telemetry.

## Source

Goldwing is built with **VLC's libVLC** and free under the **GNU General Public
License, version 3 or later**. See [LICENSE](LICENSE). VLC's libraries and the other
parts inside have licences of their own, listed in the notice that comes with
Goldwing. The source of each version is at its release tag.
[Building from source](BUILDING.md) and the [release guide](RELEASING.md) are for
contributors.
