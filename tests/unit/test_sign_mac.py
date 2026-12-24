"""tools/sign_mac.py signs the Mac app, has Apple check it, and packs it.

Only the parts that reach nobody run here. Signing for the public needs the
company's certificate and a person, and no build script ever calls it.
"""

from __future__ import annotations

import os
import platform
import plistlib
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, "tools")
import sign_mac

from wti_player.version import VERSION

REPO = Path(__file__).resolve().parents[2]
PROGRAM = b"\xcf\xfa\xed\xfe" + b"\0" * 28


def make_app(root: Path, *, version: str = VERSION, macos: str = "12.0", extra: tuple[str, ...] = ()) -> Path:
    app = root / "Goldwing.app"
    for name in (
        "Contents/MacOS/Goldwing",
        "Contents/Frameworks/Python.framework/Versions/3.12/Python",
        "Contents/Resources/vlc/lib/libvlc.5.dylib",
        *extra,
    ):
        path = app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PROGRAM)
    (app / "Contents" / "Resources" / "words.txt").write_text("not a program")
    (app / "Contents" / "_CodeSignature").mkdir()
    (app / "Contents" / "_CodeSignature" / "CodeResources").write_text("every other file")
    (app / "Contents" / "Resources" / "vlc" / "lib" / "libvlc.dylib").symlink_to("libvlc.5.dylib")
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version, "LSMinimumSystemVersion": macos}))
    return app


needs_links = pytest.mark.skipif(sys.platform == "win32", reason="a Mac app holds symlinks, which Windows refuses to make")


@needs_links
class TestWhichPartsAreSigned:
    def test_the_inside_comes_before_what_is_around_it(self, tmp_path) -> None:
        app = make_app(tmp_path)
        names = [str(path.relative_to(app)) for path in sign_mac.parts(app)]
        assert names == [
            "Contents/Frameworks/Python.framework/Versions/3.12/Python",
            "Contents/Resources/vlc/lib/libvlc.5.dylib",
            "Contents/Frameworks/Python.framework",
        ]

    def test_a_link_and_a_page_of_words_are_not_programs(self, tmp_path) -> None:
        app = make_app(tmp_path)
        assert not sign_mac.is_program(app / "Contents/Resources/vlc/lib/libvlc.dylib")
        assert not sign_mac.is_program(app / "Contents/Resources/words.txt")


@needs_links
class TestWhatIsRefused:
    def test_a_right_app_is_let_through(self, tmp_path) -> None:
        sign_mac.refuse_the_wrong_app(make_app(tmp_path), "arm64")

    def test_an_app_that_is_not_there(self, tmp_path) -> None:
        with pytest.raises(sign_mac.NotReady, match=r"Run tools/build_mac\.py"):
            sign_mac.refuse_the_wrong_app(tmp_path / "Goldwing.app", "arm64")

    def test_an_app_of_another_version(self, tmp_path) -> None:
        with pytest.raises(sign_mac.NotReady, match="Build it again"):
            sign_mac.refuse_the_wrong_app(make_app(tmp_path, version="0.0.1"), "arm64")

    @pytest.mark.parametrize(("machine", "macos"), [("arm64", "14.4"), ("x86_64", "12.0")])
    def test_an_app_that_needs_a_newer_mac_than_the_readme_says(self, tmp_path, machine, macos) -> None:
        with pytest.raises(sign_mac.NotReady, match=f"needs macOS {macos}"):
            sign_mac.refuse_the_wrong_app(make_app(tmp_path, macos=macos), machine)

    def test_a_test_build_with_the_old_openssl(self, tmp_path) -> None:
        app = make_app(tmp_path, extra=("Contents/Frameworks/libcrypto.1.1.dylib",))
        with pytest.raises(sign_mac.NotReady, match=r"libcrypto\.1\.1\.dylib"):
            sign_mac.refuse_the_wrong_app(app, "arm64")

    def test_openssl_3_is_not_the_old_one(self, tmp_path) -> None:
        sign_mac.refuse_the_wrong_app(make_app(tmp_path, extra=("Contents/Frameworks/libcrypto.3.dylib",)), "arm64")

    def test_anything_that_opens_a_locked_disc(self, tmp_path) -> None:
        app = make_app(tmp_path, extra=("Contents/Resources/vlc/plugins/libdvdcss.2.dylib",))
        with pytest.raises(SystemExit, match="locked DVDs"):
            sign_mac.refuse_the_wrong_app(app, "arm64")


