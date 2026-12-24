"""Fetch the pinned VLC runtime into ``vendor/vlc``.

The Player links libvlc at run time. We do not commit 80 MB of VideoLAN's
binaries; we pin the version and the SHA-256 here and let this script put
them in place. Run it once after cloning::

    python tools/fetch_vlc.py

The layout it produces is the one ``wti_player.engine.libvlc_loader``
looks for first::

    vendor/vlc/libvlc.dll
    vendor/vlc/libvlccore.dll
    vendor/vlc/plugins/...

On a Mac the archive is VideoLAN's disk image, there is one for each kind of
processor, and each goes in a folder of its own::

    vendor/vlc-macos-arm64/lib/libvlc.dylib
    vendor/vlc-macos-arm64/lib/libvlccore.dylib
    vendor/vlc-macos-arm64/plugins/...

VideoLAN makes no build for Linux. The engine there is VideoLAN's own source,
built by ``tools/linux/build_engine.sh``, and comes as one archive::

    vendor/vlc-linux-x86_64/lib/libvlc.so.5
    vendor/vlc-linux-x86_64/lib/libvlccore.so.9
    vendor/vlc-linux-x86_64/lib/vlc/plugins/...

Options:
  --zip PATH   use an already-downloaded archive instead of the network
  --force      re-extract even if vendor/vlc already looks complete
  --arch NAME  Mac only: arm64 or x86_64, instead of this machine's own
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import plistlib
import shutil
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

VLC_VERSION = "3.0.24"
VLC_ARCHIVE = f"vlc-{VLC_VERSION}-win64.zip"
VLC_URL = f"https://get.videolan.org/vlc/{VLC_VERSION}/win64/{VLC_ARCHIVE}"
VLC_SHA256 = "fcf30850371ad10c9373cc4f0f4501e7dee49e3e9ae9f20c72fb2661a1ca6323"

REPO = Path(__file__).resolve().parent.parent
VENDOR = REPO / "vendor"
TARGET = VENDOR / "vlc"
CACHE = VENDOR / "_cache"

#: What "already installed" means. Checked before and after extraction.
REQUIRED = ("libvlc.dll", "libvlccore.dll", "plugins")


@dataclass(frozen=True)
class MacBuild:
    """One of VideoLAN's Mac disk images, pinned the way the Windows zip is."""

    archive: str
    sha256: str

    @property
    def url(self) -> str:
        return f"https://get.videolan.org/vlc/{VLC_VERSION}/macosx/{self.archive}"


#: By the name ``platform.machine`` gives the processor.
MAC_BUILDS = {
    "arm64": MacBuild(
        f"vlc-{VLC_VERSION}-arm64.dmg",
        "64a89d93cdd30b0e97131743e246373db82d6826ea882d265d46d74b136da2b7",
    ),
    "x86_64": MacBuild(
        f"vlc-{VLC_VERSION}-intel64.dmg",
        "1ef6c903e2dc026d4e58ddf7b2a9ed0eb6f8caf80a9a9f46f96490340b962707",
    ),
}
#: The reader of Blu-rays in these ends the program too, on Play after a pause:
#: see ``mend_the_blu_ray_reader``. Mended by ``mac_mend_the_blu_ray_reader``.
MAC_BLU_RAY_READER = "plugins/liblibbluray_plugin.dylib"


@dataclass(frozen=True)
class MacReader:
    """What is changed in one of the two, and the file it is known to be right for."""

    as_it_came: str
    #: The beginning of ``bd_set_rate``, from "is a title open?" on. Once in the file.
    beginning: bytes
    #: Where in it the choice is made between a pause and Play.
    at: int
    #: What makes the choice, and the same jump made every time.
    choice: bytes
    always: bytes


