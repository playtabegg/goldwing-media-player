"""Plays every sample disc with the Linux engine, without a window and without sound.

    python3 tools/linux/play_engine.py ENGINE FIXTURES
    python3 tools/linux/play_engine.py --locked ENGINE DISC
    python3 tools/linux/play_engine.py --start ENGINE

ENGINE is the unpacked engine, the folder that has ``vlc`` in it. FIXTURES is
what ``tools/make_fixtures.py`` writes. Each disc plays twice: once into VLC's
dummy outputs, and once into memory, where the pictures and the samples are
looked at. ``--locked`` opens one disc and says what happened, for the test
with the stand-ins in ``prove_engine.sh``.

The engine is loaded the way Goldwing has to load it: its core first, by its
full path, so that a core the system has cannot take its place. At the end the
memory of this very process is read, and every VLC and disc library in it has
to come from ENGINE.
"""

from __future__ import annotations

import argparse
import array
import ctypes
import json
import math
import os
import re
import sys
import tempfile
import time
import wave
from pathlib import Path
from urllib.parse import quote

ENDED, FAILED = 6, 7
WIDTH, HEIGHT = 320, 180
#: What may not come from anywhere but the engine.
OURS = re.compile(r"/(libvlc|lib[^/]*(bluray|dvd|aacs|bdplus|mmbd|udfread))[^/]*$|_plugin\.so", re.IGNORECASE)

LOCK = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
UNLOCK = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
DISPLAY = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
SAMPLES = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_int64)


class Stats(ctypes.Structure):
    _fields_ = [
        ("read_bytes", ctypes.c_int), ("input_bitrate", ctypes.c_float),
        ("demux_read_bytes", ctypes.c_int), ("demux_bitrate", ctypes.c_float),
        ("demux_corrupted", ctypes.c_int), ("demux_discontinuity", ctypes.c_int),
        ("decoded_video", ctypes.c_int), ("decoded_audio", ctypes.c_int),
        ("displayed_pictures", ctypes.c_int), ("lost_pictures", ctypes.c_int),
        ("played_abuffers", ctypes.c_int), ("lost_abuffers", ctypes.c_int),
        ("sent_packets", ctypes.c_int), ("sent_bytes", ctypes.c_int), ("send_bitrate", ctypes.c_float),
    ]


def load(engine: Path) -> ctypes.CDLL:
    lib = engine / "vlc" / "lib"
    # Goldwing empties VLC_PLUGIN_PATH as well. Here it stays as it is, because
    # the engine has to hold without that.
    ctypes.CDLL(str(lib / "libvlccore.so.9"), mode=ctypes.RTLD_GLOBAL)
    vlc = ctypes.CDLL(str(lib / "libvlc.so.5"))
    pointer = ctypes.c_void_p
    for name, result, arguments in (
        ("libvlc_new", pointer, [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]),
        ("libvlc_get_version", ctypes.c_char_p, []),
        ("libvlc_get_compiler", ctypes.c_char_p, []),
        ("libvlc_media_new_location", pointer, [pointer, ctypes.c_char_p]),
        ("libvlc_media_add_option", None, [pointer, ctypes.c_char_p]),
        ("libvlc_media_get_stats", ctypes.c_int, [pointer, ctypes.POINTER(Stats)]),
        ("libvlc_media_release", None, [pointer]),
        ("libvlc_media_player_new_from_media", pointer, [pointer]),
        ("libvlc_media_player_play", ctypes.c_int, [pointer]),
        ("libvlc_media_player_stop", None, [pointer]),
        ("libvlc_media_player_release", None, [pointer]),
        ("libvlc_media_player_get_time", ctypes.c_int64, [pointer]),
        ("libvlc_media_player_get_length", ctypes.c_int64, [pointer]),
        ("libvlc_media_player_get_state", ctypes.c_int, [pointer]),
        ("libvlc_media_player_get_title_count", ctypes.c_int, [pointer]),
        ("libvlc_audio_get_track_count", ctypes.c_int, [pointer]),
        ("libvlc_video_get_spu_count", ctypes.c_int, [pointer]),
        ("libvlc_video_set_callbacks", None, [pointer, LOCK, UNLOCK, DISPLAY, pointer]),
        ("libvlc_video_set_format", None, [pointer, ctypes.c_char_p, *[ctypes.c_uint] * 3]),
        ("libvlc_audio_set_callbacks", None, [pointer, SAMPLES, *[pointer] * 5]),
        ("libvlc_audio_set_format", None, [pointer, ctypes.c_char_p, ctypes.c_uint, ctypes.c_uint]),
        ("libvlc_release", None, [pointer]),
    ):
        function = getattr(vlc, name)
        function.restype, function.argtypes = result, arguments
    return vlc