class TestTheSignature:
    TOLD = (
        "Executable=/x/Goldwing.app/Contents/MacOS/Goldwing\n"
        "Authority=Developer ID Application: We the Indies, LLC (XDQN8ZKK9U)\n"
        "Authority=Developer ID Certification Authority\n"
        "Authority=Apple Root CA\n"
        "TeamIdentifier=XDQN8ZKK9U\n"
    )

    def test_the_public_kind_has_the_strict_rules_and_apples_clock(self) -> None:
        command = sign_mac.sign_command("NAME", [Path("a"), Path("b")], public=True)
        assert command[:4] == ["codesign", "--force", "--sign", "NAME"]
        assert command[command.index("--options") + 1] == "runtime"
        assert "--timestamp" in command and command[-2:] == ["a", "b"]

    def test_a_rehearsal_asks_apple_for_nothing(self) -> None:
        assert "--timestamp=none" in sign_mac.sign_command("NAME", [Path("a")], public=False)

    @needs_links
    @pytest.mark.parametrize("machine", ["arm64", "x86_64"])
    def test_only_the_intel_app_asks_for_a_right_and_only_for_that_one(self, tmp_path, monkeypatch, machine) -> None:
        # Without it the signed Intel app never got to its window (22 Dec 2026).
        app, asked = make_app(tmp_path), []

        def run(command, **_):
            if "--entitlements" in command:
                asked.append((command[-1], plistlib.loads(Path(command[command.index("--entitlements") + 1]).read_bytes())))
            return ""

        monkeypatch.setattr(sign_mac, "run", run)
        monkeypatch.setattr(sign_mac.fetch_vlc, "mac_write_cache", lambda *_: True)
        monkeypatch.setattr(sign_mac, "refuse_an_app_that_does_not_start", lambda *_: None)
        sign_mac.sign_app(app, "NAME", machine, public=True)
        right = {"com.apple.security.cs.allow-unsigned-executable-memory": True}
        assert asked == ([(str(app), right)] if machine == "x86_64" else [])

    def test_the_signer_is_the_first_name_not_apple(self) -> None:
        assert sign_mac.signer_of(self.TOLD) == (sign_mac.IDENTITY, sign_mac.TEAM)
        assert sign_mac.signer_of("Signature=adhoc\nTeamIdentifier=not set\n") == (None, "not set")

    @pytest.mark.parametrize(
        "told",
        [
            "Signature=adhoc\nTeamIdentifier=not set\n",
            TOLD.replace("We the Indies, LLC", "Somebody Else"),
            TOLD.replace("Developer ID Application", "Apple Development"),
            TOLD.replace("TeamIdentifier=XDQN8ZKK9U", "TeamIdentifier=AAAAAAAAAA"),
        ],
    )
    def test_anybody_else_is_refused(self, monkeypatch, told) -> None:
        monkeypatch.setattr(sign_mac, "run", lambda command, **_: told)
        with pytest.raises(sign_mac.NotReady):
            sign_mac.refuse_another_signer(Path("Goldwing.app"))

    def test_ours_is_not(self, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "run", lambda command, **_: self.TOLD)
        sign_mac.refuse_another_signer(Path("Goldwing.app"))


