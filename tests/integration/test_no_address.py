"""Nothing on a disc can make the engine fetch an address.

Each file here is a streaming playlist wearing the name of something Goldwing
plays, and the address in it is a listener on this machine. FFmpeg knows such
a list by what is in it, whatever it is called, and fetches what it names. libvlc
has a reader of its own for one kind, Adobe's, that is asked before any other.
"""

from __future__ import annotations

import base64
import shutil
import socket
import struct
import threading
import zlib
from pathlib import Path

import pytest

from tests.integration.test_vlc_engine import wait_for_playing, wait_until
from tests.rest import rest
from wti_player import repairs
from wti_player.engine.base import MediaTarget, PlaybackState

pytestmark = [
    pytest.mark.engine,
    pytest.mark.skipif(
        not repairs.ON, reason="the repairs are off, so the engine still guesses at files"
    ),
]

DONE = (PlaybackState.ERROR, PlaybackState.ENDED, PlaybackState.STOPPED)


class _Listener:
    def __init__(self) -> None:
        self.asked: list[bytes] = []
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = self._socket.getsockname()[1]
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        while True:
            try:
                caller, _where = self._socket.accept()
            except OSError:
                return
            with caller:
                caller.settimeout(2)
                try:
                    self.asked.append(caller.recv(200))
                except OSError:
                    self.asked.append(b"")

    def close(self) -> None:
        self._socket.close()

    @property
    def playlist(self) -> str:
        return (
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:0\n"
            f"#EXTINF:4,\nhttp://127.0.0.1:{self.port}/from-the-disc.ts\n#EXT-X-ENDLIST\n"
        )


    @property
    def manifest(self) -> str:
        """Adobe's kind of list, with one piece to fetch."""
        def box(name: bytes, inside: bytes) -> bytes:
            return struct.pack(">I", 8 + len(inside)) + name + inside

        segments = box(b"asrt", struct.pack(">IBIII", 0, 0, 1, 1, 2))
        pieces = box(b"afrt", struct.pack(">IIBIIQI", 0, 1000, 0, 1, 1, 0, 4000))
        table = box(
            b"abst",
            struct.pack(">IIBIQQ", 0, 1, 0, 1000, 8000, 0) + b"\0" + b"\0" + b"\0" + b"\0" + b"\0"
            + b"\1" + segments + b"\1" + pieces,
        )
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n<manifest xmlns="http://ns.adobe.com/f4m/1.0">\n'
            "<id>disc</id><mimeType>video/x-flv</mimeType><streamType>recorded</streamType>"
            "<duration>8</duration>\n"
            f'<bootstrapInfo profile="named" id="b">{base64.b64encode(table).decode()}</bootstrapInfo>\n'
            f'<media bitrate="500" bootstrapInfoId="b" url="http://127.0.0.1:{self.port}/from-the-disc"/>\n'
            "</manifest>\n"
        )


@pytest.fixture
def listener():
    made = _Listener()
    yield made
    made.close()


def silence(path: Path, *, compressed: bool = False, seconds: int = 4) -> Path:
    """A real track of nothing: a WAV, or the AIFF-C a Mac shows a CD's track as."""
    samples = b"\0" * (44_100 * 4 * seconds)
    if not compressed:
        path.write_bytes(
            b"RIFF" + struct.pack("<I", 36 + len(samples)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 2, 44_100, 176_400, 4, 16)
            + b"data" + struct.pack("<I", len(samples)) + samples
        )
        return path
    rate = b"\x40\x0e\xac\x44" + b"\0" * 6  # 44,100 as an 80-bit number
    common = struct.pack(">hIh", 2, len(samples) // 4, 16) + rate + b"sowt" + b"\0\0"
    chunks = (
        b"FVER" + struct.pack(">II", 4, 0xA2805140)
        + b"COMM" + struct.pack(">I", len(common)) + common
        + b"SSND" + struct.pack(">III", len(samples) + 8, 0, 0) + samples
    )
    path.write_bytes(b"FORM" + struct.pack(">I", 4 + len(chunks)) + b"AIFC" + chunks)
    return path


def open_and_wait(engine, target: MediaTarget) -> None:
    engine.open(target)
    wait_until(lambda: engine.state in DONE, 8)
    rest(0.5)


#: The last is the one that counts since VLC 3.0.24: its FFmpeg goes by the name
#: before it reads a list of addresses, and the others would stay quiet anyway.
@pytest.mark.parametrize(
    "name", ["01.wav", "1 Audio Track.aiff", "1 Audio Track.cdda", "a.mkv", "x", "a.m3u8"]
)
def test_a_file_that_is_really_an_address(engine, listener, tmp_path, name) -> None:
    path = tmp_path / name
    path.write_text(listener.playlist)
    open_and_wait(engine, MediaTarget.file(path))
    assert listener.asked == []


@pytest.mark.parametrize("name", ["01.wav", "1 Audio Track.aiff", "VTS_01_1.VOB"])
def test_adobes_kind_of_list_is_not_fetched_either(engine, listener, tmp_path, name) -> None:
    path = tmp_path / name
    path.write_text(listener.manifest)
    target = MediaTarget.dvd_title([path]) if name.endswith("VOB") else MediaTarget.file(path)
    engine.open(target)
    rest(3.0)
    assert listener.asked == []


#: One frame of silence each, squeezed: DTS at 48,000, and AC-3 at 44,100, which
#: is the rate libvlc knows AC-3 in a WAV by.
A_DTS_FRAME = (
    "eNqr/9fA+MfG7sPWB4wWDMzv6x+w3ZZ/+Pbf7QQGBgYFBghgXFd87/vOs9lR1zb2RE1qFlDkcBJo"
    "xSLWAlXPUOnUyiWiEbDg4+Pj/XIqHhMcGhgYiJEbDoBJCQg8VSaGhoz6a9Rfg8pfzP//MAAApuc7"
    "Bw=="
)
AN_AC3_FRAME = (
    "eNrjLlcvCHVwfsj2tfRDQ5OAgGNMzc/Pz8/Pt8Og3v+8il0CK/X4XylxCsHUj9N/PIVUGhiA4OO2"
    "27nb7tlUfLx79+4dBmTw7t27j4+PAWVv1/xcmx11bSuc2AKUZe8Fafz4+HgfUN0DZH3s5eXl/XJm"
    "II3Pz6Lo27oMrIAZbGgFUC9QZQGyVubdu3cf75cGyuZ+frYVxdILQGmIocf75ayB6hqQNcrevQv0"
    "A0g2f74pqmNngBXwgw19fLwfqPLuAWStfO/evZezAcluPz/rGoqlDkBpiKFyNhVAb75DCR+g44F+"
    "AGncV4OqLyoBrABiaL+cDVBlOYpWoPv3VIBD/r4dagitBcoygg0FKngM9OYOZH2MQMc/Pg4O+Z+f"
    "UfVlQsJj2Edng9EuAMHFkt8="
)


@pytest.mark.parametrize(("frame", "holds"), [(A_DTS_FRAME, b"dts "), (AN_AC3_FRAME, b"a52 ")])
def test_surround_sound_in_a_plain_wav_is_not_played_as_noise(engine, tmp_path, frame, holds) -> None:
    # The usual album of it: a WAV that says 16-bit samples, two channels.
    sound = zlib.decompress(base64.b64decode(frame)) * 200
    rate = 48_000 if holds == b"dts " else 44_100
    path = tmp_path / "01.wav"
    path.write_bytes(
        b"RIFF" + struct.pack("<I", 36 + len(sound)) + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 2, rate, rate * 4, 4, 16)
        + b"data" + struct.pack("<I", len(sound)) + sound
    )
    engine.open(MediaTarget.file(path))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.position_ms > 500), engine.state
    tracks = engine._player.get_media().tracks_get()
    assert [track.codec.to_bytes(4, "little") for track in tracks] == [holds]


