"""Work out what a disc *is*, before anything tries to play it.

Given a drive, a folder, an ISO or a BDMV directory, this answers: Blu-ray,
DVD-Video, audio CD, a game disc we made, or plain data. It answers from the
disc's own structure, and it reads that structure with our own parsers rather
than by starting the engine, because libbluray will crash on a disc whose
seek index is damaged. Anything this module refuses never reaches the engine.

It is filesystem-only: give it a path and it works, whether that path is a
drive, a folder on disk, or a mounted image. It is also what makes menu
preview mode possible: a BDMV folder is a disc as far as this is concerned.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from .. import repairs
from ..formats import clpi as clpi_reader
from ..formats import dvd_nav, ifo, index_bdmv, mpls
from ..litter import child, matching, spelled, without_litter
from . import linux_audio_cd, linux_drives, mac_audio_cd, mac_cd_text
from . import meta as disc_meta
from .image import ImageKind, is_image, peek_image

#: Files an audio CD shows through Windows' CDFS view of it.
_CDA_SUFFIX = ".cda"

#: How much of a data disc to walk before we stop counting and just say "lots".
_MAX_WALK_ENTRIES = 20_000

#: And how long. An optical drive can take seconds per seek on a scratched
#: disc, and a file count is not worth making somebody wait for.
_MAX_WALK_SECONDS = 2.0

#: Where in a DVD's film to look for the mark of a locked one, as parts of its
#: length. The middle first, because that is where a locked film is locked: the
#: first minute is often a logo in the clear. The rest are for a film that is
#: only locked in places.
_SAMPLE_PLACES = (0.5, 0.25, 0.75, 0.1, 0.9, 0.02)

#: Sectors to read at each place: 32 KB, the least a DVD drive reads anyway.
_SAMPLE_SECTORS = 16

#: No new place is tried after this long. A scratch can hold a drive up for
#: seconds, and the film can still be opened without an answer.
_MAX_SAMPLE_SECONDS = 4.0


class DiscKind(Enum):
    BLU_RAY = "blu-ray"
    DVD_VIDEO = "dvd-video"
    AUDIO_CD = "audio-cd"
    GAME_DISC = "game-disc"
    DATA = "data"
    EMPTY = "empty"
    UNREADABLE = "unreadable"

    @property
    def is_video(self) -> bool:
        return self in (DiscKind.BLU_RAY, DiscKind.DVD_VIDEO)


@dataclass(frozen=True)
class TitleSummary:
    """One playable thing on the disc, as the disc describes it."""

    number: int
    name: str
    duration_ms: int
    chapters: int = 0
    is_menu: bool = False

    @property
    def duration_text(self) -> str:
        seconds = self.duration_ms // 1000
        hours, seconds = divmod(seconds, 3600)
        minutes, seconds = divmod(seconds, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"


@dataclass(frozen=True)
class DiscProfile:
    """Everything we know about a disc without playing it."""

    kind: DiscKind
    root: Path
    label: str = ""
    titles: tuple[TitleSummary, ...] = ()
    #: The title "Play main feature" should start, when we can tell.
    main_feature: int | None = None
    #: A Blu-ray's own titles, in its own order: which of ``titles`` each one
    #: plays, or ``None`` for one that does not say. The engine goes by these.
    plays: tuple[int | None, ...] = ()
    has_menu: bool = False
    needs_bdj: bool = False
    #: Set when something is wrong and the user needs telling.
    problem: str = ""
    #: Set when ``problem`` is not just worth saying but a reason to stop.
    #: Most problems are not: a disc can be missing a clip, have no menu, or
    #: name a codec we do not have, and still be worth opening. This is for
    #: the ones where opening it is what does the damage — a damaged seek
    #: index takes libbluray down with it, and the crash lands on the user
    #: with no window and no message.
    refuses: bool = False
    #: "aacs" when the disc carries Blu-ray encryption, "css" when a DVD's
    #: film says that it is scrambled, "" when neither was seen. A drive can
    #: refuse to read a scrambled film at all, so "" on a DVD is not a promise.
    protection: str = ""
    #: What an audio CD in a drive on a Mac or on Linux is called and whose it
    #: is, when the disc says so or the Mac knew it.
    album: str = ""
    artist: str = ""
    #: For a data or game disc.
    file_count: int = 0
    total_bytes: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple)
    #: What the disc says about itself — its real name, who made it, the
    #: chapter names somebody typed into a form months ago, and where its
    #: artwork is. ``None`` for a disc that is not one of ours, which is most
    #: of them; everything downstream has to work without it.
    meta: disc_meta.DiscMeta | None = None
    #: We The Indies made this: our document, our edition, or the Rialto
    #: menu fileset. A game from someone else is still a game disc; it is
    #: not this.
    ours: bool = False
    #: The image this disc was opened from, when it is one the system has put on
    #: the machine as a folder. ``root`` is that folder, and it goes again when
    #: the disc is left; this is the file a person chose, and what is remembered.
    image: Path | None = None

    @property
    def display_name(self) -> str:
        """What to put at the top of the window.

        The disc's own name if it carries one, then its volume label, then
        the folder it was opened from. Never empty, because a blank headline
        reads as a bug.
        """
        if self.meta is not None and self.meta.title:
            return self.meta.title
        if self.label:
            return self.label
        return self.root.name or str(self.root)

    @property
    def art(self) -> disc_meta.DiscArt:
        return self.meta.art if self.meta is not None else disc_meta.DiscArt()

    def chapter_names_or_empty(self) -> tuple[str, ...]:
        """The names the factory wrote for this disc's chapters, if any.

        A disc that is not one of ours has marks and no names, which is
        still more than any of this could show before.
        """
        return self.meta.chapter_names() if self.meta is not None else ()

    @property
    def playable(self) -> bool:
        if self.protection:
            return False
        return self.kind.is_video or self.kind == DiscKind.AUDIO_CD

    @property
    def is_encrypted(self) -> bool:
        return bool(self.protection)

    @property
    def browsable(self) -> bool:
        return self.kind in (DiscKind.DATA, DiscKind.GAME_DISC)

    def title(self, number: int) -> TitleSummary | None:
        for entry in self.titles:
            if entry.number == number:
                return entry
        return None


def _bdmv_dir(root: Path) -> Path | None:
    for candidate in (spelled(root, "BDMV"), root):
        if spelled(candidate, "index.bdmv").is_file() or spelled(candidate, "PLAYLIST").is_dir():
            return candidate
    return None


def _aacs_present(root: Path) -> bool:
    """A commercial Blu-ray carries an AACS folder beside its BDMV.

    This is the disc telling us what it is, in the clear. Nothing here reads
    or touches the keys — the folder's existence is the whole signal.
    """
    aacs = child(root, "AACS")
    if not aacs.is_dir():
        return False
    return any(
        (aacs / name).exists()
        for name in ("Unit_Key_RO.inf", "Content000.cer", "MKB_RO.inf", "CPSUnit00001.cci")
    ) or any(without_litter(aacs.iterdir()))


def _identify_blu_ray(root: Path, bdmv: Path, label: str) -> DiscProfile:
    notes: list[str] = []
    needs_bdj = False
    has_menu = False
    problem = ""
    refuses = False

    if _aacs_present(root):
        return DiscProfile(
            kind=DiscKind.BLU_RAY,
            root=root,
            label=label,
            protection="aacs",
            problem="This Blu-ray is encrypted with AACS.",
            refuses=True,
        )

    index = None
    try:
        index = index_bdmv.read_index(bdmv)
        needs_bdj = index.uses_bdj
        has_menu = index.has_top_menu
    except index_bdmv.IndexError_ as exc:
        notes.append(f"index.bdmv could not be read ({exc})")

    playlists = mpls.read_all(spelled(bdmv, "PLAYLIST"))
    if not playlists:
        return DiscProfile(
            kind=DiscKind.BLU_RAY,
            root=root,
            label=label,
            has_menu=has_menu,
            needs_bdj=needs_bdj,
            problem="This Blu-ray has no playlists Goldwing can read.",
            refuses=True,
            notes=tuple(notes),
        )

    clips = clpi_reader.read_all(spelled(bdmv, "CLIPINF"))
    referenced = {clip_id for playlist in playlists for clip_id in playlist.clip_ids}
    missing_clips = {clip_id for clip_id in referenced if clip_id not in clips}
    if missing_clips:
        notes.append(
            "playlists reference clips that are not on the disc: "
            + ", ".join(sorted(missing_clips))
        )

    # libbluray crashes rather than complains on a clip with no seek index,
    # so that check happens here, before anything opens the disc for real.
    unseekable = _clips_without_seek_index(bdmv, clips, referenced)
    if unseekable:
        refuses = True
        from .. import strings

        problem = strings.DAMAGED_INDEX
        notes.append("clips with no entry-point map: " + ", ".join(sorted(unseekable)))

    feature = mpls.main_feature(playlists)
    titles = tuple(
        TitleSummary(
            number=number,
            name=f"Title {number + 1}",
            duration_ms=playlist.duration_ms,
            chapters=len(playlist.chapters_ms),
            is_menu=playlist.looks_like_menu,
        )
        for number, playlist in enumerate(playlists)
    )
    has_menu = has_menu or any(playlist.has_interactive_graphics for playlist in playlists)
    if needs_bdj:
        notes.append(
            "Parts of this disc are BD-J, which needs Java. Goldwing does not run it; "
            "the titles below still play."
        )

    return DiscProfile(
        kind=DiscKind.BLU_RAY,
        root=root,
        label=label,
        titles=titles,
        main_feature=playlists.index(feature) if feature is not None else None,
        plays=_what_each_title_plays(bdmv, index, playlists) if index is not None else (),
        has_menu=has_menu,
        needs_bdj=needs_bdj,
        problem=problem,
        refuses=refuses,
        notes=tuple(notes),
    )


def _what_each_title_plays(
    bdmv: Path, index: index_bdmv.Index, playlists: list[mpls.Playlist]
) -> tuple[int | None, ...]:
    """For each of the disc's own titles, which of ``playlists`` is played, where it says."""
    try:
        objects = index_bdmv.read_movie_objects(bdmv)
    except (index_bdmv.IndexError_, OSError):
        return ()
    place = {int(p.name): at for at, p in enumerate(playlists) if p.name.isdecimal()}
    return tuple(
        None if played is None else place.get(played)
        for played in index_bdmv.playlists_of(index, objects)
    )