MAC_READERS = {
    "arm64": MacReader(
        "e957ad2014f353dc22d06267bc8ee870abaaab67c36421b6122161367452eb6b",
        bytes.fromhex("687a40f9" "680700b4" "b4010034" "688640f9" "08114139"),
        8, bytes.fromhex("b4010034"), bytes.fromhex("0d000014"),
    ),
    "x86_64": MacReader(
        "3ef2f6062ac4298700ece128e65ce29c28f14f719c352e4646f5cb5ec701ba6b",
        bytes.fromhex("4883bbf000000000" "0f84a3000000" "4585f6" "7423" "488b8308010000" "4531ff" "80784400"),
        17, bytes.fromhex("7423"), bytes.fromhex("eb23"),
    ),
}
#: The SHA-256 of each file once it is mended, by the name of the processor. No
#: app is built with another one.
MAC_READER_MENDED: dict[str, str] = {
    "arm64": "62a013497d856402e2acfb03009c6627ccf6e01f460e7a46620646170a62d4dc",
    "x86_64": "67d5c09555ccb18ebf5e9e24ee83d7d79c6d155ee1860667c5b9c68db17b0255",
}
MAC_REQUIRED = ("lib/libvlc.dylib", "lib/libvlccore.dylib", "plugins")

#: Never copied off a Mac disk image. The first two have libdvdcss compiled
#: into them, which is the whole reason this list exists. The third is
#: VideoLAN's own window and menus, which nothing here would ever open.
MAC_LEFT_OUT = (
    "libdvdread_plugin.dylib",
    "libdvdnav_plugin.dylib",
    "libmacosx_plugin.dylib",
)

#: Not copied either. ``hds`` knows a streaming manifest by what is in the
#: file, before any reader is chosen, and fetches what the manifest names, so a
#: ``01.wav`` on a disc could reach out. The other three do the fetching.
MAC_REACH_OUT = (
    "libhds_plugin.dylib",
    "libadaptive_plugin.dylib",
    "libhttp_plugin.dylib",
    "libhttps_plugin.dylib",
)
#: The same four in a Windows runtime.
REACH_OUT = tuple(name.replace(".dylib", ".dll") for name in MAC_REACH_OUT)


#: Goldwing's own engine for Linux. It has its own version, because it is built
#: here and not fetched from VideoLAN.
LINUX_VLC_VERSION = "3.0.24"
LINUX_NAME = f"goldwing-engine-{LINUX_VLC_VERSION}-linux-x86_64"
LINUX_ARCHIVE = f"{LINUX_NAME}.tar.xz"
#: Empty until the archive has a place to be fetched from. ``--zip`` gives the file.
LINUX_URL = ""
LINUX_SHA256 = "c7e730d00f7719fb752d7fdc1ac1d91e8cd188d0bb6986ddcc5e6772fe63568b"
LINUX_REQUIRED = ("lib/libvlc.so.5", "lib/libvlccore.so.9", "lib/vlc/plugins")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_installed(target: Path = TARGET) -> bool:
    return all((target / name).exists() for name in REQUIRED)


