"""The names an audio CD carries, from the bytes a drive hands over.

The bytes are made here by the layout in MMC-3, Annex J. No real drive has
been asked.
"""

from __future__ import annotations

import binascii
import ctypes
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from wti_player.optical import mac_audio_cd, mac_cd_text
from wti_player.optical.identify import identify

from .test_mac_discs import a_window, audio_cd


def packs(kind: int, names: list[str], *, first: int, language: int = 0, code: str = "latin-1") -> list[bytes]:
    """``names`` for the disc and then each track, cut into packs as a disc has them."""
    wide = code in ("cp932", "cp949")
    step = 2 if wide else 1
    letters: list[tuple[int, int, bytes]] = []
    for track, name in enumerate(names):
        data = name.encode(code) + b"\0" * step
        letters += [(track, at, data[at * step : at * step + step]) for at in range(len(data) // step)]
    out = []
    room = 12 // step
    for number, at in enumerate(range(0, len(letters), room)):
        piece = letters[at : at + room]
        track, place, _ = piece[0]
        body = bytes([kind, track, first + number, (0x80 if wide else 0) | language << 4 | min(place, 15)])
        body += b"".join(letter for _, _, letter in piece).ljust(12, b"\0")
        out.append(body + (binascii.crc_hqx(body, 0) ^ 0xFFFF).to_bytes(2, "big"))
    return out


def sizes(code: int, first: int) -> bytes:
    body = bytes([0x8F, 0, first, 0, code, 1, 3, 0]) + b"\0" * 8
    return body + (binascii.crc_hqx(body, 0) ^ 0xFFFF).to_bytes(2, "big")


def answer(*pieces: bytes) -> bytes:
    body = b"".join(pieces)
    return (len(body) + 2).to_bytes(2, "big") + b"\0\0" + body


TITLES = ["Harbour Lights", "Slow Tide", "A Rather Long Name For One Song", "3 AM"]


def test_names_run_from_one_pack_into_the_next() -> None:
    titles = packs(0x80, TITLES, first=0)
    said = mac_cd_text.understand(
        answer(*titles, *packs(0x81, ["The Quiet Ones", "Ana Ruiz", "\t", "Sam Poe"], first=len(titles)))
    )
    assert said.album == "Harbour Lights"
    assert said.artist == "The Quiet Ones"
    assert [said.titles[n] for n in (1, 2, 3)] == TITLES[1:]
    # A tab says "the same as the one before".
    assert [said.performers[n] for n in (1, 2, 3)] == ["Ana Ruiz", "Ana Ruiz", "Sam Poe"]


def test_only_the_discs_first_language_is_read() -> None:
    said = mac_cd_text.understand(
        answer(*packs(0x80, ["Night", "One"], first=0), *packs(0x80, ["Nacht", "Eins"], first=0, language=1))
    )
    assert said.titles == {0: "Night", 1: "One"}


def test_a_japanese_disc_is_read_as_japanese() -> None:
    said = mac_cd_text.understand(
        answer(*packs(0x80, ["夜の港Ⅱ", "髙橋①"], first=0, code="cp932"), sizes(0x80, 3))
    )
    assert said.titles == {0: "夜の港Ⅱ", 1: "髙橋①"}


@pytest.mark.parametrize("told", [(), (sizes(0x81, 3),)])
def test_letters_nobody_can_name_leave_the_tracks_their_numbers(told) -> None:
    # A Korean disc, and one whose word about its letters was misread.
    assert mac_cd_text.understand(answer(*packs(0x80, ["사랑", "아침"], first=0, code="cp949"), *told)).titles == {}


def test_letters_nobody_can_name_one_byte_at_a_time() -> None:
    korean = ["사랑".encode("cp949").decode("latin-1")]
    assert mac_cd_text.understand(answer(*packs(0x80, korean, first=0), sizes(0x81, 1))).titles == {}


@pytest.mark.parametrize("told", [(), (sizes(0x00, 9),), (sizes(0x01, 9),)])
def test_a_windows_programs_curly_marks_are_read(told) -> None:
    # The second has a byte that means nothing, and a bell.
    names = ["Don’t Stop – Live".encode("cp1252").decode("latin-1"), "Æ\x81ther\x07"]  # noqa: RUF001
    pieces = packs(0x80, names, first=0)
    assert mac_cd_text.understand(answer(*pieces, *told)).titles == {0: "Don’t Stop – Live", 1: "Æther"}  # noqa: RUF001


def test_a_disc_written_on_a_mac_is_read() -> None:
    pieces = packs(0x80, ["Für Elise", "夜　想曲"], first=0, code="utf-8")
    assert mac_cd_text.understand(answer(*pieces, sizes(0x42, 9))).titles == {0: "Für Elise", 1: "夜　想曲"}


def test_a_name_is_no_longer_than_a_name_is() -> None:
    said = mac_cd_text.understand(answer(*packs(0x81, ["W" * 2000], first=0)))
    assert said.artist == "W" * 160


@pytest.mark.parametrize(("lost", "left"), [(1, {0: "Album"}), (2, {0: "Album", 1: "First Song"})])
def test_the_same_as_a_track_that_was_lost_is_nothing(lost: int, left: dict[int, str]) -> None:
    pieces = packs(0x80, ["Album", "First Song", "A second, different long song", "\t"], first=0)
    said = mac_cd_text.understand(answer(*pieces[:lost], *pieces[lost + 1 :]))
    assert said.titles == left


def test_a_pack_that_was_misread_costs_only_the_names_in_it() -> None:
    pieces = packs(0x80, TITLES, first=0)
    broken = bytearray(pieces[3])  # "ng Name For ", in the middle of track 2
    broken[6] ^= 0xFF
    said = mac_cd_text.understand(answer(*pieces[:3], bytes(broken), *pieces[4:]))
    assert said.titles[0] == TITLES[0]
    assert said.titles[1] == TITLES[1]
    assert 2 not in said.titles
    assert said.titles[3] == TITLES[3]


@pytest.mark.parametrize("nothing", [b"", b"\0\2\0\0", b"\0\2", b"\xff\xff\0\0" + b"\1" * 7, bytes(400)])
def test_nothing_and_nonsense_name_nothing(nothing) -> None:
    said = mac_cd_text.understand(nothing)
    assert (said.titles, said.performers, said.album, said.artist) == ({}, {}, "", "")


@pytest.mark.skipif(sys.platform != "darwin", reason="only a Mac is asked this way")
class TestAskingTheDrive:
    def test_the_question_is_the_one_apples_header_describes(self, monkeypatch) -> None:
        import fcntl

        assert ctypes.sizeof(mac_cd_text._ReadToc) == 24
        assert mac_cd_text._ReadToc.length.offset == 14
        assert mac_cd_text._ReadToc.buffer.offset == 16
        opened: list[str] = []
        monkeypatch.setattr(mac_cd_text.os, "open", lambda path, _flags: opened.append(path) or 7)
        monkeypatch.setattr(mac_cd_text.os, "close", lambda _handle: None)
        reply = answer(*packs(0x80, ["Night", "One"], first=0))

        def ioctl(_handle, request, ask) -> int:
            assert (request, ask.format, ask.length) == (0xC0186464, 5, 0xFFFE)
            ctypes.memmove(ask.buffer, reply, len(reply))
            ask.length = len(reply)
            return 0

        monkeypatch.setattr(fcntl, "ioctl", ioctl)
        assert mac_cd_text.read("/dev/disk4").titles == {0: "Night", 1: "One"}
        assert opened == ["/dev/rdisk4"]

    def test_something_that_is_no_cd_says_no_and_nothing_breaks(self) -> None:
        assert mac_cd_text.read("/dev/disk999").titles == {}
        assert mac_cd_text.read("/dev/null").titles == {}

    def test_a_drive_that_does_not_answer_keeps_nobody_waiting(self, monkeypatch) -> None:
        import fcntl

        answered = threading.Event()
        monkeypatch.setattr(mac_cd_text.os, "open", lambda _path, _flags: 7)
        monkeypatch.setattr(mac_cd_text.os, "close", lambda _handle: None)
        monkeypatch.setattr(fcntl, "ioctl", lambda *_: answered.wait(30))
        monkeypatch.setattr(mac_cd_text, "_PATIENCE_SECONDS", 0.2)
        began = time.monotonic()
        try:
            assert mac_cd_text.read("/dev/disk4") == mac_cd_text.CdText()
            assert time.monotonic() - began < 15
        finally:
            answered.set()
            # It closes its handle next, and must not find the real ``close``.
            for thread in threading.enumerate():
                if thread.name == "goldwing-cd-text":
                    thread.join(10)

    def test_an_ordinary_folder_is_in_no_drive(self, tmp_path: Path) -> None:
        assert mac_audio_cd.device_of(tmp_path) == ""

    def test_the_album_page_says_what_the_disc_does(self, qapp, tmp_path, monkeypatch) -> None:
        root = audio_cd(tmp_path / "Audio CD", [30, 40])
        monkeypatch.setattr(mac_audio_cd, "device_of", lambda _root: "/dev/disk4")
        monkeypatch.setattr(
            mac_cd_text,
            "read",
            lambda _device: mac_cd_text.CdText({0: "Harbour Lights", 2: "Slow Tide"}, {0: "The Quiet Ones"}),
        )
        read = identify(root, label="Audio CD")
        assert read.display_name == "Harbour Lights"
        assert [title.name for title in read.titles] == ["Track 1", "Slow Tide"]
        window, _engine = a_window()
        try:
            window.open_path(root)
            assert window.audio_cd._album.text() == "Harbour Lights"
            assert window.audio_cd._artist.text() == "The Quiet Ones"
            assert window._play_next_track()
            assert window.now_playing() == ("Slow Tide", "The Quiet Ones")
        finally:
            window.close()

    def test_the_window_is_called_what_the_album_is(self, qapp, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(mac_audio_cd, "device_of", lambda _root: "/dev/disk4")
        said = mac_cd_text.CdText({0: "Harbour Lights"})
        monkeypatch.setattr(mac_cd_text, "read", lambda _device: said)
        titles = []
        for folder, names in (("Audio CD", None), ("Swan Lake", ["Introduction", "Waltz"]), ("Disc", None)):
            window, _engine = a_window()
            try:
                window.open_path(audio_cd(tmp_path / folder, [30, 40], names=names))
                titles.append(window.windowTitle().split(" · ")[0])
            finally:
                window.close()
            if names:
                said = mac_cd_text.CdText()
        assert titles == ["Harbour Lights", "Swan Lake", "Audio CD"]

    @pytest.mark.parametrize(
        ("file", "shown"),
        [
            ("1 ...Baby One More Time.aiff", "...Baby One More Time"),
            ("8 .38 Special.aiff", ".38 Special"),
            ("2 Either:Or.aiff", "Either/Or"),
            ("12 99 Luftballons.aiff", "99 Luftballons"),
            ("3 3.aiff", "3"),
            ("4.aiff", "Track 1"),
            ("5 .aiff", "Track 1"),
            ("6 Audio Track.aiff", "Track 1"),
        ],
    )
    def test_a_tracks_name_is_whole_and_as_finder_shows_it(self, file: str, shown: str) -> None:
        assert mac_audio_cd.track_name(Path(file), 0) == shown

    def test_an_albums_slash_comes_back(self, tmp_path) -> None:
        # A Mac keeps the slash of a name as a colon in the folder's name.
        root = audio_cd(tmp_path / "Disc", [30, 40], names=["Hells Bells", "Shoot to Thrill"])
        read = identify(root, label="AC:DC Live")
        assert (read.label, read.album, read.display_name) == ("AC/DC Live",) * 3

    @pytest.mark.parametrize(
        "said",
        [
            {0: "SWAN LK", 1: "TRACK 01", 2: "TRACK 02"},
            {number: name.encode("cp1251").decode("latin-1") for number, name in enumerate(["Лебединое озеро", "Вальс"])},
        ],
    )
    def test_names_the_mac_knew_are_kept(self, tmp_path, monkeypatch, said) -> None:
        # Somebody named this disc in Music.
        root = audio_cd(tmp_path / "Лебединое озеро", [30, 40], names=["Вступление", "Вальс"])
        monkeypatch.setattr(mac_audio_cd, "device_of", lambda _root: "/dev/disk4")
        monkeypatch.setattr(mac_cd_text, "read", lambda _device: mac_cd_text.CdText(said, {0: "?"}))
        read = identify(root, label="Лебединое озеро")
        assert (read.display_name, read.artist) == ("Лебединое озеро", "")
        assert [title.name for title in read.titles] == ["Вступление", "Вальс"]

    @pytest.mark.parametrize("form", ["NFC", "NFD"])
    @pytest.mark.parametrize("word", ["Piste audio", "Zvuková stopa", "Ses İzi", "オーディオトラック", "Pista d’àudio"])  # noqa: RUF001
    def test_a_track_no_mac_knows_is_unnamed_in_any_language(self, tmp_path, monkeypatch, word, form) -> None:
        root = audio_cd(tmp_path / "CD", [30, 40], names=[unicodedata.normalize(form, word)] * 2)
        monkeypatch.setattr(mac_audio_cd, "device_of", lambda _root: "/dev/disk4")
        monkeypatch.setattr(mac_cd_text, "read", lambda _device: mac_cd_text.CdText({1: "Slow Tide"}))
        assert [title.name for title in identify(root).titles] == ["Slow Tide", "Track 2"]