def _clips_without_seek_index(
    bdmv: Path,
    clips: dict[str, clpi_reader.ClipInfo],
    referenced: set[str] | None = None,
) -> list[str]:
    """Clip ids whose seek index would take libbluray down.

    This is the gate that exists because libbluray dereferences an entry-point
    map without checking it, and an access violation is not something a person
    can be shown. Three things were wrong with the version this replaces.

    **It read one field.** Whether the CPI block's length was zero, and nothing
    inside it. A single corrupted 18-bit fine-entry reference — three bytes on
    a scratched disc — sailed through and killed the process on ``play()``.
    The block is now walked and checked.

    **It only looked at clips that had already parsed.** ``clpi.read_all``
    drops a file it cannot read, so a damaged CLIPINF sector, which is the
    likeliest damage there is, left this iterating over an empty dictionary
    and reporting nothing wrong. It now walks what is on disc and what the
    playlists reference, and a clip that will not parse is broken by
    definition.

    **It re-read every file** that ``read_all`` had just read, which on an
    optical drive is a second seek per clip.
    """
    broken: list[str] = []
    seen: set[str] = set()

    wanted = set(clips) | (referenced or set())
    try:
        wanted |= {path.stem for path in matching(spelled(bdmv, "CLIPINF"), "*.clpi")}
    except OSError:
        pass

    for clip_id in sorted(wanted):
        if clip_id in seen:
            continue
        seen.add(clip_id)
        path = spelled(bdmv, "CLIPINF", f"{clip_id}.clpi")
        try:
            data = path.read_bytes()
        except OSError:
            broken.append(clip_id)
            continue
        if not clpi_reader.seek_index_is_sound(data):
            broken.append(clip_id)
    return broken


