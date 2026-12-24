"""A Mac's disc drives, without one.

The scanner is handed the answers a Mac would give, one state after another:
an empty drive, a disc being read, a disc mounted and still filling up, a disc
that never mounts, one that comes out. The two questions put to the real
system are asked here too, on a Mac, because they answer with or without a
drive attached. What no test here can say is how a real drive behaves.
"""

from __future__ import annotations

import sys

import pytest

from wti_player.optical import mac_drives
from wti_player.optical.drives import DriveEventKind, DriveWatcher, OpticalDrive
from wti_player.optical.mac_drives import DriveEntry, MacScanner, Mount, best_mount, mounts_of

DRIVE = "drive-1a2b"
NAME = "HL-DT-ST BDDVDRW UH12NS30"


class Machine:
    """A Mac with one drive, and a clock that only moves when somebody waits."""

    def __init__(self) -> None:
        self.disc = ""
        self.mounts: list[Mount] = []
        self.now = 100.0
        self.looks: list[object] = []
        self.listing: object = ("BDMV", "CERTIFICATE")
        self.plugged_in = True

    def scanner(self) -> MacScanner:
        return MacScanner(
            drives=lambda: [DriveEntry(DRIVE, NAME, self.disc)] if self.plugged_in else [],
            mounts=lambda: list(self.mounts),
            look=self.look,
            clock=lambda: self.now,
            sleep=self.sleep,
        )

    def look(self, _folder: str) -> object:
        return self.looks.pop(0) if self.looks else self.listing

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def put_in(self, name: str = "FOXTAIL", disc: str = "disk4") -> None:
        self.disc = disc
        self.mounts = [Mount(f"/dev/{disc}", f"/Volumes/{name}", "udf")]

    def take_out(self) -> None:
        self.disc, self.mounts = "", []


@pytest.fixture
def machine() -> Machine:
    return Machine()


