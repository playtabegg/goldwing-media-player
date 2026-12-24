"""What a DVD's sounds and subtitles are called in the two boxes.

The engine knows them as "Track 1" and "Track 2". The disc's tables know which
language each is in, and that half of a wide film's subtitles are the same
lines again, drawn for a narrow television.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from PyQt6.QtCore import QLocale

from .. import strings
from ..engine.base import Track
from ..formats.ifo import AudioStream, SubtitleStream, Title


def language_in_words(code: str) -> str:
    """``en`` is English. Empty when the disc's two letters mean nothing."""
    language = QLocale.codeToLanguage(code.lower()) if len(code) == 2 and code.isalpha() else None
    if language in (None, QLocale.Language.AnyLanguage, QLocale.Language.C):
        return ""
    return QLocale.languageToString(language)


def streams_of(title: Title) -> tuple[int, ...]:
    """The numbers of a title's sounds and subtitles, the ones to choose from first."""
    lines = title.subtitles
    named = [
        *(sound.stream for sound in title.audio),
        *(line.stream for line in lines),
        *(copy for line in lines for copy in line.copies),
    ]
    return tuple(dict.fromkeys(number for number in named if number is not None))


def named(
    tracks: list[Track], streams: Sequence[AudioStream | SubtitleStream]
) -> list[Track]:
    """The engine's tracks by their languages, without those nobody should choose.

    A track the disc's tables do not explain keeps the name it has.
    """
    known = {stream.stream: stream for stream in streams if stream.stream is not None}
    copies = {copy for stream in streams for copy in getattr(stream, "copies", ())}
    out: list[Track] = []
    taken: dict[str, int] = {}
    for track in tracks:
        stream = known.get(track.stream) if track.stream is not None else None
        if stream is None:
            if track.stream not in copies:
                out.append(track)
            continue
        name = language_in_words(stream.language) or strings.track_number(stream.number + 1)
        name = strings.track_with_its_purpose(name, stream.purpose)
        taken[name] = taken.get(name, 0) + 1
        if taken[name] > 1:
            name = f"{name} {taken[name]}"
        out.append(replace(track, name=name))
    return out


__all__ = ["language_in_words", "named", "streams_of"]