def _is_scrambled(files: list[Path]) -> bool:
    """Do these files of DVD video say, in a few places, that they are scrambled?

    ``files`` are one stream, in order. Only a sector that was read and says so
    counts: a place that cannot be read is passed over, because a scratched
    disc is not a locked one.
    """
    sizes: list[int] = []
    for path in files:
        try:
            sizes.append(path.stat().st_size // dvd_nav.SECTOR)
        except OSError:
            sizes.append(0)
    if not any(sizes):
        return False
    deadline = time.monotonic() + _MAX_SAMPLE_SECONDS
    for place in _SAMPLE_PLACES:
        if time.monotonic() > deadline:
            break
        first, which = int(sum(sizes) * place), 0
        while first >= sizes[which]:
            first -= sizes[which]
            which += 1
        try:
            # Unbuffered, so the drive is asked for this much and no more.
            with files[which].open("rb", buffering=0) as handle:
                handle.seek(first * dvd_nav.SECTOR)
                found = handle.read(_SAMPLE_SECTORS * dvd_nav.SECTOR) or b""
        except OSError:
            continue
        if any(
            dvd_nav.is_scrambled(found[at : at + dvd_nav.SECTOR])
            for at in range(0, len(found), dvd_nav.SECTOR)
        ):
            return True
    return False


def _locked_dvd(root: Path, label: str) -> DiscProfile:
    """What is said of it is the window's to choose, as with a locked Blu-ray."""
    return DiscProfile(
        kind=DiscKind.DVD_VIDEO, root=root, label=label, protection="css", refuses=True
    )


def _identify_dvd(root: Path, video_ts: Path, label: str) -> DiscProfile:
    """A DVD, read from its own IFO tables rather than by an engine.

    The Player carries no DVD engine, so this is where a DVD's titles and
    chapters come from. The IFOs are in the clear on every disc ever made. The
    scrambled part of a locked one is the video, and libvlc will play that as
    noise, so a few of the film's packet headers are asked whether it is.
    """
    try:
        disc = ifo.read(root)
    except ifo.IfoError as exc:
        return DiscProfile(
            kind=DiscKind.DVD_VIDEO,
            root=root,
            label=label,
            problem=f"This DVD's table of contents could not be read. {exc}.",
        )

    films = disc.titles
    if repairs.ON:
        # Some discs have a title that only says which one comes first.
        films = tuple(title for title in films if not title.only_commands) or films
    titles = tuple(
        TitleSummary(
            number=title.number,
            name=title.name,
            duration_ms=title.duration_ms,
            chapters=len(title.chapters_ms) or title.chapter_count,
        )
        for title in films
    )
    feature = disc.main_feature
    if repairs.ON and feature is not None:
        film = disc.vob_files(feature)
        if _is_scrambled(film) or linux_drives.film_is_withheld(root, film):
            return _locked_dvd(root, label)
    notes: list[str] = []
    if any(not title.duration_ms for title in films):
        notes.append("Some titles do not declare a length; they play from the start.")

    # Whether this disc has a menu we can show. Read from the IFOs, which is
    # cheap, rather than assumed from the fact that most DVDs have one. A
    # "menu" button that does nothing is worse than no button.
    try:
        menus = ifo.read_menus(root)
        has_menu = menus.has_menus and bool(menus.vob_files)
    except (OSError, ValueError):
        has_menu = False

    return DiscProfile(
        kind=DiscKind.DVD_VIDEO,
        root=root,
        label=label,
        titles=titles,
        main_feature=feature.number if feature is not None else None,
        has_menu=has_menu,
        file_count=len(list(matching(video_ts, "*.VOB"))),
        notes=tuple(notes),
    )


def _album_copy_wavs(entries: list[Path]) -> list[Path]:
    """The WAVs of an album's locker copy, in track order: [] unless a CUE sheet sits beside them.

    A disc's own CD tracks come first, as in ``identify``: a root that lists them is a disc, whatever else it holds.
    """
    if any(path.suffix.lower() == _CDA_SUFFIX for path in entries):
        return []
    if not any(path.suffix.lower() == ".cue" for path in entries):
        return []
    return sorted(path for path in entries if path.suffix.lower() == ".wav")


def album_copy_tracks(root: Path) -> list[Path]:
    """An album's locker copy, as the files to play, in the order its page lists them.

    Such a copy reads as an audio CD (its page and its tracks are a CD's), but there is no
    disc to ask for track N: each track is its own WAV. [] for a real disc, an image, or
    anything that is not such a copy (30 Oct 2026: the copy was read, then never played).
    """
    try:
        if not root.is_dir():
            return []
        entries = list(root.iterdir())
        if sys.platform == "darwin" and (found := mac_audio_cd.tracks(entries)):
            # A CD in a Mac's drive is a folder of files too: see mac_audio_cd.
            return found
        return _album_copy_wavs(list(without_litter(entries)))
    except OSError:
        return []


def _identify_audio_cd(root: Path, tracks: list[Path], label: str) -> DiscProfile:
    titles = tuple(
        TitleSummary(number=number, name=path.stem, duration_ms=0)
        for number, path in enumerate(tracks)
    )
    return DiscProfile(
        kind=DiscKind.AUDIO_CD,
        root=root,
        label=label,
        titles=titles,
        main_feature=0 if titles else None,
        file_count=len(tracks),
        notes=("Track names come from CD-TEXT when the disc carries it.",),
    )


def _identify_mac_audio_cd(root: Path, tracks: list[Path], label: str) -> DiscProfile:
    """An audio CD as a Mac shows it: the tracks are files, and the lengths are known."""
    lengths = mac_audio_cd.lengths_ms(root, tracks)
    device = mac_audio_cd.device_of(root)
    label = mac_audio_cd.as_shown(label)
    # Somebody may have named this disc in Music. Those names are theirs, and
    # better than the disc's own, which can be cut short or in unknown letters.
    named = any(mac_audio_cd.is_named(path) for path in tracks)
    said = mac_cd_text.read(device) if device and not named else mac_cd_text.CdText()
    return DiscProfile(
        kind=DiscKind.AUDIO_CD,
        root=root,
        label=said.album or label,
        album=said.album or (label or mac_audio_cd.as_shown(root.name) if named else ""),
        artist=said.artist,
        titles=tuple(
            TitleSummary(
                number=number,
                name=said.titles.get(mac_audio_cd.track_number(path))
                or mac_audio_cd.track_name(path, number),
                duration_ms=length,
            )
            for number, (path, length) in enumerate(zip(tracks, lengths, strict=True))
        ),
        main_feature=0,
        file_count=len(tracks),
    )


def _identify_linux_audio_cd(device: str, album: linux_audio_cd.Table, label: str) -> DiscProfile:
    """An audio CD on Linux: no folder anywhere, and the drive answers for the disc."""
    said = linux_audio_cd.names(device)
    return DiscProfile(
        kind=DiscKind.AUDIO_CD,
        root=Path(device),
        label=said.album or label,
        album=said.album,
        artist=said.artist,
        titles=tuple(
            TitleSummary(
                number=place,
                name=said.titles.get(track.number) or f"Track {track.number}",
                duration_ms=track.duration_ms,
            )
            for place, track in enumerate(album.music)
        ),
        main_feature=0,
        file_count=len(album.music),
    )


def _identify_linux_drive(device: str, label: str) -> DiscProfile:
    """A drive by its own name, ``/dev/sr0``: the album in it, or the folder its disc is at."""
    from .. import strings

    album = linux_audio_cd.table(device)
    if album is not None and album.is_an_album:
        return _identify_linux_audio_cd(device, album, label or strings.AUDIO_CD)
    folder = linux_drives.folder_of(device)
    if folder is not None:
        return _identify(folder, label=label or folder.name)
    return DiscProfile(
        kind=DiscKind.UNREADABLE,
        root=Path(device),
        label=label,
        problem=strings.LINUX_NOT_ALLOWED if linux_drives.is_refused(device)
        else "The disc could not be read. It may be dirty, scratched, or still spinning up.",
    )


def _walk(root: Path) -> tuple[int, int]:
    files = 0
    total = 0
    stack = [root]
    deadline = time.monotonic() + _MAX_WALK_SECONDS
    while stack and files < _MAX_WALK_ENTRIES and time.monotonic() < deadline:
        current = stack.pop()
        try:
            for entry in without_litter(current.iterdir()):
                if entry.is_dir():
                    stack.append(entry)
                else:
                    files += 1
                    try:
                        total += entry.stat().st_size
                    except OSError:
                        pass
                    if files >= _MAX_WALK_ENTRIES:
                        break
        except OSError:
            continue
    return files, total


def _folder_is_ours(root: Path) -> bool:
    """The factory's fileset or document, not a guess from autorun."""
    return (
        child(root, "menu", "menu.exe").is_file()
        or spelled(root, ".wti_meta.json").is_file()
        or spelled(root, "menu", ".wti_meta.json").is_file()
        or spelled(root, ".wti_edition.json").is_file()
    )


def _identify_data(root: Path, label: str) -> DiscProfile:
    autorun = child(root, "autorun.inf")
    # The launcher on a WTI game disc is at menu/menu.exe. Rialto 1.5 puts it
    # there, a test over in the factory guards that fileset name for name, and
    # this looked for it at the root — so every disc we have ever pressed
    # would have read as a plain data disc. The root form is kept because a
    # disc from somewhere else may use it.
    has_our_menu = child(root, "menu", "menu.exe").is_file()
    ours = _folder_is_ours(root)
    is_game = autorun.is_file() or has_our_menu
    files, total = _walk(root)
    notes: list[str] = []
    if autorun.is_file():
        # cp1252, which is what Windows writes and what the factory writes.
        # Read as latin-1 the bytes 0x80-0x9F come back as control codes, so
        # a curly quote or an em dash in a disc's label turns to rubbish.
        for line in autorun.read_text(encoding="cp1252", errors="replace").splitlines():
            if line.lower().startswith("label="):
                label = label or line.split("=", 1)[1].strip()
    return DiscProfile(
        kind=DiscKind.GAME_DISC if is_game else DiscKind.DATA,
        root=root,
        label=label,
        file_count=files,
        total_bytes=total,
        notes=tuple(notes),
        ours=ours,
    )


def identify(target: Path | str, *, label: str = "") -> DiscProfile:
    """What is this? Works on a drive root, a folder, a BDMV directory, or an image.

    An ``.iso`` is peeked, not guessed: a game disc is a game disc, a DVD is
    a DVD, and only an image that actually carries a BDMV is a Blu-ray.
    """
    if not sys.platform.startswith("linux"):
        return _identify(target, label=label)
    try:
        if device := linux_drives.drive_of(Path(target)):
            return _identify_linux_drive(device, label)
        return _identify(target, label=label)
    except OSError as exc:
        # A disc or a folder somewhere this person may not look, which is an
        # everyday thing on Linux. Python raises for it where it says False
        # about a folder that is not there.
        return DiscProfile(
            kind=DiscKind.UNREADABLE,
            root=Path(target),
            label=label,
            problem=_read_failure_text(exc),
        )


def _identify(target: Path | str, *, label: str = "") -> DiscProfile:
    root = Path(target)
    if not root.exists():
        return DiscProfile(
            kind=DiscKind.UNREADABLE,
            root=root,
            label=label,
            problem="There is nothing at that path.",
        )
    if root.is_file():
        if is_image(root):
            return _identify_image(root, label)
        return DiscProfile(
            kind=DiscKind.UNREADABLE,
            root=root,
            label=label,
            problem="That is a file, not a disc.",
        )

    try:
        entries = list(without_litter(root.iterdir()))
    except OSError as exc:
        return DiscProfile(
            kind=DiscKind.UNREADABLE,
            root=root,
            label=label,
            problem=_read_failure_text(exc),
        )
    if not entries:
        return DiscProfile(kind=DiscKind.EMPTY, root=root, label=label)

    if sys.platform == "darwin" and (found := mac_audio_cd.tracks(entries)):
        return _identify_mac_audio_cd(root, found, label)
    tracks = sorted(path for path in entries if path.suffix.lower() == _CDA_SUFFIX)
    if tracks:
        return _identify_audio_cd(root, tracks, label)
    # An album's locker copy: the mastered WAVs beside their CUE sheet, the
    # same bytes the workshop wrote to the disc. Read as the album it is,
    # not as a data folder (the second survey, 30 Aug 2026).
    wavs = _album_copy_wavs(entries)
    if wavs:
        copy = _with_meta(_identify_audio_cd(root, wavs, label))
        # The page says what the album is, and so may the window's title.
        return replace(copy, album=copy.display_name) if repairs.ON else copy

    bdmv = _bdmv_dir(root)
    if bdmv is not None:
        if repairs.ON and bdmv == root and root.name.upper() == "BDMV":
            # The folder inside the disc was chosen. The disc is one level up:
            # that is where libbluray looks from, and where AACS lies.
            root = root.parent
        return _with_meta(_identify_blu_ray(root, bdmv, label))

    video_ts = spelled(root, "VIDEO_TS")
    if video_ts.is_dir():
        return _with_meta(_identify_dvd(root, video_ts, label))
    if root.name.upper() == "VIDEO_TS":
        return _with_meta(_identify_dvd(root.parent, root, label))

    return _with_meta(_identify_data(root, label))


def _identify_image(root: Path, label: str) -> DiscProfile:
    """A disc image, named from what is actually in it."""
    from .. import strings

    peek = peek_image(root)
    name = label or peek.label or root.stem
    if peek.kind is ImageKind.UNREADABLE:
        return DiscProfile(
            kind=DiscKind.UNREADABLE,
            root=root,
            label=name,
            problem="This disc image could not be read.",
        )
    if peek.kind is ImageKind.BLU_RAY:
        return DiscProfile(
            kind=DiscKind.BLU_RAY,
            root=root,
            label=name,
            notes=(strings.IMAGE_NOTE_BLU_RAY,),
        )
    if peek.kind is ImageKind.DVD_VIDEO:
        if repairs.ON and _is_scrambled([root]):
            # An image is the disc's own sectors in order, so the film is in
            # there to be asked without opening it as a disc.
            return _locked_dvd(root, name)
        return DiscProfile(
            kind=DiscKind.DVD_VIDEO,
            root=root,
            label=name,
            notes=(strings.IMAGE_NOTE_DVD,),
        )
    if peek.kind is ImageKind.GAME:
        return DiscProfile(
            kind=DiscKind.GAME_DISC,
            root=root,
            label=name,
            notes=(strings.game_note(ours=peek.ours, image=True),),
            ours=peek.ours,
        )
    return DiscProfile(
        kind=DiscKind.DATA,
        root=root,
        label=name,
        notes=(strings.IMAGE_NOTE_DATA,),
    )


def _with_meta(profile: DiscProfile) -> DiscProfile:
    """Attach what the disc says about itself, if it says anything.

    Done here, once, rather than in each identifier: the document is in the
    same place whatever kind of disc it turns out to be, and a reader that
    forgets to look on one path is a disc that mysteriously has no name.

    A BDMV or VIDEO_TS folder opened directly is a disc whose root is one
    level up, so both are tried. Reading is best-effort by construction —
    :func:`meta.read` swallows its own failures — but it touches an optical
    drive, so an unexpected OS error is caught here too.
    """
    roots = [profile.root]
    if profile.root.name.upper() in ("BDMV", "VIDEO_TS"):
        roots.append(profile.root.parent)
    for root in roots:
        try:
            document = disc_meta.read(root)
        except OSError:
            document = None
        if document is not None:
            return replace(profile, meta=document, ours=True)
    return profile


def _read_failure_text(exc: OSError) -> str:
    """Turn an OS error into something worth showing a person."""
    if sys.platform == "darwin" and exc.errno in (1, 13):  # EPERM / EACCES
        # A Mac asks before a program may read a disc, and "Don't Allow" is
        # remembered. Nothing is wrong with the disc.
        from .. import strings

        return strings.MAC_NOT_ALLOWED
    if sys.platform.startswith("linux") and exc.errno in (1, 13):
        from .. import strings

        return strings.LINUX_NOT_ALLOWED
    if exc.errno in (13, 5):  # EACCES / EIO
        return "The disc could not be read. It may be dirty, scratched, or still spinning up."
    return "The disc could not be read."