@needs_links
class TestWhatTheBuildHadToSay:
    """Signing seals an app again, and would hide that the build had refused it."""

    @pytest.fixture
    def app(self, tmp_path, monkeypatch) -> Path:
        app = make_app(tmp_path)
        folder = sign_mac.licences_in(app)
        folder.mkdir(parents=True)
        (folder / sign_mac.build_mac.NOTICE).write_text("the notice", encoding="utf-8")
        monkeypatch.setattr(sign_mac, "run", lambda _command, **_: "")
        monkeypatch.setattr(sign_mac.mac_parts, "look_through", lambda _app: (set(), []))
        monkeypatch.setattr(sign_mac.mac_parts, "texts_missing", lambda _folder, _carried: [])
        monkeypatch.setattr(sign_mac.licence_notice, "notice", lambda _app: "the notice")
        monkeypatch.setattr(sign_mac.build_mac, "stamp", lambda: "abc123def 2026-01-02")
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: "abc123def 2026-01-01")
        return app

    def test_an_app_that_passed_is_let_through(self, app) -> None:
        sign_mac.refuse_an_unfinished_app(app)

    def test_one_whose_build_stopped_before_the_end(self, app) -> None:
        told = app / "Contents" / "Info.plist"
        told.write_bytes(plistlib.dumps({"CFBundleShortVersionString": VERSION}))
        with pytest.raises(sign_mac.NotReady, match="stopped halfway"):
            sign_mac.refuse_an_unfinished_app(app)

    def test_one_whose_seal_is_broken(self, app, monkeypatch) -> None:
        def run(command, **_):
            assert command[:2] == ["codesign", "--verify"]
            raise sign_mac.NotReady("a sealed resource is missing")

        monkeypatch.setattr(sign_mac, "run", run)
        with pytest.raises(sign_mac.NotReady, match="sealed resource"):
            sign_mac.refuse_an_unfinished_app(app)

    def test_one_with_a_library_nobody_listed(self, app, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac.mac_parts, "look_through", lambda _app: (set(), ["libnew is packed"]))
        with pytest.raises(sign_mac.NotReady, match="libnew is packed"):
            sign_mac.refuse_an_unfinished_app(app)

    def test_one_whose_notice_is_another_builds(self, app, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac.licence_notice, "notice", lambda _app: "another notice")
        with pytest.raises(sign_mac.NotReady, match="notice does not match"):
            sign_mac.refuse_an_unfinished_app(app)

    def test_one_from_another_commit_says_how_to_go_back_to_it(self, app, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: "000000000 2026-01-01")
        with pytest.raises(sign_mac.NotReady, match="git checkout 000000000") as told:
            sign_mac.refuse_an_unfinished_app(app)
        assert "Commit, then" not in str(told.value)

    @pytest.mark.parametrize("stamp", ["abc123def+ 2026-01-01", "unknown 2026-01-01"])
    def test_one_from_no_commit(self, app, monkeypatch, stamp) -> None:
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: stamp)
        with pytest.raises(sign_mac.NotReady, match="Commit, then build it again"):
            sign_mac.refuse_an_unfinished_app(app)

    def test_one_built_and_signed_over_the_same_unsaved_change(self, app, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: "abc123def+ 2026-01-01")
        monkeypatch.setattr(sign_mac.build_mac, "stamp", lambda: "abc123def+ 2026-01-01")
        for carry_on in (False, True):
            with pytest.raises(sign_mac.NotReady, match="Commit, then build it again"):
                sign_mac.refuse_an_unfinished_app(app, carry_on=carry_on)

    @pytest.mark.parametrize(
        ("built", "advice"),
        [
            ("abc123def", "git stash -u first."),
            ("000000000", "git stash -u and run git checkout 000000000 first."),
        ],
    )
    def test_a_change_in_no_commit_is_put_away_first(self, app, monkeypatch, built, advice) -> None:
        # To go to a commit takes the change along, and nothing is won.
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: f"{built} 2026-01-01")
        monkeypatch.setattr(sign_mac.build_mac, "stamp", lambda: "abc123def+ 2026-01-01")
        with pytest.raises(sign_mac.NotReady) as told:
            sign_mac.refuse_an_unfinished_app(app)
        assert advice in str(told.value)
        assert "commit, then build it again" in str(told.value)

    def test_a_commit_made_while_apple_looks_does_not_stop_the_rest(self, app, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac.build_mac, "stamp", lambda: "fff123def 2026-01-02")
        with pytest.raises(sign_mac.NotReady, match="git checkout abc123def"):
            sign_mac.refuse_an_unfinished_app(app)
        sign_mac.refuse_an_unfinished_app(app, carry_on=True)

    @pytest.mark.parametrize("name", ["Player.pyw", "licences/GPL-2.0.txt", "pyproject.toml", None])
    def test_the_stamp_knows_of_everything_that_is_packed(self, tmp_path, monkeypatch, name) -> None:
        def git(*asked: str) -> None:
            subprocess.run(
                ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *asked],
                cwd=tmp_path, check=True, capture_output=True,
            )

        for path in ("Player.pyw", "licences/GPL-2.0.txt", "pyproject.toml", "README.md"):
            (tmp_path / path).parent.mkdir(exist_ok=True)
            (tmp_path / path).write_text("words")
        git("init")
        git("add", ".")
        git("commit", "-m", "all of it")
        monkeypatch.setattr(sign_mac.build_exe, "REPO", tmp_path)
        (tmp_path / (name or "README.md")).write_text("other words")
        assert sign_mac.build_mac.stamp().split()[0].endswith("+") == (name is not None)


