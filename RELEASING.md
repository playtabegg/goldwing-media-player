# Releasing Goldwing Media Player

The public repository includes the Player, build tools and signed-feed
publisher. Installer signing and feed signing are separate steps. Neither
build nor feed preparation pushes code or publishes a release.

## A routine update

1. Bump `VERSION` in `wti_player/version.py` to the next `X.Y.Z`, update
   the README and GitHub release description, commit reviewed changes to `master`, and check the tree is
   clean. Keep the product name **Goldwing Media Player**.
2. Run the unit suite and lint. Prepare the pinned VLC runtime, build the EXE
   and installer, and check the generated licence notice:

   ```powershell
   python -m pytest tests/unit -q
   python -m ruff check .
   python tools/fetch_vlc.py
   python tools/licence_notice.py
   python tools/build_exe.py --clean
   python tools/build_installer.py
   python tools/licence_notice.py --check
   ```

   If VLC has a new version, run `python tools/fetch_vlc.py --force` before
   this, in a checkout with a `vendor` folder of its own.

   The program is packed with the notice that lies in `dist`, and
   `build_exe.py` writes that one again first. The build stops when the program
   holds a file or a library that the notice does not name. See
   [BUILDING.md](BUILDING.md).

3. Use an authorized Azure signing session and `python tools/publish.py --yes`.
   Require Authenticode **Valid**, publisher **We The Indies, LLC**, and the
   generated `.sha256` sidecar. Check actual playback from the built/installed
   Player; a design mockup is not playback proof.
4. With separate authority to use the existing protected app-release key,
   generate and verify the update bundle. Substitute the new version and
   actual key path; never place keys in the checkout:

   ```powershell
   python tools/release_feed.py publish --app goldwing --channel stable --version X.Y.Z --min-upgradable-from 1.0.2 --artifact dist/GoldwingMediaPlayer-Setup-X.Y.Z.exe --key <protected-key-path> --out dist/release --url https://github.com/playtabegg/goldwing-media-player/releases/download/vX.Y.Z/GoldwingMediaPlayer-Setup-X.Y.Z.exe
   ```

   The publisher requires the existing trusted release key and the signed
   installer. It derives the hash after signing, embeds the installer's
   minisign signature in `latest.json`, signs the feed and verifies disk files
   before reporting success. `--no-authenticode` is strictly for synthetic
   tests; never use it for a real release. Keep `--min-upgradable-from 1.0.2`:
   1.0.0 and 1.0.1 cannot start an installer they download, and the feed tells
   them to get the new version from the website.