def test_a_wav_that_holds_mp3_plays(engine, tmp_path) -> None:
    # One frame of silence: MPEG-1 layer 3, 128 kbit/s, 44,100, two channels.
    frame = b"\xff\xfb\x90\x00" + b"\0" * 413
    sound = frame * 150
    form = struct.pack("<HHIIHHHHIHHH", 0x55, 2, 44_100, 16_000, 1, 0, 12, 1, 2, 417, 1, 1393)
    path = tmp_path / "01.wav"
    path.write_bytes(
        b"RIFF" + struct.pack("<I", 20 + len(form) + len(sound)) + b"WAVEfmt "
        + struct.pack("<I", len(form)) + form + b"data" + struct.pack("<I", len(sound)) + sound
    )
    engine.open(MediaTarget.file(path))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.position_ms > 500), engine.state


def test_a_dvds_video_that_is_really_an_address(engine, listener, tmp_path) -> None:
    path = tmp_path / "VTS_01_1.VOB"
    path.write_text(listener.playlist)
    open_and_wait(engine, MediaTarget.dvd_title([path, path]))
    assert listener.asked == []


@pytest.mark.parametrize("name", [MediaTarget.blu_ray, MediaTarget.dvd])
def test_an_image_that_is_really_an_address(engine, listener, tmp_path, name) -> None:
    path = tmp_path / "disc.iso"
    path.write_text(listener.playlist)
    open_and_wait(engine, name(path))
    assert engine.state in DONE
    assert listener.asked == []


@pytest.mark.media
def test_a_blu_ray_whose_film_is_really_an_address(
    engine, listener, feature_disc, tmp_path
) -> None:
    disc = tmp_path / "disc"
    shutil.copytree(feature_disc, disc)
    for film in disc.rglob("*.m2ts"):
        film.write_text(listener.playlist)
    engine.open(MediaTarget.blu_ray(disc))
    rest(3.0)
    assert listener.asked == []


def test_what_lies_beside_a_track_is_left_alone(engine, listener, tmp_path) -> None:
    track = silence(tmp_path / "01.wav")
    for ending in (".srt", ".ass", ".idx", ".sub", ".txt", ".cdg"):
        track.with_suffix(ending).write_text(listener.playlist)
    engine.open(MediaTarget.file(track))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.position_ms > 0)
    rest(1.0)
    assert listener.asked == []


@pytest.mark.parametrize(
    ("name", "compressed"), [("01.wav", False), ("1 Audio Track.aiff", True)]
)
def test_a_real_track_still_plays_and_seeks(engine, tmp_path, name, compressed) -> None:
    engine.open(MediaTarget.file(silence(tmp_path / name, compressed=compressed)))
    assert wait_for_playing(engine)
    assert wait_until(lambda: engine.duration_ms == 4000), engine.duration_ms
    engine.seek(2500)
    assert wait_until(lambda: engine.position_ms >= 2500), engine.position_ms
    assert wait_until(lambda: engine.state in DONE)