def download(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {VLC_URL}")
    with urllib.request.urlopen(VLC_URL, timeout=120) as response:
        with dest.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    return dest


def verify(archive: Path) -> None:
    actual = _sha256(archive)
    if actual != VLC_SHA256:
        raise SystemExit(
            f"checksum mismatch for {archive.name}\n  expected {VLC_SHA256}\n  got      {actual}"
        )
    print(f"sha256 ok  {actual}")


def extract(archive: Path, target: Path) -> None:
    """Unpack ``vlc-<version>/`` from the archive straight into ``target``."""
    prefix = f"vlc-{VLC_VERSION}/"
    if target.exists():
        shutil.rmtree(target)
    with tempfile.TemporaryDirectory(dir=str(target.parent)) as staging_name:
        staging = Path(staging_name)
        with zipfile.ZipFile(archive) as zf:
            members = [m for m in zf.namelist() if m.startswith(prefix)]
            if not members:
                raise SystemExit(f"{archive.name} does not contain {prefix}")
            zf.extractall(staging, members)
        (staging / f"vlc-{VLC_VERSION}").rename(target)
    removed = strip_descrambler(target)
    print(f"extracted -> {target}")
    if removed:
        print("  left out: " + ", ".join(removed))
    if mend_the_blu_ray_reader(target):
        print("  mended: Play after a pause at the end of a Blu-ray")


def strip_descrambler(target: Path) -> list[str]:
    """Delete VideoLAN's DVD plugins from the vendored runtime.

    They have libdvdcss compiled into them. The build already refuses to
    package them, so a shipped Player has never had one — but a source
    checkout did, which meant a developer's Player could descramble a
    commercial DVD and a customer's could not.

    Two things wrong with that. It is a difference between what we test and
    what we ship, in exactly the place where being wrong is expensive. And a
    working copy of this repository should not contain a lock-breaker at all,
    which is a simpler thing to be able to say.

    The plugins that reach out go for the same reason: the build leaves them
    behind, and with ``hds`` in the checkout a file on a disc can still fetch.
    """
    removed: list[str] = []
    plugins = target / "plugins"
    if not plugins.is_dir():
        return removed
    for name in ("libdvdread_plugin.dll", "libdvdnav_plugin.dll", *REACH_OUT):
        for found in plugins.rglob(name):
            try:
                found.unlink()
                removed.append(name)
            except OSError as error:
                print(f"  could not remove {found}: {error}")
    return removed


#: The reader of Blu-rays, as VideoLAN's zip has it and as we leave it.
BLU_RAY_READER = "plugins/access/liblibbluray_plugin.dll"
READER_AS_IT_CAME = "5b4f74483e1cf4329ae2a5ad9a3ddb771306fc42c984a3e50e7f3e3dda4a448a"
READER_MENDED = "4041fcab7a162a239f54b109286bcaaa647771b91fb31a0d47ce188c66b7b42c"

#: The beginning of ``bd_set_rate``, from "is a title open?" on. The two bytes
#: that go are a jump, taken when a film goes on after a pause.
_SET_RATE = bytes.fromhex(
    "4883bbf000000000" "0f84a7000000" "85f6" "0fb683c6190000" "7527" "3c0a" "bf08000000" "7634"
)
_THE_JUMP = _SET_RATE.index(b"\x75\x27")


def mend_the_blu_ray_reader(target: Path) -> bool:
    """Change two bytes of libbluray, so that Play after a pause cannot end the program.

    libbluray 1.4.1, which VLC 3.0.24 has, looks at the film's current piece
    when a paused film goes on. Once the last piece has been read there is
    none, it looks at address nought, and the program is gone. libvlc reads
    ahead of the picture, by up to ten seconds from a folder on a fast disk. So
    that is every pause near the end of a film, and any pause in a short one.
    Nobody outside libbluray can see how far it has read. 1.4.0 did not look,
    and on 23 December 2026 its makers had not mended it either.

    What it looks for is a rule libvlc never asks it to keep. Without the jump
    it takes the way it takes for a pause, and does what 1.4.0 did. The
    signature of VideoLAN goes from this one file, because it is no longer
    VideoLAN's file. The notice says all that. True if the file was changed.
    """
    path = target / BLU_RAY_READER
    if _sha256(path) == READER_MENDED:
        return False
    inside = bytearray(path.read_bytes())
    at = inside.find(_SET_RATE)
    if _sha256(path) != READER_AS_IT_CAME or at < 0 or inside.count(_SET_RATE) != 1:
        raise SystemExit(
            f"{path.name} is not the one we know how to mend. See mend_the_blu_ray_reader: "
            "find out first whether this libbluray still needs it."
        )
    inside[at + _THE_JUMP:at + _THE_JUMP + 2] = b"\x90\x90"
    path.write_bytes(_unsigned(inside))
    if _sha256(path) != READER_MENDED:
        raise SystemExit(f"{path.name} did not come out as it should have")
    return True


def _unsigned(program: bytearray) -> bytes:
    """A 64-bit Windows program file without its signature, and with its checksum right again."""
    header = struct.unpack_from("<I", program, 0x3C)[0] + 24
    signature = header + 112 + 4 * 8  # the fifth of the tables the header ends with
    at, size = struct.unpack_from("<II", program, signature)
    if at + size != len(program):
        raise SystemExit("The signature is not at the end of the file, so it cannot be taken off")
    del program[at:]
    struct.pack_into("<II", program, signature, 0, 0)
    struct.pack_into("<I", program, header + 64, 0)
    total = sum(struct.unpack(f"<{(len(program) + 1) // 2}H", program + b"\0" * (len(program) % 2)))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    struct.pack_into("<I", program, header + 64, total + len(program))
    return bytes(program)


# -- the Mac ----------------------------------------------------------------


def mac_target(machine: str) -> Path:
    return VENDOR / f"vlc-macos-{machine}"


def mac_is_installed(target: Path) -> bool:
    return all((target / name).exists() for name in MAC_REQUIRED)


#: The certificates macOS keeps in a file, for programs that cannot ask the keychain.
MAC_CERTIFICATES = "/etc/ssl/cert.pem"


def _mac_tls() -> ssl.SSLContext | None:
    """Certificates for a Python that came with none.

    The Python from python.org does not read the Mac's own certificates.
    ``certifi`` is used when it is there, and the list macOS keeps for programs
    like this one when it is not. Checking is never turned off: with neither,
    the download fails and says so.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context(cafile=MAC_CERTIFICATES) if Path(MAC_CERTIFICATES).is_file() else None
    return ssl.create_default_context(cafile=certifi.where())


def mac_download(build: MacBuild, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {build.url}")
    partial = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(build.url, timeout=120, context=_mac_tls()) as response:
        with partial.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    partial.replace(dest)
    return dest


def mac_verify(build: MacBuild, archive: Path) -> None:
    actual = _sha256(archive)
    if actual != build.sha256:
        raise SystemExit(
            f"checksum mismatch for {archive.name}\n  expected {build.sha256}\n  got      {actual}"
        )
    print(f"sha256 ok  {actual}")


def mac_wanted(name: str) -> bool:
    """Is this file of VideoLAN's one we keep? Asked of every name copied."""
    lowered = name.lower()
    if lowered in MAC_LEFT_OUT or lowered in MAC_REACH_OUT or lowered.startswith("libdvdcss"):
        return False
    # The cache describes plugins we are about to leave behind. It is made
    # again from what is really there, by mac_write_cache.
    return lowered != "plugins.dat"


def mac_copy_runtime(app: Path, target: Path) -> list[str]:
    """``VLC.app``'s libraries and plugins into ``target``, less the ones refused."""
    inside = app / "Contents" / "MacOS"
    if not mac_is_installed(inside):
        raise SystemExit(f"{app} is not a VLC this script knows how to take apart")
    left_out: list[str] = []

    def ignore(_folder: str, names: list[str]) -> list[str]:
        refused = [name for name in names if not mac_wanted(name)]
        left_out.extend(name for name in refused if name != "plugins.dat")
        return refused

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(target.parent)) as staging_name:
        staging = Path(staging_name) / "vlc"
        for part in ("lib", "plugins"):
            shutil.copytree(inside / part, staging / part, symlinks=True, ignore=ignore)
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
    return sorted(left_out)