class TestStates:
    def test_an_empty_drive(self, machine: Machine) -> None:
        (drive,) = machine.scanner().scan()
        assert (drive.has_media, drive.unreadable, drive.settling) == (False, False, False)
        assert drive.describe() == f"{NAME} · empty"

    def test_a_disc_being_read_is_not_an_empty_drive_or_a_bad_disc(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.disc = "disk4"
        (drive,) = scanner.scan()
        assert drive.settling
        assert not drive.has_media
        assert drive.describe() == f"{NAME} · reading the disc"

    def test_one_that_never_mounts_is_called_unreadable_in_the_end(self, machine: Machine) -> None:
        scanner = machine.scanner()
        machine.disc = "disk4"
        scanner.scan()
        machine.now += mac_drives.SPIN_UP_SECONDS + 1
        (drive,) = scanner.scan()
        assert drive.unreadable
        # And the clock starts again for the next disc.
        machine.disc = "disk5"
        assert scanner.scan()[0].settling

    def test_a_mounted_disc_has_its_folder_and_its_name(self, machine: Machine) -> None:
        machine.put_in()
        (drive,) = machine.scanner().scan()
        assert drive.has_media
        assert (drive.mount, drive.label, drive.filesystem) == ("/Volumes/FOXTAIL", "FOXTAIL", "udf")


class TestSettling:
    def test_tracks_that_are_still_arriving_are_waited_for(self, machine: Machine) -> None:
        machine.put_in("Audio CD")
        machine.looks = [("1",), ("1", "2"), ("1", "2"), ("1", "2", "3")]
        machine.listing = ("1", "2", "3")
        started = machine.now
        assert machine.scanner().scan()[0].has_media
        # Three changes, then four looks the same: the last change is one of them.
        assert machine.now - started == pytest.approx(6 * mac_drives.LOOK_PAUSE)

    def test_one_that_never_stops_changing_is_taken_up_next_time(self, machine: Machine) -> None:
        machine.put_in()
        scanner = machine.scanner()
        machine.looks = [(n,) for n in range(1000)]
        (drive,) = scanner.scan()
        assert drive.settling
        assert not drive.has_media
        machine.looks = []
        assert scanner.scan()[0].has_media

    def test_a_disc_already_called_ready_is_not_looked_at_again(self, machine: Machine) -> None:
        machine.put_in()
        scanner = machine.scanner()
        scanner.scan()
        before = machine.now
        assert scanner.scan()[0].has_media
        assert machine.now == before


class TestComingAndGoing:
    def events(self, watcher: DriveWatcher) -> list[tuple[DriveEventKind, str]]:
        return [(event.kind, event.drive.mount) for event in watcher.poll()]

    def test_in_out_and_in_again(self, machine: Machine) -> None:
        watcher = DriveWatcher(machine.scanner())
        assert self.events(watcher) == [(DriveEventKind.APPEARED, "")]
        machine.disc = "disk4"
        assert self.events(watcher) == []
        machine.put_in()
        assert self.events(watcher) == [(DriveEventKind.INSERTED, "/Volumes/FOXTAIL")]
        found = watcher.find("/Volumes/FOXTAIL")
        assert found is not None
        assert found.device == DRIVE
        machine.take_out()
        # Named by where the disc was, or the window cannot tell it was its own.
        assert self.events(watcher) == [(DriveEventKind.EJECTED, "/Volumes/FOXTAIL")]
        machine.put_in("SECOND")
        assert self.events(watcher) == [(DriveEventKind.INSERTED, "/Volumes/SECOND")]

    def test_two_audio_cds_have_the_same_name_and_are_two_discs(self, machine: Machine) -> None:
        machine.put_in("Audio CD")
        watcher = DriveWatcher(machine.scanner())
        watcher.poll()
        machine.take_out()
        watcher.poll()
        machine.put_in("Audio CD", disc="disk5")
        assert self.events(watcher) == [(DriveEventKind.INSERTED, "/Volumes/Audio CD")]

    def test_a_drive_that_is_unplugged_goes(self, machine: Machine) -> None:
        machine.put_in()
        watcher = DriveWatcher(machine.scanner())
        watcher.poll()
        machine.plugged_in = False
        assert self.events(watcher) == [(DriveEventKind.REMOVED, "/Volumes/FOXTAIL")]

    def test_the_window_opens_it_and_goes_home_when_it_leaves(
        self, qapp, machine: Machine, feature_disc
    ) -> None:
        from wti_player.engine.fake import FakeEngine, simple_disc
        from wti_player.optical.reader import ImmediateReader
        from wti_player.ui.main_window import MainWindow

        class NoPad:
            available = False

        watcher = DriveWatcher(machine.scanner())
        engine = FakeEngine(simple_disc())
        window = MainWindow(engine, watcher=watcher, gamepad=NoPad(), reader=ImmediateReader())
        try:
            machine.disc = "disk4"
            machine.mounts = [Mount("/dev/disk4", str(feature_disc), "udf")]
            window.poll_drives()
            assert window.stack.currentWidget() is window.player_page
            machine.take_out()
            window.poll_drives()
            assert window.stack.currentWidget() is window.welcome
        finally:
            window.close()


class TestWhichMountIsWhich:
    def test_a_disc_is_itself_and_its_parts_and_nothing_else(self) -> None:
        mounts = [
            Mount("/dev/disk4", "/Volumes/A", "udf"),
            Mount("/dev/disk4s1s2", "/Volumes/B", "hfs"),
            Mount("/dev/disk41", "/Volumes/C", "apfs"),
            Mount("devfs", "/dev", "devfs"),
        ]
        assert [mount.folder for mount in mounts_of("disk4", mounts)] == ["/Volumes/A", "/Volumes/B"]

    def test_the_part_with_the_film_on_it(self, tmp_path) -> None:
        (tmp_path / "b" / "BDMV").mkdir(parents=True)
        (tmp_path / "a").mkdir()
        parts = [Mount("disk4s1", str(tmp_path / "a"), "hfs"), Mount("disk4", str(tmp_path / "b"), "udf")]
        assert best_mount(parts) is parts[1]
        assert best_mount([]) is None

    def test_an_album_with_a_part_for_computers_is_an_album(self, tmp_path) -> None:
        for name in ("data", "Audio CD"):
            (tmp_path / name).mkdir()
        data = Mount("disk4s2", str(tmp_path / "data"), "hfs")
        assert best_mount([data, Mount("disk4", str(tmp_path / "Audio CD"), "cddafs")]) is not data
        (tmp_path / "Audio CD" / ".TOC.plist").write_bytes(b"")
        assert best_mount([data, Mount("disk4", str(tmp_path / "Audio CD"), "")]) is not data


def test_a_windows_drive_is_still_known_by_its_letter() -> None:
    drive = OpticalDrive(mount="E:\\", has_media=True, label="FILM")
    assert drive.key == "E:\\"
    assert drive.describe() == "E:\\ · FILM"


def test_a_drives_name_is_tidied() -> None:
    assert mac_drives._drive_name({"Vendor Name": "HL-DT-ST", "Product Name": "BDDVDRW  UH12NS30 "}) == NAME
    assert mac_drives._drive_name(None) == ""


@pytest.mark.skipif(sys.platform != "darwin", reason="asks macOS itself")
class TestTheRealSystem:
    def test_the_list_of_mounted_disks_matches_the_mount_command(self) -> None:
        import subprocess

        ours = {(mount.device, mount.folder) for mount in mac_drives.system_mounts()}
        theirs = subprocess.run(["/sbin/mount"], capture_output=True, text=True, check=True).stdout
        assert ("/", ) == tuple(folder for _device, folder in ours if folder == "/")
        for line in theirs.splitlines():
            if line.startswith("/dev/") and " on /System/Volumes/Data " in line:
                assert (line.split(" on ")[0], "/System/Volumes/Data") in ours

    def test_the_hardware_list_is_read_the_way_a_disc_drive_would_be(self) -> None:
        # Any Mac has a disk, and it sits in the list the way a drive does:
        # a device with a name, and under it the media with its BSD name.
        disks = mac_drives._Hardware().drives(b"IOBlockStorageDevice")
        assert disks
        assert any(disk.disc.startswith("disk") for disk in disks)
        assert all(disk.key.startswith("drive-") for disk in disks)

    def test_asking_for_disc_drives_never_fails(self) -> None:
        assert isinstance(mac_drives.system_drives(), list)