def start(vlc: ctypes.CDLL, *more: str) -> int:
    words = [b"--intf", b"dummy", b"--no-osd", b"--no-video-title-show", b"--no-metadata-network-access",
             *(word.encode() for word in more)]
    instance = vlc.libvlc_new(len(words), (ctypes.c_char_p * len(words))(*words))
    if not instance:
        sys.exit("the engine would not start")
    return instance


def address(scheme: str, path: Path) -> str:
    return scheme + "://" + quote(str(path.resolve()))


def discs(fixtures: Path, scratch: Path) -> list[tuple[str, str, tuple[str, ...], bool]]:
    """(what it is, address, options, whether it has a picture)."""
    album = scratch / "album"
    album.mkdir(exist_ok=True)
    for number, pitch in ((1, 440), (2, 660)):
        with wave.open(str(album / f"{number:02}.wav"), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(44100)
            out.writeframes(array.array("h", (
                int(9000 * math.sin(2 * math.pi * pitch * (i // 2) / 44100)) for i in range(2 * 44100 * 6)
            )).tobytes())
    # As the Windows program asks for them: wti_player/engine/base.py.
    wav = (":demux=dts,wav,avformat", ":avformat-format=wav", ":no-sub-autodetect-file")
    vobs = lambda disc: ",".join(  # noqa: E731
        address("file", vob) for vob in sorted((fixtures / disc / "VIDEO_TS").glob("VTS_01_[1-9].VOB")))
    found = [
        ("Blu-ray folder", address("bluray", fixtures / "bd_feature"), (), True),
        ("Blu-ray image", address("bluray", fixtures / "bd_feature.iso"), (), True),
        ("Blu-ray menu", address("bluray", fixtures / "bd_menu"), (), True),
        ("Blu-ray menu, image", address("bluray", fixtures / "bd_menu.iso"), (), True),
        ("Blu-ray menu clip", address("bluray", fixtures / "bd_menu_clip"), (), True),
        ("DVD title", "concat://", (":concat-list=" + vobs("dvd_disc"), ":demux=ps"), True),
        ("DVD title, menu disc", "concat://", (":concat-list=" + vobs("dvd_menu_disc"), ":demux=ps"), True),
        ("DVD menu", "concat://", (":concat-list=" + address(
            "file", fixtures / "dvd_menu_disc" / "VIDEO_TS" / "VTS_01_0.VOB"), ":demux=ps"), True),
        ("WAV album, track 1", address("file", album / "01.wav"), wav, False),
        ("WAV album, track 2", address("file", album / "02.wav"), wav, False),
    ]
    mkv = fixtures / "src" / "feature.mkv"
    if mkv.is_file():
        found.append(("MKV", address("file", mkv), (), True))
    return found


class Memory:
    """The picture and the samples, looked at as they arrive."""

    def __init__(self) -> None:
        self.buffer = ctypes.create_string_buffer(WIDTH * HEIGHT * 4)
        self.pictures = self.samples = 0
        self.seen: set[int] = set()
        self.loudest = 0
        self.lock = LOCK(self._lock)
        self.unlock = UNLOCK(lambda opaque, picture, planes: None)
        self.display = DISPLAY(self._display)
        self.sound = SAMPLES(self._sound)

    def _lock(self, _opaque: int, planes: object) -> None:
        planes[0] = ctypes.cast(self.buffer, ctypes.c_void_p)

    def _display(self, _opaque: int, _picture: int) -> None:
        self.pictures += 1
        if len(self.seen) < 50:
            self.seen.add(hash(self.buffer.raw))

    def _sound(self, _opaque: int, samples: int, count: int, _when: int) -> None:
        self.samples += count
        heard = array.array("h", ctypes.string_at(samples, count * 4))
        self.loudest = max(self.loudest, max(heard, default=0))


def play(vlc: ctypes.CDLL, instance: int, mrl: str, options: tuple[str, ...], seconds: float,
         memory: Memory | None) -> dict:
    media = vlc.libvlc_media_new_location(instance, mrl.encode())
    for option in (":bluray-menu", *options):
        vlc.libvlc_media_add_option(media, option.encode())
    player = vlc.libvlc_media_player_new_from_media(media)
    if memory is not None:
        vlc.libvlc_video_set_callbacks(player, memory.lock, memory.unlock, memory.display, None)
        vlc.libvlc_video_set_format(player, b"RV32", WIDTH, HEIGHT, WIDTH * 4)
        vlc.libvlc_audio_set_callbacks(player, memory.sound, None, None, None, None, None)
        vlc.libvlc_audio_set_format(player, b"S16N", 48000, 2)
    vlc.libvlc_media_player_play(player)
    until = time.monotonic() + seconds
    furthest = length = titles = sounds = 0
    state = 0
    while time.monotonic() < until:
        time.sleep(0.05)
        state = vlc.libvlc_media_player_get_state(player)
        furthest = max(furthest, vlc.libvlc_media_player_get_time(player))
        length = max(length, vlc.libvlc_media_player_get_length(player))
        titles = max(titles, vlc.libvlc_media_player_get_title_count(player))
        sounds = max(sounds, vlc.libvlc_audio_get_track_count(player))
        if state in (ENDED, FAILED):
            break
    stats = Stats()
    vlc.libvlc_media_get_stats(media, ctypes.byref(stats))
    vlc.libvlc_media_player_stop(player)
    vlc.libvlc_media_player_release(player)
    vlc.libvlc_media_release(media)
    result = {
        "state": state, "time_ms": furthest, "length_ms": length, "titles": titles, "sound_tracks": sounds,
        "pictures_decoded": stats.decoded_video, "sound_blocks_decoded": stats.decoded_audio,
        "pictures_shown": stats.displayed_pictures,
    }
    if memory is not None:
        result |= {
            "pictures_in_memory": memory.pictures, "different_pictures": len(memory.seen),
            "samples_in_memory": memory.samples, "loudest": memory.loudest,
        }
    return result


def loaded() -> list[str]:
    with open("/proc/self/maps", encoding="utf-8") as maps:
        return sorted({line.split(maxsplit=5)[5].strip() for line in maps if "/" in line})


def strangers(engine: Path) -> list[str]:
    home = str(engine.resolve()) + "/"
    return [path for path in loaded() if OURS.search(path) and not path.startswith(home)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--locked", action="store_true", help="open one disc and say what happened")
    parser.add_argument("--outputs", action="store_true", help="with --locked: VLC's own choice of screen and sound")
    parser.add_argument("--start", action="store_true", help="start the engine, close it, and play nothing")
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("engine", type=Path)
    parser.add_argument("what", type=Path, nargs="?")
    asked = parser.parse_args()
    engine = asked.engine.resolve()
    vlc = load(engine)

    if asked.start:
        vlc.libvlc_release(start(vlc, "--quiet"))
        return 0
    if asked.what is None:
        parser.error("no discs")
    if asked.locked:
        # Read what is in memory before the end: VLC lets go of its plugins then.
        instance = start(vlc, "--quiet", *(() if asked.outputs else ("--vout=dummy", "--aout=dummy")))
        print(json.dumps(play(vlc, instance, address("bluray", asked.what), (), asked.seconds, None)))
        print("STRANGERS", json.dumps(strangers(engine)))
        print("LOADED", json.dumps([path for path in loaded() if OURS.search(path)]))
        vlc.libvlc_release(instance)
        return 0

    print(f"libVLC {vlc.libvlc_get_version().decode()}, {vlc.libvlc_get_compiler().decode()}")
    bad = 0
    foreign: list[str] = []
    with tempfile.TemporaryDirectory() as scratch:
        every = discs(asked.what.resolve(), Path(scratch))
        for output in ("dummy", "memory"):
            instance = start(vlc, "--quiet", *(("--vout=dummy", "--aout=dummy") if output == "dummy" else ()))
            for name, mrl, options, picture in every:
                memory = Memory() if output == "memory" else None
                result = play(vlc, instance, mrl, options, asked.seconds, memory)
                right = result["state"] != FAILED and (result["pictures_decoded"] > 0) == picture
                if name != "Blu-ray menu" and "menu" not in name:
                    right = right and result["time_ms"] > 1000 and result["sound_blocks_decoded"] > 0
                if memory is not None:
                    right = right and (memory.pictures > 0) == picture
                    if not picture:
                        right = right and memory.loudest > 5000
                bad += not right
                print("ok  " if right else "BAD ", f"{output:7}{name:22}", json.dumps(result))
            foreign += strangers(engine)
            vlc.libvlc_release(instance)
    print("VLC and disc libraries from outside the engine:", ", ".join(sorted(set(foreign))) or "none")
    return 1 if bad or foreign else 0


if __name__ == "__main__":
    sys.stdout.flush()
    code = main()
    sys.stdout.flush()
    os._exit(code)
