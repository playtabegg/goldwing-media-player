"""Disc drives on Linux, without one.

The scanner is handed the answers a computer gives, one state after another. The
lists it reads were taken from a real Ubuntu 24.04. The two questions that need
no drive are put to the system itself, on Linux.
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from wti_player.optical import linux_ask, linux_drives, linux_images
from wti_player.optical.drives import DriveEventKind, DriveWatcher, OpticalDrive, SystemScanner
from wti_player.optical.linux_drives import DriveEntry, LinuxScanner, Mount

MODEL = "HL-DT-ST BD-RE BU40N"

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="asks Linux itself")


class Machine:
    """A computer with one drive, and a clock that only moves when somebody waits."""

    def __init__(self) -> None:
        self.now = 100.0
        self.disc = ""
        self.written = ""
        self.spinning = False
        self.music = False
        self.mounts: list[Mount] = []
        self.asked: list[str] = []
        #: What udisks does when it is asked to mount.
        self.udisks: Exception | str = linux_ask.NoUdisks()

    def scanner(self) -> LinuxScanner:
        return LinuxScanner(
            drives=lambda: [DriveEntry("sr0", MODEL, self.disc, self.written, self.spinning)],
            mounts=lambda: list(self.mounts),
            music=lambda _device: self.music,
            mount=self.mount,
            unmount=self.unmount,
            clock=lambda: self.now,
            sleep=self.sleep,
        )

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def mount(self, device: str) -> None:
        self.asked.append(f"mount {device}")
        if isinstance(self.udisks, Exception):
            raise self.udisks
        self.mounts = [Mount("9", "sr0", self.udisks, "udf")]

    def unmount(self, device: str) -> None:
        self.asked.append(f"unmount {device}")
        self.mounts = []

    def put_in(self, name: str = "FOXTAIL", disc: str = "7", key: str = "1") -> None:
        self.disc, self.written = disc, name
        self.mounts = [Mount(key, "sr0", f"/media/ann/{name}", "udf")]

    def take_out(self) -> None:
        self.disc, self.written, self.mounts = "", "", []


@pytest.fixture
def machine(monkeypatch) -> Machine:
    monkeypatch.setattr(linux_drives, "label_of", lambda _name: "")
    monkeypatch.setattr(linux_drives.os, "access", lambda *_asked: True)
    return Machine()


class TestStates:
    def test_an_empty_drive(self, machine: Machine) -> None:
        (drive,) = machine.scanner().scan()
        assert drive == OpticalDrive(mount="", description=MODEL, device="/dev/sr0")
        assert drive.describe() == f"{MODEL} · empty"

    def test_a_disc_the_desktop_mounts_is_read_first_and_then_there(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.disc = "7"
        assert scanner.scan()[0].settling
        machine.put_in()
        (drive,) = scanner.scan()
        assert (drive.mount, drive.label, drive.filesystem) == ("/media/ann/FOXTAIL", "FOXTAIL", "udf")
        assert drive.has_media
        assert machine.asked == []

    def test_a_drive_that_is_not_ready_is_waited_for(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.put_in()
        machine.spinning = True
        assert scanner.scan()[0].settling
        machine.now += linux_drives.SPIN_UP_SECONDS + 1
        assert scanner.scan()[0].unreadable

    def test_one_that_never_mounts_is_called_unreadable_in_the_end(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.disc = "7"
        scanner.scan()
        machine.now += linux_drives.SPIN_UP_SECONDS + 1
        assert scanner.scan()[0].unreadable
        machine.disc = "8"
        assert scanner.scan()[0].settling

    def test_an_album_is_the_drive_itself(self, machine: Machine) -> None:
        machine.disc, machine.music = "7", True
        (drive,) = machine.scanner().scan()
        assert (drive.mount, drive.label, drive.has_media) == ("/dev/sr0", "Audio CD", True)

    def test_an_album_with_files_behind_it_is_an_album(self, machine: Machine) -> None:
        machine.put_in("EXTRAS")
        machine.music = True
        assert machine.scanner().scan()[0].mount == "/dev/sr0"

    def test_one_let_go_of_in_the_file_manager_stays_let_go(self, machine: Machine) -> None:
        machine.udisks = "/media/ann/FOXTAIL"
        scanner = machine.scanner()
        machine.put_in()
        scanner.scan()
        machine.mounts = []
        machine.now += 20
        (drive,) = scanner.scan()
        assert drive.leaving
        assert drive.describe() == f"{MODEL} · the disc has been let go"
        assert machine.asked == []


class TestADiscNobodyMounted:
    def test_udisks_is_asked_once_a_desktop_has_had_its_time(self, machine: Machine) -> None:
        machine.udisks = "/run/media/ann/FOXTAIL"
        scanner = machine.scanner()
        machine.disc = "7"
        scanner.scan()
        assert machine.asked == []
        machine.now += linux_drives.DESKTOP_SECONDS
        assert scanner.scan()[0].mount == "/run/media/ann/FOXTAIL"
        assert machine.asked == ["mount /dev/sr0"]

    def test_it_is_asked_again_and_not_all_the_time(self, machine: Machine) -> None:
        machine.udisks = linux_ask.WouldNot("not yet")
        scanner = machine.scanner()
        machine.disc = "7"
        for _ in range(60):
            scanner.scan()
            machine.now += 1.5
        assert 3 <= len(machine.asked) <= 6

    def test_a_no_is_said_as_what_it_is(self, machine: Machine) -> None:
        machine.udisks = linux_ask.NotAllowed()
        scanner = machine.scanner()
        machine.disc = "7"
        scanner.scan()
        machine.now += linux_drives.DESKTOP_SECONDS
        (drive,) = scanner.scan()
        assert (drive.refused, drive.unreadable) == (True, True)
        assert drive.describe() == f"{MODEL} · a disc your account may not open"
        machine.now += 20
        scanner.scan()
        assert len(machine.asked) == 1


    def test_no_udisks_is_not_a_bad_disc(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.disc = "7"
        scanner.scan()
        machine.now += linux_drives.DESKTOP_SECONDS
        for _ in range(30):
            (drive,) = scanner.scan()
            assert (drive.no_udisks, drive.unreadable) == (True, True)
            assert drive.describe() == f"{MODEL} · opening this disc takes the package udisks2"
            machine.now += 1.5
        machine.put_in()
        assert scanner.scan()[0].has_media

    def test_a_blank_one_is_not_asked_for_music_for_ever(self, machine: Machine) -> None:
        machine.udisks = linux_ask.WouldNot("nothing on it")
        asked: list[float] = []
        scanner = LinuxScanner(
            drives=lambda: [DriveEntry("sr0", MODEL, "7", "", machine.spinning)],
            mounts=list, music=lambda _device: bool(asked.append(machine.now)),
            mount=machine.mount, clock=lambda: machine.now,
        )
        # However long the drive took to get going.
        machine.spinning = True
        for _ in range(40):
            scanner.scan()
            machine.now += 1.5
        machine.spinning = False
        started = machine.now
        for _ in range(400):
            scanner.scan()
            machine.now += 1.5
        assert len(asked) > 5
        assert asked[-1] <= started + linux_drives.SPIN_UP_SECONDS


class TestADriveThatHasSlept:
    """It says "not ready" for a while, and the disc in it is still being watched."""

    @pytest.fixture(params=["film", "album"])
    def watcher(self, machine: Machine, request) -> DriveWatcher:
        if request.param == "film":
            machine.put_in()
        else:
            machine.disc, machine.music = "7", True
        watcher = DriveWatcher(machine.scanner())
        assert [event.kind for event in watcher.poll()][-1] is DriveEventKind.INSERTED
        return watcher

    def test_nothing_has_come_out(self, machine: Machine, watcher: DriveWatcher) -> None:
        machine.spinning = True
        for _ in range(30):
            assert watcher.poll() == []
            machine.now += 1.5
        machine.spinning = False
        assert watcher.poll() == []

    def test_nor_when_the_kernel_counts_on_and_the_name_is_gone(
        self, machine: Machine, watcher: DriveWatcher, monkeypatch
    ) -> None:
        written, machine.written = machine.written, ""
        machine.spinning, machine.disc = True, "8"
        assert watcher.poll() == []
        machine.spinning, machine.written = False, written
        assert watcher.poll() == []

    def test_a_disc_taken_out_meanwhile_is_out(self, machine: Machine, watcher: DriveWatcher) -> None:
        machine.spinning = True
        watcher.poll()
        machine.take_out()
        assert [event.kind for event in watcher.poll()] == [DriveEventKind.EJECTED]

    def test_another_disc_is_another_disc(self, machine: Machine, watcher: DriveWatcher) -> None:
        machine.spinning, machine.disc, machine.written, machine.music = True, "8", "NEXT", False
        watcher.poll()
        machine.spinning = False
        machine.put_in("NEXT", disc="8", key="2")
        kinds = [event.kind for event in watcher.poll()]
        assert kinds[-1] is DriveEventKind.INSERTED
        assert [drive.mount for drive in watcher.drives] == ["/media/ann/NEXT"]

    def test_the_name_stays(self, machine: Machine, monkeypatch) -> None:
        names = ["The Film", ""]
        monkeypatch.setattr(linux_drives, "label_of", lambda _name: names.pop(0) if len(names) > 1 else names[0])
        machine.put_in()
        watcher = DriveWatcher(machine.scanner())
        watcher.poll()
        machine.spinning = True
        assert watcher.poll() == []


class TestComingAndGoing:
    def kinds(self, watcher: DriveWatcher) -> list[tuple[DriveEventKind, str]]:
        return [(event.kind, event.drive.mount) for event in watcher.poll()]

    def test_in_out_and_in_again(self, machine: Machine) -> None:
        watcher = DriveWatcher(machine.scanner())
        assert self.kinds(watcher) == [(DriveEventKind.APPEARED, "")]
        machine.put_in()
        assert self.kinds(watcher) == [(DriveEventKind.INSERTED, "/media/ann/FOXTAIL")]
        machine.take_out()
        assert self.kinds(watcher) == [(DriveEventKind.EJECTED, "/media/ann/FOXTAIL")]
        machine.put_in(disc="8")
        assert self.kinds(watcher) == [(DriveEventKind.INSERTED, "/media/ann/FOXTAIL")]

    def test_the_folder_of_a_disc_pulled_out_is_not_the_next_disc(self, machine: Machine) -> None:
        machine.udisks = "/media/ann/NEXT"
        scanner = machine.scanner()
        machine.put_in()
        scanner.scan()
        machine.disc = ""
        scanner.scan()
        machine.disc, machine.written = "8", "NEXT"
        assert scanner.scan()[0].settling
        machine.now += linux_drives.DESKTOP_SECONDS
        assert scanner.scan()[0].mount == "/media/ann/NEXT"
        assert machine.asked == ["unmount /dev/sr0", "mount /dev/sr0"]

    def test_the_kernel_counting_on_is_not_another_disc(self, machine: Machine) -> None:
        watcher = DriveWatcher(machine.scanner())
        machine.put_in()
        watcher.poll()
        machine.disc = "8"
        assert self.kinds(watcher) == []

    def test_a_disc_changed_while_it_was_looked_at_is_looked_at_again(self, machine: Machine) -> None:
        machine.put_in()
        answers = [DriveEntry("sr0", MODEL, "7", "FOXTAIL"), DriveEntry("sr0", MODEL, "8", "NEXT")]
        scanner = LinuxScanner(
            drives=lambda: [answers.pop(0) if len(answers) > 1 else answers[0]],
            mounts=lambda: machine.mounts, music=lambda _device: False, clock=lambda: 1.0,
        )
        assert scanner.scan()[0].settling
        assert scanner.scan()[0].has_media


class TestEject:
    @pytest.fixture
    def albums(self) -> list[bool]:
        """Each time the drive was told to open: was that for an album?"""
        return []

    @pytest.fixture
    def tray(self, monkeypatch, albums) -> list:
        """What the drive says each time it is asked to open: an error, or nothing."""
        says: list = []

        def open_the_tray(_device: str, an_album: bool = False) -> None:
            albums.append(an_album)
            if says and (error := says.pop(0)):
                raise error

        monkeypatch.setattr(linux_ask, "open_the_tray", open_the_tray)
        return says

    def test_let_go_then_opened(self, machine: Machine, tray, albums) -> None:
        machine.put_in()
        assert machine.scanner().eject_media("/media/ann/FOXTAIL")
        assert machine.asked == ["unmount /dev/sr0"]
        assert albums == [False]

    def test_an_album_is_only_opened(self, machine: Machine, tray, albums) -> None:
        machine.disc = "7"
        assert machine.scanner().eject_media("/dev/sr0")
        assert machine.asked == []
        assert albums == [True]

    def test_one_that_is_mounted_in_a_second_place_stays_in(self, machine: Machine, tray, albums) -> None:
        machine.put_in()
        elsewhere = Mount("2", "sr0", "/mnt/theirs", "udf")

        def unmount(device: str) -> None:
            machine.asked.append(f"unmount {device}")
            machine.mounts = [elsewhere]

        machine.unmount = unmount
        assert not machine.scanner().eject_media("/media/ann/FOXTAIL")
        assert machine.mounts == [elsewhere]
        assert albums == []

    def test_a_busy_one_is_asked_again_and_then_the_truth_is_told(self, machine: Machine, tray) -> None:
        machine.disc = "7"
        tray[:] = [OSError(errno.EBUSY, "busy")] * 2
        assert machine.scanner().eject_media("/dev/sr0")
        tray[:] = [OSError(errno.EBUSY, "busy")] * 20
        assert not machine.scanner().eject_media("/dev/sr0")

    @pytest.mark.parametrize("mount", ["", "/home/ann/films"])
    def test_a_folder_has_no_drive(self, machine: Machine, tray, mount: str) -> None:
        assert not machine.scanner().eject_media(mount)


@linux_only
class TestOpeningTheTray:
    """As a drive answers on Linux 6.8. The system has locked its door behind the disc."""

    @pytest.fixture
    def drive(self, monkeypatch):
        import fcntl

        drive = SimpleNamespace(locked=True, others=False, no=None, out=False, asked=[])

        def ioctl(_handle, request, _argument):
            if drive.no is not None:
                raise drive.no
            if request == linux_ask._CDROM_LOCKDOOR:
                if drive.others:
                    raise OSError(errno.EBUSY, "busy")
                drive.locked = False
            elif drive.locked:
                return 2
            else:
                drive.out = True
            return 0

        def command(_device: str, words: bytes, _size: int) -> None:
            drive.asked.append(tuple(words))

        monkeypatch.setattr(linux_ask, "_open", lambda *_how: os.open("/dev/null", os.O_RDONLY))
        monkeypatch.setattr(fcntl, "ioctl", ioctl)
        monkeypatch.setattr(linux_ask, "_command", command)
        return drive

    @pytest.mark.parametrize("an_album", [True, False])
    def test_the_kernel_does_it(self, drive, an_album) -> None:
        linux_ask.open_the_tray("/dev/sr0", an_album=an_album)
        assert drive.out
        assert drive.asked == []

    def test_a_disc_that_another_program_reads_stays_in(self, drive) -> None:
        drive.others = True
        with pytest.raises(OSError, match="busy"):
            linux_ask.open_the_tray("/dev/sr0")
        assert not drive.out
        assert drive.asked == []

    def test_gnome_keeps_a_hand_on_every_album(self, drive) -> None:
        # Then the kernel does not do it, and the drive is asked itself.
        drive.others = True
        linux_ask.open_the_tray("/dev/sr0", an_album=True)
        assert drive.asked == [(0x1E, 0, 0, 0, 0, 0), (0x1B, 0, 0, 0, 2, 0)]

    @pytest.mark.parametrize("an_album", [True, False])
    def test_nobody_may(self, drive, an_album) -> None:
        drive.no = PermissionError(errno.EACCES, "no")
        with pytest.raises(PermissionError):
            linux_ask.open_the_tray("/dev/sr0", an_album=an_album)
        assert drive.asked == []


# From /proc/self/mountinfo on Ubuntu 24.04, with one name made harder.
MOUNTS = """\
28 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw,errors=remount-ro
249 28 11:0 / /media/ann/THE\\040LONG\\040ONE ro,nosuid,nodev,relatime shared:408 - iso9660 /dev/sr0 ro,uid=1000
250 28 11:0 /EXTRAS /srv/extras ro,relatime shared:408 - iso9660 /dev/sr0 ro,uid=1000
387 28 7:3 / /media/ann/DVDTEST1 ro,nosuid,nodev,relatime shared:409 - udf /dev/loop3 ro,uid=1000
51 28 0:42 / /run/user/1000/gvfs rw,nosuid,nodev,relatime shared:500 - fuse.gvfsd-fuse gvfsd-fuse rw
60 28 8:17 / /media/ann/Backup rw,relatime shared:501 - ext4 /dev/sdb1 rw
"""


def test_only_discs_are_taken_from_the_list_of_mounts() -> None:
    names = {"11:0": "sr0", "7:3": "loop3"}
    found = linux_drives.understand_mounts(MOUNTS, names.__getitem__)
    assert [(mount.name, mount.folder, mount.filesystem) for mount in found] == [
        ("sr0", "/media/ann/THE LONG ONE", "iso9660"),
        ("loop3", "/media/ann/DVDTEST1", "udf"),
    ]


def test_a_desktops_own_folder_for_an_album_is_the_drive() -> None:
    assert linux_drives.drive_of(Path("/run/user/1000/gvfs/cdda:host=sr1")).endswith("/dev/sr1")
    assert linux_drives.drive_of(Path("/home/ann/films")) == ""


def test_the_name_of_a_disc_is_not_the_name_of_its_folder(tmp_path, monkeypatch) -> None:
    (tmp_path / "sr0").mkdir()
    (tmp_path / "sr0" / "dev").write_text("11:0\n")
    monkeypatch.setattr(linux_drives, "_BLOCK", tmp_path)
    monkeypatch.setattr(linux_drives, "_read", lambda path: {
        "dev": "11:0", "b11:0": "I:1\nE:ID_FS_LABEL=A_B\nE:ID_FS_LABEL_ENC=A\\x20B\\xc3\\xa9\nG:seat"
    }.get(path.name, ""))
    assert linux_drives.label_of("sr0") == "A Bé"


class TestALockedDvdTheDriveKeepsToItself:
    """Such a drive hands over no scrambled sector to know the disc by."""

    @pytest.fixture
    def film(self, tmp_path, monkeypatch) -> Path:
        monkeypatch.setattr(linux_drives.sys, "platform", "linux")
        monkeypatch.setattr(
            linux_drives, "system_mounts",
            lambda: [Mount("1", "sr0", os.path.realpath(tmp_path), "udf")],
        )
        path = tmp_path / "VTS_01_1.VOB"
        path.write_bytes(b"\0" * 8192)
        return path

    @pytest.mark.parametrize(("says_css", "can_be_read", "locked"), [
        (True, False, True), (True, True, False), (False, False, False),
    ])
    def test_the_disc_says_so(self, film, monkeypatch, says_css, can_be_read, locked) -> None:
        monkeypatch.setattr(linux_ask, "says_css", lambda _device: says_css)
        if not can_be_read:
            def refuse(*_how, **_more):
                raise OSError(errno.EIO, "Input/output error")
            monkeypatch.setattr(Path, "open", refuse)
        assert linux_drives.film_is_withheld(film.parent, [film]) is locked

    def test_a_folder_on_a_hard_disk_has_no_drive_to_ask(self, film, monkeypatch) -> None:
        monkeypatch.setattr(linux_drives, "system_mounts", lambda: [])
        assert not linux_drives.film_is_withheld(film.parent, [film])


@linux_only
class TestLinuxItself:
    def test_it_lists_what_the_kernel_lists(self) -> None:
        there = sorted(path.name for path in Path("/sys/block").glob("sr*"))
        assert sorted(entry.name for entry in linux_drives.system_drives()) == there

    def test_a_scan_is_quick_and_finds_no_disc_in_a_folder(self, tmp_path) -> None:
        (tmp_path / "BDMV").mkdir()
        drives = SystemScanner().scan()
        assert all(drive.device.startswith("/dev/sr") for drive in drives)

    def test_every_disc_it_says_is_mounted_is_a_folder(self) -> None:
        assert all(os.path.isdir(mount.folder) for mount in linux_drives.system_mounts())

    def test_a_drive_that_is_not_there_does_not_open(self) -> None:
        assert not SystemScanner().eject_media("/dev/sr99")

    def test_udisks_that_is_missing_is_not_a_no(self, monkeypatch) -> None:
        monkeypatch.setenv("PATH", "/nowhere")
        with pytest.raises(linux_ask.NoUdisks):
            linux_ask.udisks("status")

    @pytest.mark.parametrize(("does", "means"), [
        ("kill -SEGV $$", linux_ask.NoUdisks),
        ("echo 'Error connecting to the udisks daemon' >&2; exit 1", linux_ask.NoUdisks),
        ("echo 'org.freedesktop.UDisks2.Error.NotAuthorizedCanObtain' >&2; exit 1", linux_ask.NotAllowed),
        ("echo 'something else' >&2; exit 1", linux_ask.WouldNot),
    ])
    def test_what_udisksctl_says_or_does_not(self, monkeypatch, tmp_path, does, means) -> None:
        program = tmp_path / "udisksctl"
        program.write_text(f"#!/bin/sh\n{does}\n")
        program.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
        with pytest.raises(means):
            linux_ask.udisks("status")
        # And the same when the helper asks for an image to be opened.
        system = linux_images._Udisks()
        assert system.attach(tmp_path / "film.iso") is None
        assert system.why is means