def mac_extract(archive: Path, target: Path, machine: str) -> None:
    """Open the disk image read-only, copy out what we want, and close it."""
    with tempfile.TemporaryDirectory() as mount_name:
        mount = Path(mount_name) / "vlc"
        mount.mkdir()
        attached = subprocess.run(
            ["hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-plist",
             "-mountpoint", str(mount), str(archive)],
            capture_output=True, check=False,
        )
        if attached.returncode != 0:
            raise SystemExit(f"could not open {archive.name}: {attached.stderr.decode(errors='replace')}")
        plistlib.loads(attached.stdout)
        try:
            left_out = mac_copy_runtime(mount / "VLC.app", target)
        finally:
            subprocess.run(["hdiutil", "detach", "-force", str(mount)], capture_output=True, check=False)
    print(f"extracted -> {target}")
    print("  left out: " + ", ".join(left_out))
    # Before libvlc writes its list: that holds the time and size of each plugin.
    try:
        mended = mac_mend_the_blu_ray_reader(target, machine)
    except BaseException:
        # What is left here would count as installed the next time.
        shutil.rmtree(target)
        raise
    if mended:
        print("  mended: Play after a pause at the end of a Blu-ray")


def mac_mend_the_blu_ray_reader(target: Path, machine: str) -> bool:
    """What ``mend_the_blu_ray_reader`` does on Windows, in the Mac's file.

    One jump, taken for a pause and not for Play, is taken for both. Then Play
    does not look at the film's current piece, which is not there any more once
    the last one has been read. An Apple chip runs only code whose seal is
    right, and VideoLAN's is not after this. So the file gets one that names
    nobody, as every file has that a build changes. True if it was changed.
    """
    path, known = target / MAC_BLU_RAY_READER, MAC_READERS[machine]
    if _sha256(path) == MAC_READER_MENDED[machine]:
        return False
    inside = bytearray(path.read_bytes())
    at = inside.find(known.beginning) + known.at
    if (
        _sha256(path) != known.as_it_came
        or inside.count(known.beginning) != 1
        or inside[at:at + len(known.choice)] != known.choice
    ):
        raise SystemExit(
            f"{path.name} is not the one we know how to mend. See mend_the_blu_ray_reader: "
            "find out first whether this libbluray still needs it."
        )
    inside[at:at + len(known.always)] = known.always
    path.write_bytes(inside)
    # The name is given, because codesign makes one up for a file sealed by nobody.
    sealed = subprocess.run(
        ["codesign", "--force", "--sign", "-", "--identifier", path.stem, str(path)],
        check=False, capture_output=True, text=True,
    )
    if sealed.returncode != 0:
        raise SystemExit(f"codesign would not seal {path.name}: {sealed.stderr.strip()}")
    came_out = _sha256(path)
    if came_out != MAC_READER_MENDED[machine]:
        raise SystemExit(
            f"{path.name} for {machine} did not come out as it should have, but as {came_out}. A newer "
            "macOS may write another seal. If that is all, put this number in MAC_READER_MENDED, fetch "
            "again, and run tests/integration/test_blu_ray_end.py before anything is built."
        )
    return True