class Apple:
    """Stands in for notarytool. ``answers`` are what it says when asked to wait, in turn."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.sent: list[str] = []

    def __call__(self, _profile: str, *asked: str) -> tuple[dict[str, str], str]:
        if asked[0] == "submit":
            self.sent.append(Path(asked[1]).name)
            return {"id": f"number-{len(self.sent)}"}, ""
        assert asked[0] == "wait" and "--timeout" in asked
        answer = self.answers.pop(0)
        return ({"id": asked[1], "status": answer} if answer else {}), f"said {answer}"


class TestWhatAppleSaid:
    def test_an_answer_that_is_not_one(self) -> None:
        assert sign_mac.apples_answer('{"id": "1", "status": "Accepted"}')["status"] == "Accepted"
        for answer in ("", "[]", "no such profile", "null"):
            assert sign_mac.apples_answer(answer) == {}

    @pytest.fixture
    def image(self, tmp_path, monkeypatch) -> Path:
        self.ran: list[str] = []
        monkeypatch.setattr(sign_mac, "run", lambda command, **_: self.ran.append(command[1]) or "")
        image = tmp_path / "Goldwing.dmg"
        image.write_bytes(b"image")
        return image

    def test_only_accepted_is_a_yes(self, image, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "ask_apple", Apple("Accepted"))
        sign_mac.have_apple_check(image, "profile")
        assert self.ran == ["stapler"]

    @pytest.mark.parametrize("answer", ["Invalid", "Rejected"])
    def test_a_no_says_where_the_reasons_are(self, image, monkeypatch, answer) -> None:
        monkeypatch.setattr(sign_mac, "ask_apple", Apple(answer))
        with pytest.raises(sign_mac.NotReady, match="notarytool log number-1"):
            sign_mac.have_apple_check(image, "profile")
        assert self.ran == []

    @pytest.mark.parametrize("answer", ["In Progress", ""])
    def test_no_answer_yet_can_be_waited_for_again_without_sending_twice(self, image, monkeypatch, answer) -> None:
        apple = Apple(answer, "Accepted")
        monkeypatch.setattr(sign_mac, "ask_apple", apple)
        with pytest.raises(sign_mac.NotReady, match="--carry-on"):
            sign_mac.have_apple_check(image, "profile")
        assert self.ran == []
        sign_mac.have_apple_check(image, "profile")
        assert apple.sent == ["Goldwing.dmg"]
        assert self.ran == ["stapler"]

    def test_a_file_apple_did_not_take(self, image, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "ask_apple", lambda *_asked: ({}, "no such profile"))
        with pytest.raises(sign_mac.NotReady, match="no such profile"):
            sign_mac.have_apple_check(image, "profile")
        assert not sign_mac.number_from_apple(image).exists()

    @pytest.mark.parametrize(
        ("asked", "said"),
        [
            (("wait", "number-1"), "again with --carry-on"),
            (("submit", "GoldwingMediaPlayer.dmg"), "again with --carry-on"),
            # The app has no number yet, so there is nothing to carry on with.
            (("submit", "Goldwing.zip"), "again without --carry-on"),
        ],
    )
    def test_nor_does_a_silent_notarytool_end_in_a_heap_of_code(self, monkeypatch, asked, said) -> None:
        def never(command, **_):
            raise subprocess.TimeoutExpired(command, 9000)

        monkeypatch.setattr(sign_mac.subprocess, "run", never)
        with pytest.raises(sign_mac.NotReady, match=said):
            sign_mac.ask_apple("profile", *asked)

    def test_a_program_that_never_answers_is_said_plainly(self, monkeypatch) -> None:
        def never(command, **_):
            raise subprocess.TimeoutExpired(command, 900)

        monkeypatch.setattr(sign_mac.subprocess, "run", never)
        with pytest.raises(sign_mac.NotReady, match="gave no answer in 15 minutes"):
            sign_mac.run(["codesign", "--sign", "NAME"])


@pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac can start an app for a Mac")
class TestTheSignedCopyIsStarted:
    """The strict rules bite only while an app runs, so a signed copy is started before Apple gets it."""

    @staticmethod
    def program(root: Path, *lines: str) -> Path:
        app = make_app(root)
        main = app / "Contents" / "MacOS" / "Goldwing"
        main.write_text("\n".join(("#!/bin/sh", *lines, "")), encoding="utf-8")
        main.chmod(0o755)
        return app

    def test_one_that_ends_while_it_starts_is_refused(self, tmp_path) -> None:
        with pytest.raises(sign_mac.NotReady, match="ended by itself while it started, with 3"):
            sign_mac.refuse_an_app_that_does_not_start(self.program(tmp_path, "exit 3"), platform.machine())

    def test_one_that_never_shows_a_window_is_refused_and_not_left_behind(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(sign_mac, "START_PATIENCE", 3)
        app = self.program(tmp_path, f"echo $$ > '{tmp_path}/number'", "exec sleep 60")
        with pytest.raises(sign_mac.NotReady, match="did not start"):
            sign_mac.refuse_an_app_that_does_not_start(app, platform.machine())
        with pytest.raises(ProcessLookupError):
            os.kill(int((tmp_path / "number").read_text()), 0)

    @pytest.mark.parametrize("heard", [3, 99])
    def test_one_that_is_up_is_asked_to_quit_until_it_hears(self, tmp_path, monkeypatch, heard) -> None:
        """A question from macOS on the screen swallows what comes while it is there."""
        asked: list[int] = []

        class Up:
            def __init__(self, number: int) -> None:
                self.number = number

            def isFinishedLaunching(self) -> bool:
                return True

            def terminate(self) -> None:
                asked.append(self.number)
                if len(asked) == heard:
                    os.kill(self.number, signal.SIGTERM)

        monkeypatch.setattr("AppKit.NSRunningApplication", SimpleNamespace(runningApplicationWithProcessIdentifier_=Up))
        monkeypatch.setattr(sign_mac, "QUIT_PATIENCE", 4)
        app = self.program(tmp_path, "trap 'exit 0' TERM", "while :; do sleep 0.1; done")
        if heard == 3:
            sign_mac.refuse_an_app_that_does_not_start(app, platform.machine())
            assert len(asked) >= 3
        else:
            with pytest.raises(sign_mac.NotReady, match="watch the screen"):
                sign_mac.refuse_an_app_that_does_not_start(app, platform.machine())
            assert len(asked) > 3

    def test_one_that_leaves_before_anybody_asked_is_refused(self, tmp_path, monkeypatch) -> None:
        up = SimpleNamespace(isFinishedLaunching=lambda: True)
        seen = iter([up])
        monkeypatch.setattr("AppKit.NSRunningApplication", SimpleNamespace(
            runningApplicationWithProcessIdentifier_=lambda _number: next(seen, None)))
        with pytest.raises(sign_mac.NotReady, match="and then ended with 0"):
            sign_mac.refuse_an_app_that_does_not_start(self.program(tmp_path, "sleep 1.5"), platform.machine())

    def test_signing_ends_with_a_start(self, tmp_path, monkeypatch) -> None:
        order: list[str] = []
        monkeypatch.setattr(sign_mac, "run", lambda command, **_: order.append(command[1]) or "")
        monkeypatch.setattr(sign_mac.fetch_vlc, "mac_write_cache", lambda *_: True)
        monkeypatch.setattr(sign_mac, "refuse_an_app_that_does_not_start", lambda *_: order.append("started"))
        sign_mac.sign_app(make_app(tmp_path), "NAME", "arm64", public=False)
        assert order[-2:] == ["--verify", "started"]


@needs_links
class TestThePublicName:
    """A disk image has its public name only when all of it is done."""

    @pytest.fixture
    def desk(self, tmp_path, monkeypatch) -> SimpleNamespace:
        app = make_app(tmp_path / "dist" / "mac-arm64")
        out = tmp_path / "dist" / "release"
        out.mkdir()
        desk = SimpleNamespace(
            app=app, image=out / sign_mac.release_name("arm64"), made=0, signed=0, apple=Apple(),
            refused_by_macos=False,
        )
        desk.hash = desk.image.with_name(desk.image.name + ".sha256")

        def run(command, **_):
            if command[0] == "ditto" and "-c" not in command:
                shutil.copytree(command[1], command[2], symlinks=True)
            if command[0] == "spctl" and desk.refused_by_macos:
                raise sign_mac.NotReady("rejected")
            return f'1) ABC "{sign_mac.IDENTITY}"'

        def make_dmg(copy, licences, image, _staging, read_me):
            assert licences == sign_mac.licences_in(copy) and read_me is None
            desk.made += 1
            image.write_bytes(b"image %d" % desk.made)
            return image

        def sign_app(*_what, **_how):
            desk.signed += 1

        monkeypatch.setattr(sign_mac.sys, "platform", "darwin")
        monkeypatch.setattr(sign_mac, "REPO", tmp_path)
        monkeypatch.setattr(sign_mac, "run", run)
        monkeypatch.setattr(sign_mac, "sign_app", sign_app)
        monkeypatch.setattr(sign_mac, "stamp_of", lambda _app: "abc123def 2026-01-01")
        for name in ("refuse_an_unfinished_app", "refuse_another_signer"):
            monkeypatch.setattr(sign_mac, name, lambda _path, **_how: None)
        monkeypatch.setattr(sign_mac, "ask_apple", lambda *asked: desk.apple(*asked))
        monkeypatch.setattr(sign_mac.build_mac, "make_dmg", make_dmg)
        return desk

    def test_it_gets_the_name_and_the_hash_at_the_end(self, desk) -> None:
        desk.apple = Apple("Accepted", "Accepted")
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 0
        assert desk.apple.sent == ["Goldwing.zip", desk.image.name]
        assert desk.image.read_bytes() == b"image 1"
        assert desk.hash.read_text().startswith(sign_mac.publish.sha256(desk.image))

    @pytest.mark.parametrize("answers", [("Invalid",), ("Accepted", "Invalid"), ("Accepted", "In Progress")])
    def test_a_refusal_leaves_nothing_there_not_even_the_last_one(self, desk, answers) -> None:
        desk.image.write_bytes(b"the last one")
        desk.hash.write_text("its hash")
        desk.apple = Apple(*answers)
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 1
        assert not desk.image.exists() and not desk.hash.exists()

    def test_nor_does_one_macos_would_not_open(self, desk) -> None:
        desk.apple = Apple("Accepted", "Accepted")
        desk.refused_by_macos = True
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 1
        assert not desk.image.exists() and not desk.hash.exists()

    @pytest.mark.parametrize("answers", [("In Progress",), ("Accepted", "In Progress")])
    def test_carrying_on_signs_and_sends_nothing_twice(self, desk, answers) -> None:
        desk.apple = Apple(*answers, "Accepted", "Accepted")
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 1
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 0
        assert desk.apple.sent == ["Goldwing.zip", desk.image.name]
        assert (desk.signed, desk.made) == (1, 1)
        assert desk.image.read_bytes() == b"image 1"

    def test_carrying_on_after_all_was_done_leaves_it_as_it_is(self, desk, capsys) -> None:
        desk.apple = Apple("Accepted", "Accepted")
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 0
        before = desk.image.read_bytes(), desk.hash.read_text()
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 0
        said = capsys.readouterr().out.split("finished already")
        assert len(said) == 2 and "commit abc123def, which is the one to tag" in said[1]
        assert (desk.image.read_bytes(), desk.hash.read_text()) == before
        assert (desk.signed, desk.made, len(desk.apple.sent)) == (1, 1, 2)

    @pytest.mark.parametrize("harm", ["no hash", "another hash", "no image"])
    def test_carrying_on_makes_a_whole_image_of_half_a_one(self, desk, harm) -> None:
        desk.apple = Apple(*["Accepted"] * 4)
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 0
        if harm == "no hash":
            desk.hash.unlink()
        elif harm == "another hash":
            desk.image.write_bytes(b"changed since")
        else:
            desk.image.unlink()
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 0
        assert desk.signed == 1
        assert desk.hash.read_text().startswith(sign_mac.publish.sha256(desk.image))

    def test_an_image_that_could_not_be_made_says_how_to_go_on(self, desk, monkeypatch, capsys) -> None:
        def busy(*_what, **_how):
            raise subprocess.CalledProcessError(1, ["hdiutil", "create"])

        make_dmg = sign_mac.build_mac.make_dmg
        monkeypatch.setattr(sign_mac.build_mac, "make_dmg", busy)
        desk.apple = Apple(*["Accepted"] * 3)
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 1
        assert "--carry-on" in capsys.readouterr().err
        monkeypatch.setattr(sign_mac.build_mac, "make_dmg", make_dmg)
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 0
        assert (desk.signed, desk.made) == (1, 1)

    def test_carrying_on_with_nothing(self, desk, capsys) -> None:
        desk.image.write_bytes(b"the last one")
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 1
        assert "nothing to carry on with" in capsys.readouterr().err
        assert desk.image.read_bytes() == b"the last one"

    @pytest.mark.parametrize("changed", ["MacOS/Goldwing", "_CodeSignature/CodeResources"])
    def test_carrying_on_with_another_build(self, desk, capsys, changed) -> None:
        # Of the same commit, on the same day: its stamp says nothing.
        desk.apple = Apple("In Progress")
        assert sign_mac.main(["--arch", "arm64", "--yes"]) == 1
        with (desk.app / "Contents" / changed).open("ab") as file:
            file.write(b" and more")
        assert sign_mac.main(["--arch", "arm64", "--yes", "--carry-on"]) == 1
        assert "another build" in capsys.readouterr().err


class TestTheHouseRules:
    def test_no_build_script_signs(self) -> None:
        for name in ("build_mac.py", "build_exe.py", "build_installer.py"):
            text = (REPO / "tools" / name).read_text(encoding="utf-8")
            assert "import sign_mac" not in text and "sign_mac.main" not in text

    def test_the_readme_names_the_oldest_macos_of_each(self) -> None:
        text = " ".join((REPO / "README.md").read_text(encoding="utf-8").split())
        for macos in sign_mac.build_mac.OLDEST_MACOS.values():
            assert f"macOS {macos.removesuffix('.0')} (" in text

    def test_the_file_names_are_the_ones_the_readme_links_to(self) -> None:
        text = (REPO / "README.md").read_text(encoding="utf-8")
        for machine in sign_mac.MAC_NAMES:
            assert f"/v{VERSION}/{sign_mac.release_name(machine)})" in text

    def test_the_readme_offers_this_version_and_no_other(self) -> None:
        import re

        text = (REPO / "README.md").read_text(encoding="utf-8")
        assert set(re.findall(r"releases/(?:download|tag)/v([\d.]+\d)", text)) == {VERSION}

    @pytest.mark.skipif(sys.platform != "darwin", reason="signing runs on a Mac only")
    def test_without_yes_nothing_is_touched(self, tmp_path, monkeypatch, capsys) -> None:
        app = make_app(tmp_path)
        ran: list[list[str]] = []

        def run(command, **_):
            ran.append(command)
            return f'1) ABC "{sign_mac.IDENTITY}"'

        monkeypatch.setattr(sign_mac, "run", run)
        monkeypatch.setattr(sign_mac, "refuse_an_unfinished_app", lambda _app, **_how: None)
        assert sign_mac.main(["--app", str(app), "--arch", "arm64"]) == 0
        assert [command[0] for command in ran] == ["security"]
        assert "Nothing was touched" in capsys.readouterr().out
