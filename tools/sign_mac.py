"""Sign ``Goldwing.app`` for the public, have Apple check it, and pack it.

    python tools/sign_mac.py                   # say what would happen; touch nothing
    python tools/sign_mac.py --yes             # sign, have Apple check it, pack it
    python tools/sign_mac.py --yes --carry-on  # wait again for Apple, with nothing signed twice
    python tools/sign_mac.py --rehearse NAME   # sign a copy with another certificate, for this desk

The Mac's half of ``publish.py``. A person runs this, and no build script does.
Azure signs the Windows installer. A Mac trusts only a certificate from Apple,
so this one needs, once per Mac:

1. a **Developer ID Application** certificate for We the Indies, LLC. In Xcode:
   Settings, Accounts, the company, Manage Certificates, the plus button.
2. a way to hand Apple the finished app::

       xcrun notarytool store-credentials goldwing-notary --team-id XDQN8ZKK9U

   which asks for an Apple Account and an app-specific password, and keeps
   both in the keychain. Neither is ever written here.

What happens, in order, stopping at the first thing that is not true:

1. the app in ``dist/mac-<processor>`` is this version, built from this commit
   to be handed out, passed every check of the build, and carries nothing that
   opens a locked disc;
2. a copy is signed from the inside out, each part with the same certificate,
   and started once: its window opens for a moment and closes again;
3. the signature is read back: anybody but We the Indies is a refusal;
4. Apple checks the app, and its answer is fastened to the app, so a Mac with
   no internet can open Goldwing the first time;
5. the app goes in a disk image, which is signed and checked the same way;
6. only then does the image get its public name in ``dist/release``, with
   ``<image>.sha256`` beside it. Until then all of it is in
   ``dist/release/signed-<processor>``.

Apple mostly answers in minutes, but a first app can take many hours. The
number Apple gives each file is kept, so ``--carry-on`` goes on from there.

Nothing here publishes anything.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

import build_exe  # noqa: E402
import build_mac  # noqa: E402
import fetch_vlc  # noqa: E402
import licence_notice  # noqa: E402
import mac_import_proof  # noqa: E402
import mac_parts  # noqa: E402
import publish  # noqa: E402

from wti_player.version import APP_NAME, SHORT_NAME, VERSION  # noqa: E402

#: Not secrets: both are written in every app the company signs.
TEAM = "XDQN8ZKK9U"
IDENTITY = f"Developer ID Application: We the Indies, LLC ({TEAM})"
#: The name the keychain keeps the way to Apple under.
NOTARY_PROFILE = "goldwing-notary"

#: How long to wait for Apple in one go, in notarytool's own words.
PATIENCE = "2h"

#: What each kind of Mac is called by the people who own one.
MAC_NAMES = {"arm64": "Apple-silicon", "x86_64": "Intel"}

#: What each app asks macOS to allow, beyond the ordinary.
#: Python and PyObjC make small pieces of code in memory while they start. On an
#: Intel Mac the strict rules of a signed app forbid that, and without this one
#: right the app tries for ever and never shows a window. Apple accepts such an
#: app all the same, because Apple does not start it.
ENTITLEMENTS: dict[str, dict[str, bool]] = {
    "arm64": {},
    "x86_64": {"com.apple.security.cs.allow-unsigned-executable-memory": True},
}

#: How many seconds a signed app may take to its first window. The first start
#: is the slow one, most of all an Intel app's on Apple silicon.
START_PATIENCE = 300
QUIT_PATIENCE = 60

#: The first bytes of a Mac program or library.
_MACH_O = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


class NotReady(Exception):
    """Something about the app is wrong; nothing was signed for the public."""


def release_name(machine: str) -> str:
    return f"{publish.slug(APP_NAME)}-{VERSION}-Mac-{MAC_NAMES[machine]}.dmg"


def is_program(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as handle:
        return handle.read(4) in _MACH_O


def parts(app: Path) -> list[Path]:
    """Everything to sign before the app itself: files first, then the frameworks around them."""
    main = app / "Contents" / "MacOS" / SHORT_NAME
    programs = sorted(path for path in app.rglob("*") if path != main and is_program(path))
    frameworks = [path for path in app.rglob("*.framework") if path.is_dir() and not path.is_symlink()]
    return programs + sorted(frameworks, key=lambda path: len(path.parts), reverse=True)


def refuse_the_wrong_app(app: Path, machine: str) -> None:
    if not app.is_dir():
        raise NotReady(f"There is no app at {app}. Run tools/build_mac.py first.")
    told = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    if told.get("CFBundleShortVersionString") != VERSION:
        raise NotReady(f"The app is {told.get('CFBundleShortVersionString')}, and this is {VERSION}. Build it again.")
    needs, oldest = told.get("LSMinimumSystemVersion"), build_mac.OLDEST_MACOS[machine]
    if needs and needs != oldest:
        raise NotReady(f"The app needs macOS {needs}, and it is handed out for {oldest}. pyproject.toml names the right Qt.")
    old = sorted(path.name for path in app.rglob("lib*.1*.dylib") if re.match(r"lib(ssl|crypto)\.1", path.name))
    if old:
        raise NotReady(f"This is a test build: it carries {', '.join(old)}, which cannot be handed out with the GPL.")
    build_mac.refuse_a_descrambler(app)


def licences_in(app: Path) -> Path:
    return app / "Contents" / "Resources" / build_exe.LICENCE_DEST


def stamp_of(app: Path) -> str:
    """The commit and the day the app was built from, out of the app itself."""
    told: dict[str, str] = {}
    code = mac_import_proof.python_modules(app).extract("wti_player._build_stamp")
    if code is not None:
        exec(code, told)
    return told.get("BUILD_STAMP", "unknown")


def refuse_an_unfinished_app(app: Path, *, carry_on: bool = False) -> None:
    """The build's own checks, made again. Signing would hide that one had failed.

    Going on with an app signed earlier, the commit here may be a later one:
    Apple can take hours, and work goes on.
    """
    told = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    if not told.get("LSMinimumSystemVersion"):
        raise NotReady("The app does not say which macOS it needs, so its build stopped halfway. Build it again.")
    run(["codesign", "--verify", "--deep", "--strict", str(app)])
    carried, wrong = mac_parts.look_through(app)
    wrong = wrong + mac_parts.texts_missing(licences_in(app), carried | set(mac_parts.ALWAYS))
    if (licences_in(app) / build_mac.NOTICE).read_text(encoding="utf-8") != licence_notice.notice(app):
        wrong = [*wrong, "the notice does not match what is in the app"]
    here, built = build_mac.stamp().split()[0], stamp_of(app).split()[0]
    if wrong:
        other = f"\nThe app was built from {built}, and this is {here}." if built != here else ""
        raise NotReady("The licences are not all accounted for:\n  " + "\n  ".join(wrong) + other)
    if not re.fullmatch(r"[0-9a-f]+", built):
        raise NotReady(f"The app was built from {built}, which is no commit. Commit, then build it again.")
    if here.endswith("+") and not carry_on:
        back = "" if built == here[:-1] else f" and run git checkout {built}"
        raise NotReady(
            "There are changes here that are in no commit. To sign the app as it is, put them away "
            f"with git stash -u{back} first. To sign what is here, commit, then build it again."
        )
    if built != here and not carry_on:
        raise NotReady(
            f"The app was built from {built}, and this is {here}. To sign the app as it is, "
            f"run git checkout {built} first, and git switch - to come back. "
            "To sign what is here, build it again."
        )


def sign_command(identity: str, paths: list[Path], *, public: bool, entitlements: Path | None = None) -> list[str]:
    """The codesign line, as a list, so a test can read it without running it."""
    command = ["codesign", "--force", "--sign", identity, "--options", "runtime"]
    command.append("--timestamp" if public else "--timestamp=none")
    if entitlements is not None:
        command += ["--entitlements", str(entitlements)]
    return command + [str(path) for path in paths]


def run(command: list[str], *, seconds: int = 900) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise NotReady(f"{' '.join(command[:3])} gave no answer in {seconds // 60} minutes.") from None
    if done.returncode != 0:
        raise NotReady(f"{' '.join(command[:3])} failed:\n{(done.stdout + done.stderr)[-3000:]}")
    return done.stdout + done.stderr


def sign_app(app: Path, identity: str, machine: str, *, public: bool) -> None:
    """From the inside out: a part changed after the thing around it was signed breaks the seal."""
    inside = parts(app)
    # In handfuls, so one slow answer from Apple's clock does not lose the lot.
    for start in range(0, len(inside), 40):
        run(sign_command(identity, inside[start : start + 40], public=public))
    # Signing changed the size and date of every plugin, and libvlc's list has
    # both in it. An old list would mean a slow start, every time.
    runtime = app / "Contents" / "Resources" / "vlc"
    # The old one goes first: left there, it would pass for a new one.
    (runtime / "plugins" / "plugins.dat").unlink(missing_ok=True)
    if not fetch_vlc.mac_write_cache(runtime, machine):
        raise NotReady("The engine would not start on the signed plugins.")
    with tempfile.TemporaryDirectory(prefix="goldwing-sign-") as folder:
        asked = None
        if ENTITLEMENTS[machine]:
            asked = Path(folder) / "entitlements.plist"
            asked.write_bytes(plistlib.dumps(ENTITLEMENTS[machine]))
        run(sign_command(identity, [app], public=public, entitlements=asked))
    run(["codesign", "--verify", "--deep", "--strict", str(app)])
    refuse_an_app_that_does_not_start(app, machine)


def refuse_an_app_that_does_not_start(app: Path, machine: str) -> None:
    """Start the signed copy once, see its window through, and ask it to quit.

    The strict rules bite only while an app runs. No signature shows that, and
    Apple's check does not either.
    """
    from AppKit import NSRunningApplication
    from Foundation import NSDate, NSRunLoop

    def look() -> object:
        """What macOS knows of the app. That moves on only while this loop turns."""
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.5))
        return NSRunningApplication.runningApplicationWithProcessIdentifier_(program.pid)

    with tempfile.TemporaryDirectory(prefix="goldwing-start-", ignore_cleanup_errors=True) as home:
        program = subprocess.Popen(
            ["arch", f"-{machine}", str(app / "Contents" / "MacOS" / SHORT_NAME), "--no-auto-play"],
            # The second name is the one macOS itself goes by. With it macOS finds no crash of an
            # earlier copy, and asks nothing about one: nobody is here to answer. Goldwing's own
            # settings stay this person's in spite of both, and are read and saved as always.
            env={**os.environ, "HOME": home, "CFFIXED_USER_HOME": home},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            until = time.monotonic() + START_PATIENCE
            while time.monotonic() < until:
                there = look()
                if program.poll() is not None:
                    raise NotReady(f"The signed app ended by itself while it started, with {program.returncode}.")
                if there is not None and there.isFinishedLaunching():
                    break
            else:
                raise NotReady(f"The signed app did not start in {START_PATIENCE // 60} minutes. Nothing went to Apple.")
            # Asked more than once: a question on the screen swallows what comes while it is there.
            until, asked = time.monotonic() + QUIT_PATIENCE, False
            while (ended := program.poll()) is None and time.monotonic() < until:
                if (there := look()) is not None:
                    there.terminate()
                    asked = True
            if ended is None:
                raise NotReady(
                    "The signed app started, and then did not quit when it was asked to. Nothing went to Apple. "
                    "Run this again and watch the screen: if macOS asks something about Goldwing, answer it "
                    "while the question is there."
                )
            if ended or not asked:
                raise NotReady(f"The signed app started, and then ended with {ended}.")
        finally:
            if program.poll() is None:
                program.kill()
                program.wait()


def signer_of(told: str) -> tuple[str | None, str | None]:
    """Who signed, and which team, from ``codesign -dvv``. The first Authority is the signer."""
    name = re.search(r"^Authority=(.+)$", told, re.MULTILINE)
    team = re.search(r"^TeamIdentifier=(.+)$", told, re.MULTILINE)
    return (name.group(1) if name else None, team.group(1) if team else None)


def refuse_another_signer(path: Path) -> None:
    name, team = signer_of(run(["codesign", "-dvv", str(path)]))
    if name != IDENTITY or team != TEAM:
        raise NotReady(f"{path.name} is signed by {name!r}, not {IDENTITY!r}.")


def apples_answer(answer: str) -> dict[str, str]:
    """What notarytool said, or nothing when it said something else."""
    try:
        told = json.loads(answer)
    except ValueError:
        return {}
    return told if isinstance(told, dict) else {}


def ask_apple(profile: str, *asked: str) -> tuple[dict[str, str], str]:
    # A little longer than notarytool's own patience, so it is the one to stop.
    try:
        done = subprocess.run(
            ["xcrun", "notarytool", *asked, "--keychain-profile", profile, "--output-format", "json"],
            capture_output=True, text=True, check=False, timeout=9000,
        )
    except subprocess.TimeoutExpired:
        # What was being sent has no number yet, so there is nothing to wait for.
        # An image is sent again by --carry-on, which has the app's number.
        again = "without" if asked[0] == "submit" and asked[-1].endswith(".zip") else "with"
        raise NotReady(f"notarytool gave no answer in two and a half hours. Run this again {again} --carry-on.") from None
    return apples_answer(done.stdout), (done.stdout + done.stderr)[-2000:]


def number_from_apple(path: Path) -> Path:
    """Where the number Apple gave ``path`` is kept, beside it."""
    return path.with_name(f"{path.name}.apple.txt")


def have_apple_check(path: Path, profile: str) -> None:
    """Send ``path`` to Apple once, wait, and fasten the answer to it."""
    kept = number_from_apple(path)
    if not kept.is_file():
        with tempfile.TemporaryDirectory(prefix="goldwing-notary-") as folder:
            sent = path
            if path.is_dir():
                sent = Path(folder) / f"{path.stem}.zip"
                run(["ditto", "-c", "-k", "--keepParent", str(path), str(sent)])
            answer, said = ask_apple(profile, "submit", str(sent))
        if not answer.get("id"):
            raise NotReady(f"Apple did not take {path.name}:\n{said}")
        kept.write_text(answer["id"], encoding="utf-8")
    number = kept.read_text(encoding="utf-8").strip()
    print(f"Apple is checking {path.name}, number {number}")
    answer, said = ask_apple(profile, "wait", number, "--timeout", PATIENCE)
    if answer.get("status") in ("Invalid", "Rejected"):
        raise NotReady(
            f"Apple did not accept {path.name}:\n{said}\n"
            f"xcrun notarytool log {number} --keychain-profile {profile} says why."
        )
    if answer.get("status") != "Accepted":
        raise NotReady(f"Apple has not answered about {path.name} yet. Later, run this again with --carry-on.\n{said}")
    run(["xcrun", "stapler", "staple", str(path)])


def seal_of(app: Path) -> str:
    """One build and no other: its program, and the list its signature keeps of every other file."""
    inside = app / "Contents"
    return " ".join(
        publish.sha256(path)
        for path in (inside / "MacOS" / SHORT_NAME, inside / "_CodeSignature" / "CodeResources")
    )


def copied_from(folder: Path) -> Path:
    """Where the seal of the build that the signed copy was made from is kept."""
    return folder / "build.txt"


def fresh_copy(app: Path, folder: Path) -> Path:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    copy = folder / app.name
    run(["ditto", str(app), str(copy)])
    copied_from(folder).write_text(seal_of(app), encoding="utf-8")
    return copy


def signed_image(copy: Path, folder: Path, machine: str) -> Path:
    """The disk image people download, signed. One that Apple already has is used again."""
    image = folder / release_name(machine)
    if not (image.is_file() and number_from_apple(image).is_file()):
        number_from_apple(image).unlink(missing_ok=True)
        # The licences come out of the app beside them, so they are always its own.
        try:
            build_mac.make_dmg(copy, licences_in(copy), image, folder / "dmg", read_me=None)
        except (subprocess.CalledProcessError, OSError) as problem:
            raise NotReady(
                f"The disk image could not be made: {problem}\n"
                "Apple has the app already. Put that right, then run this again with --carry-on."
            ) from None
        run(["codesign", "--force", "--sign", IDENTITY, "--timestamp", str(image)])
    refuse_another_signer(image)
    return image


def is_done(finished: Path, folder: Path) -> bool:
    """Is the image with the public name the one this signed copy became, whole and with its hash?"""
    sidecar = finished.with_name(f"{finished.name}.sha256")
    return (
        finished.is_file()
        and sidecar.is_file()
        and number_from_apple(folder / finished.name).is_file()
        and sidecar.read_text(encoding="utf-8").split()[:1] == [publish.sha256(finished)]
    )


def to_tag(app: Path) -> str:
    return f"built from commit {stamp_of(app).split()[0]}, which is the one to tag"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--app", type=Path, default=None, help="the app to sign")
    parser.add_argument("--arch", choices=sorted(MAC_NAMES), default=platform.machine(), help="which Mac it is for")
    parser.add_argument("--profile", default=NOTARY_PROFILE, help="the notarytool keychain profile")
    parser.add_argument("--yes", action="store_true", help="actually sign (a person is at the keyboard)")
    parser.add_argument("--carry-on", action="store_true", help="go on waiting for Apple with what was signed last time")
    parser.add_argument("--rehearse", metavar="NAME", help="sign a copy with this certificate instead, and stop there")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        raise SystemExit("An app for a Mac is signed on a Mac.")

    app = args.app or REPO / "dist" / f"mac-{args.arch}" / f"{SHORT_NAME}.app"
    out = REPO / "dist" / "release"
    finished = out / release_name(args.arch)
    try:
        if args.rehearse:
            copy = fresh_copy(app, out / f"rehearsal-{args.arch}")
            sign_app(copy, args.rehearse, args.arch, public=False)
            print(f"{copy}\n  signed by {signer_of(run(['codesign', '-dvv', str(copy)]))[0]}. For this desk only.")
            return 0

        folder = out / f"signed-{args.arch}"
        refuse_the_wrong_app(app, args.arch)
        refuse_an_unfinished_app(app, carry_on=args.carry_on)
        if IDENTITY not in run(["security", "find-identity", "-v", "-p", "codesigning"]):
            raise NotReady(f"This Mac does not have the certificate {IDENTITY!r}. The top of this file says how to get it.")
        if not args.yes:
            print(f"Would sign {app}\n  as {IDENTITY}\n  and write {finished}")
            print("Nothing was touched. Add --yes to do it.")
            return 0
        copy = folder / app.name
        if args.carry_on:
            if not number_from_apple(copy).is_file():
                raise NotReady("There is nothing to carry on with. Run this without --carry-on.")
            kept = copied_from(folder)
            if not kept.is_file() or kept.read_text(encoding="utf-8") != seal_of(app):
                raise NotReady("The signed copy is of another build. Run this without --carry-on.")
            if is_done(finished, folder):
                print(f"{finished}\n  is finished already. Nothing was done.\n  {to_tag(app)}")
                return 0
        # Nothing keeps the public name while the next one is being made.
        for last in (finished, finished.with_name(f"{finished.name}.sha256")):
            last.unlink(missing_ok=True)
        if not args.carry_on:
            fresh_copy(app, folder)
            sign_app(copy, IDENTITY, args.arch, public=True)
        refuse_another_signer(copy)
        have_apple_check(copy, args.profile)
        run(["spctl", "--assess", "--type", "execute", str(copy)])

        image = signed_image(copy, folder, args.arch)
        have_apple_check(image, args.profile)
        run(["spctl", "--assess", "--type", "open", "--context", "context:primary-signature", str(image)])
        image.rename(finished)
    except NotReady as problem:
        print(problem, file=sys.stderr)
        return 1
    sidecar, digest = publish.write_sha256(finished)
    print(
        f"{finished}\n  signed by We the Indies, LLC and checked by Apple\n  sha256 {digest}  -> {sidecar.name}\n"
        f"  {to_tag(app)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