def mac_write_cache(target: Path, machine: str) -> bool:
    """Have libvlc write its list of plugins, so starting takes no scan.

    Run in a Python of the same kind as the runtime. When this one cannot be
    (an Intel runtime on a Python with no Intel half) the cache is left out:
    libvlc then looks at every plugin each time it starts, which is slower
    and otherwise the same.
    """
    script = (
        "import ctypes, sys\n"
        "ctypes.CDLL(sys.argv[1] + '/lib/libvlccore.dylib')\n"
        "vlc = ctypes.CDLL(sys.argv[1] + '/lib/libvlc.dylib')\n"
        "vlc.libvlc_new.restype = ctypes.c_void_p\n"
        "vlc.libvlc_new.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]\n"
        "args = (ctypes.c_char_p * 3)(b'--intf=dummy', b'--quiet', b'--reset-plugins-cache')\n"
        "sys.exit(0 if vlc.libvlc_new(3, args) else 1)\n"
    )
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("VLC_", "DYLD_"))}
    environment["VLC_PLUGIN_PATH"] = str(target / "plugins")
    try:
        subprocess.run(
            ["arch", f"-{machine}", sys.executable, "-I", "-c", script, str(target)],
            env=environment, capture_output=True, check=False, timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return (target / "plugins" / "plugins.dat").is_file()


def mac_main(args: argparse.Namespace) -> int:
    machine = args.arch or platform.machine()
    build = MAC_BUILDS[machine]
    target = mac_target(machine)
    if mac_is_installed(target) and not args.force:
        print(f"{target.name} already has VLC (use --force to replace it): {target}")
        return 0
    archive = args.zip or (CACHE / build.archive)
    if not archive.exists():
        mac_download(build, archive)
    mac_verify(build, archive)
    mac_extract(archive, target, machine)
    if not mac_is_installed(target):
        missing = [n for n in MAC_REQUIRED if not (target / n).exists()]
        raise SystemExit(f"extraction incomplete, missing: {', '.join(missing)}")
    if mac_write_cache(target, machine):
        print("  plugin list written")
    else:
        print("  no plugin list written; the first start of each run is slower")
    (VENDOR / f"VLC-VERSION-macos-{machine}.txt").write_text(
        f"{VLC_VERSION}\n{build.sha256}\n", encoding="utf-8"
    )
    print(f"VLC {VLC_VERSION} for {machine} ready at {target}")
    return 0


# -- Linux --------------------------------------------------------------------


def linux_target() -> Path:
    return VENDOR / "vlc-linux-x86_64"


def linux_is_installed(target: Path) -> bool:
    return all((target / name).exists() for name in LINUX_REQUIRED)


def linux_download(dest: Path) -> Path:
    if not LINUX_URL:
        raise SystemExit(
            f"{LINUX_ARCHIVE} has no address yet.\n"
            f"  Give the file:  python tools/fetch_vlc.py --zip {LINUX_ARCHIVE}\n"
            "  Or build it:    tools/linux/build_engine.sh"
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {LINUX_URL}")
    partial = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(LINUX_URL, timeout=120) as response:
        with partial.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    partial.replace(dest)
    return dest


def linux_verify(archive: Path) -> None:
    actual = _sha256(archive)
    if actual != LINUX_SHA256:
        raise SystemExit(
            f"checksum mismatch for {archive.name}\n  expected {LINUX_SHA256}\n  got      {actual}"
        )
    print(f"sha256 ok  {actual}")


def linux_extract(archive: Path, target: Path) -> None:
    """The engine and the papers that go with it. The times of the files are kept.

    libvlc's list of plugins holds the time of each one, and a plugin with
    another time is opened again at every start.
    """
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from wti_player.engine.libvlc_loader import opens_locks_on_linux

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(target.parent)) as staging_name:
        staging = Path(staging_name)
        with tarfile.open(archive) as tar:
            tar.extractall(staging, filter="data")
        engine = staging / LINUX_NAME / "vlc"
        if not linux_is_installed(engine):
            raise SystemExit(f"{archive.name} is not an engine this script knows")
        refused = [path.name for path in engine.rglob("*") if opens_locks_on_linux(path.name.lower())]
        if refused:
            raise SystemExit(f"{archive.name} has what opens locked discs: {', '.join(refused)}")
        papers = staging / LINUX_NAME / "doc"
        if papers.is_dir():
            papers.rename(engine / "doc")
        if target.exists():
            shutil.rmtree(target)
        engine.rename(target)
    print(f"extracted -> {target}")


def linux_main(args: argparse.Namespace) -> int:
    if platform.machine() != "x86_64":
        raise SystemExit(f"There is no Linux engine for this processor ({platform.machine()}).")
    target = linux_target()
    if linux_is_installed(target) and not args.force:
        print(f"{target.name} already has VLC (use --force to replace it): {target}")
        return 0
    archive = args.zip or (CACHE / LINUX_ARCHIVE)
    if not archive.exists():
        linux_download(archive)
    linux_verify(archive)
    linux_extract(archive, target)
    (VENDOR / "VLC-VERSION-linux-x86_64.txt").write_text(
        f"{LINUX_VLC_VERSION}\n{LINUX_SHA256}\n", encoding="utf-8"
    )
    print(f"VLC {LINUX_VLC_VERSION} for Linux ready at {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, help="use this archive instead of downloading")
    parser.add_argument("--force", action="store_true", help="re-extract even if present")
    if sys.platform == "darwin":
        parser.add_argument("--arch", choices=sorted(MAC_BUILDS), help="which Mac to fetch for")
    args = parser.parse_args(argv)
    if sys.platform == "darwin":
        return mac_main(args)
    if sys.platform.startswith("linux"):
        return linux_main(args)

    if is_installed() and not args.force:
        print(f"vendor/vlc already has VLC (use --force to replace it): {TARGET}")
        return 0

    archive = args.zip or (CACHE / VLC_ARCHIVE)
    if not archive.exists():
        download(archive)
    verify(archive)
    VENDOR.mkdir(parents=True, exist_ok=True)
    extract(archive, TARGET)

    if not is_installed():
        missing = [n for n in REQUIRED if not (TARGET / n).exists()]
        raise SystemExit(f"extraction incomplete, missing: {', '.join(missing)}")
    (VENDOR / "VLC-VERSION.txt").write_text(f"{VLC_VERSION}\n{VLC_SHA256}\n", encoding="utf-8")
    print(f"VLC {VLC_VERSION} ready at {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