5. Build and sign the two Mac apps on a Mac, from the same commit. See
   [The Mac apps](#the-mac-apps). Build the AppImage for Linux from that commit
   too. See [The AppImage for Linux](#the-appimage-for-linux).
6. With publication authority, put the release tag on the release commit and
   push that tag to the public repository. Then draft the release on it
   (`gh release create vX.Y.Z --draft --verify-tag`) with exactly eleven assets.
   A draft made before its tag is there would put the tag on the newest public
   commit, which is the last release:

   - `GoldwingMediaPlayer-Setup-X.Y.Z.exe`
   - `GoldwingMediaPlayer-Setup-X.Y.Z.exe.sha256`
   - `latest.json`
   - `latest.json.minisig`
   - `GoldwingMediaPlayer-X.Y.Z-Mac-Apple-silicon.dmg`
   - `GoldwingMediaPlayer-X.Y.Z-Mac-Apple-silicon.dmg.sha256`
   - `GoldwingMediaPlayer-X.Y.Z-Mac-Intel.dmg`
   - `GoldwingMediaPlayer-X.Y.Z-Mac-Intel.dmg.sha256`
   - `GoldwingMediaPlayer-X.Y.Z-Linux-x86_64.AppImage`
   - `GoldwingMediaPlayer-X.Y.Z-Linux-x86_64.AppImage.sha256`
   - `GoldwingMediaPlayer-X.Y.Z-Linux-source.tar`

   Never publish a release without `latest.json` and `latest.json.minisig`.
   Every installed Goldwing reads both from the newest release, so a release
   that lacks them breaks the update check for everybody.

   The standalone installer `.sig` is local verification material; its text
   is already embedded in the feed. Publish only after the complete draft is
   verified, and push `master` after that: the README on it links to files that
   exist only once the release is public. Keep the latest release stable so the
   existing feed address continues to work.
   The Linux source archive has to go out with the AppImage. The licences of the
   libraries we built ask for it, and the notice in the program says it is there.
7. Signed out, download all eleven files, verify the feed with the Player's
   trusted public keys, verify installer/hash/signatures, then test
   **Help > Check for a new Goldwing** in the installed previous version.
   Verify the offered version, prompted install and restart. Never replace
   an existing release's installer bytes under the same version URL.
   `release_feed.py check` also wants the installer's `.sig`, which stays at
   home: copy that file into the folder first, or a good release looks bad. On a
   Mac that has never seen the build, open each disk image, drag the app to
   Applications and play a disc. On Linux, allow the AppImage to run, open it
   with a double click and play a disc.

The installer URL, version and lowercase post-signing hash must change
together anywhere the website exposes download metadata, and only after the
release is public: before that the address is dead. Installed Players
read the latest signed feed, so their update channel does not need a website
redeploy for every release.

## The Mac apps

On a Mac, with Python 3.12 from python.org in `.venv` and
`.venv-x86_64` (see [BUILDING.md](BUILDING.md)). If VLC has a new version, run
`.venv/bin/python tools/fetch_vlc.py --force` first, once with `--arch arm64`
and once with `--arch x86_64`. Then:

```bash
.venv/bin/python tools/build_mac.py --clean &&
arch -x86_64 .venv-x86_64/bin/python tools/build_mac.py --clean &&
.venv/bin/python -m pytest tests/unit -q &&
.venv/bin/python tools/sign_mac.py --arch arm64 --yes
```

Once the first signing has started, start the other in a second Terminal
window. The two do not wait for each other:

```bash
.venv/bin/python tools/sign_mac.py --arch x86_64 --yes
```

`sign_mac.py` needs the company's Developer ID Application certificate and a
`notarytool` keychain profile. The top of the file says how to make each one,
once per Mac. Azure signs the Windows installer only. The tool signs a copy
and starts it once, so a window opens for a moment and closes again. A signed
app lives under stricter rules than the build did, and only a start shows
whether it can. Then the tool refuses any other signer, waits for Apple to
check the app and the disk image, fastens Apple's answer to both, and writes
the `.sha256`. A disk image reaches
`dist/release` only when all of that is done. Apple mostly answers in minutes,
but a first app can take many hours. If the tool stops waiting, it says how to
run the same line again. With `--carry-on`, an app that Apple already has is
not signed or sent again. A disk image may be.

Commit nothing until both signing lines have started: the tool refuses an app
that was built from another commit. Each ends by naming the commit its app was
built from. Put the release tag on that commit.

The update feed names the Windows installer. A Mac reads the version from the
same feed and opens the release page, and so does Linux. Publish all three
systems under one version.

## The AppImage for Linux

On 64-bit Linux, from a clone with the release commit checked out:

```bash
sudo tools/linux/build_app.sh WORK DOWNLOADS
```

[tools/linux/README.md](tools/linux/README.md) says what has to be in `DOWNLOADS`:
the engine and its source are among it, and both have to be of the engine that
`tools/fetch_vlc.py` names. The script prints the commit it builds. The tag goes on
that commit.

Three files come out in `WORK/out`: the AppImage, its `.sha256` and the source
archive. The AppImage is not signed: nothing on Linux would check it. A person can
check the `.sha256`, and anybody can build the same file again, because two builds
of one commit come out the same. Then, with the finished file:

```bash
export GOLDWING_APPIMAGE=WORK/out/GoldwingMediaPlayer-X.Y.Z-Linux-x86_64.AppImage
python -m pytest tests/unit/test_linux_package.py
xvfb-run -a python -m pytest tests/integration/test_linux_package.py
```

Look at the program on a desktop as well: Home, a film, a DVD menu and a Blu-ray
menu, once in a session with X11 and once in one with Wayland. Copy the three files
into `dist/release` and compare the hash there.

## Fresh repository and automation

The initial public repository must be a fresh source snapshot. Do not make
private development history public. Preserve the old repository as a private
archive, including its old pull-request references and Actions history.

**Build on Tag and Release on Tag are disabled in this launch snapshot.**
Keep them disabled in GitHub too until the fresh repository has its matching
Azure federated identity, protected `release` environment/reviewer, tag rules
and branch protection. Once those are independently verified, reviewed
workflow changes can enable routine signed builds. A successful workflow
creates a draft; publication remains a deliberate release action.

Changing repository visibility or publishing the first release requires
specific publication authority. Signing an installer is not publication.
