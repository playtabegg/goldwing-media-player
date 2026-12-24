"""Everything the Player says to a person, in one file.

Copy lives here so it can be read and fixed as prose, without hunting through
widget code. "Never a stack trace at a customer" is a promise about text, and
it is easier to keep when all the text is in one place.

House style, borrowed from Rialto: say what happened and what to do about it.
No error codes, no blame, no exclamation marks. "Made by hand", never
"pressed", never "burned".
"""

from __future__ import annotations

import sys

from .inputs.actions import SKIP_MS
from .version import APP_NAME, COMPANY, build_stamp, display_version

# -- the empty state -------------------------------------------------------

WELCOME_TITLE = "Put a disc in."
DROP_HINT = "Drop a disc folder or image on the window to open it."
WELCOME_BODY = (
    "A game disc, an unprotected Blu-ray or DVD, an audio CD, or a data disc "
    "from twenty years ago. Goldwing plays all of them. " + DROP_HINT
)
#: The product's one sentence, on the screen a person sees first. Everything
#: else the Player says follows from it.
WELCOME_PROMISE = (
    "A disc you own should outlive the company that sold it to you. "
    "Nothing here needs an account, and nothing here checks anything on its own."
)
NO_DRIVE = "No disc drive found. Plug one in and Goldwing will notice."
DRIVE_EMPTY = (
    "The drive is empty. Put a disc in, or open a folder or a disc image "
    "from the Disc menu."
)
READING_DISC = "Reading the disc…"
READING_MENU = "Reading the menu…"

OPEN_DISC = "Open disc"
OPEN_FOLDER = "Open a folder…"
OPEN_IMAGE = "Open a disc image…"

# -- the shelf (W2, 30 Aug 2026) --------------------------------------------
#
# Local copies of discs, laid out like the disc, beside the drives. A film
# or an album plays from its copy without the disc; a game's copy opens its
# own disc menu.

SHELF_TITLE = "Your shelf"
SHELF_EMPTY = "Nothing on the shelf yet. A copy is a folder laid out like the disc, so you can play it without the disc in the drive."
ADD_TO_SHELF = "Add a copy to the shelf…"
ADD_TO_SHELF_TIP = (
    "A copy is a folder laid out like the disc: the disc document, the art, "
    "and for a game the disc menu. It stays on this computer. Goldwing does "
    "not need Rook for this."
)
REMOVE_FROM_SHELF = "Take off the shelf"
NOT_A_COPY = (
    "That folder has no disc document in it, so Goldwing cannot tell what "
    "it is. Pick the folder that holds the disc's own files, the one with "
    "the disc document in it."
)
OPEN_GAME_MENU = "Open the disc menu"
GAME_MENU_OPENED = "Opened the disc menu. Goldwing stays where it is."
GAME_MENU_MISSING = (
    "This copy has no disc menu to open. Put the disc in a drive and "
    "Goldwing will open the menu from there."
)
GO_HOME = "Home"
KIND_OURS_GAME = "We the Indies game"
GAME_OURS = (
    "This is a We the Indies game. Goldwing opens the disc menu. "
    "The game itself is what plays."
)
GAME_OURS_IMAGE = (
    "This is a We the Indies game, saved as a disc image. "
    "Put the disc in a drive, or open the folder laid out like the disc, "
    "and Goldwing will open the disc menu. The game itself is what plays."
)
GAME_OTHER = (
    "This is a game from someone else. Goldwing will show the files on it "
    "if you open the folder. It does not start the game."
)
GAME_OTHER_IMAGE = (
    "This is a game disc image from someone else. "
    "Goldwing will show the files if you open the folder. "
    "It does not start the game."
)
PLAY_MAIN_FEATURE = "Play main feature"
BACK_TO_MENU = "Top menu"

# -- controls, named so an icon can be learned -----------------------------
#
# Every icon-only control carries one of these as its tooltip and as the name
# a screen reader says.

# Taken from the constant the buttons actually use, so the label cannot
# promise thirty seconds while the button moves ten.
SKIP_BACK = f"Back {SKIP_MS // 1000} seconds"
SKIP_FORWARD = f"Forward {SKIP_MS // 1000} seconds"
FULL_SCREEN = "Full screen"
LEAVE_FULL_SCREEN = "Leave full screen"
HIDE_PANEL = "Hide the panel"
SHOW_PANEL = "Show the panel"
EJECT = "Eject"
#: What VoiceOver calls the two bars, which carry no words of their own.
TIMELINE = "Timeline"
VOLUME = "Volume"
#: What a screen reader calls the place where the film is.
THE_PICTURE = "The picture"
EJECTED = "The drive is open. Take the disc out, or put another one in."
EJECT_BY_HAND = "Playback stopped. This drive would not open by itself: use the button on the drive."
OPEN_RECENT = "Open &recent"
RECENT_EMPTY = "Nothing opened by hand yet"
CLEAR_RECENT = "Forget these"
RELOAD_FOLDER = "Reload folder"

AUDIO = "Audio"
AUDIO_TRACK = "Audio track"
SUBTITLES = "Subtitles"
AUDIO_CD = "Audio CD"

#: What a DVD's sound or subtitles are for, when they are not the ordinary ones.
TRACK_PURPOSES = {
    "commentary": "commentary",
    "described": "audio description",
    "captions": "captions",
    "forced": "signs and foreign lines only",
}


def track_number(number: int) -> str:
    return f"Track {number}"


def track_with_its_purpose(name: str, purpose: str) -> str:
    """``English (commentary)``, or the name alone."""
    return f"{name} ({TRACK_PURPOSES[purpose]})" if purpose in TRACK_PURPOSES else name


#: The section heading over a disc's list of titles.
ON_THIS_DISC = "On this disc"
TRACKS = "Tracks"
FILES = "Files"
EXTRAS = "Extras"
CHAPTERS = "Chapters"

# -- what a disc turned out to be ------------------------------------------

KIND_NAMES = {
    "blu-ray": "Blu-ray",
    "dvd-video": "DVD",
    "audio-cd": "Audio CD",
    "game-disc": "Game disc",
    "data": "Data disc",
    "empty": "Empty drive",
    "unreadable": "Unreadable disc",
}

# -- things that go wrong --------------------------------------------------

CANNOT_READ_DISC = (
    "This disc could not be read. It may be dirty or scratched. "
    "A wipe with a soft cloth, from the centre outwards, fixes more discs than you would think."
)
CANNOT_READ_BLU_RAY = (
    "This Blu-ray could not be read. If it is a commercial disc it is locked, "
    "and Goldwing does not carry that licence. If it is one of ours, the copy "
    "may be incomplete: take the disc out, put it back in, and try it again."
)
IMAGE_NOTE_BLU_RAY = "A Blu-ray disc image."
IMAGE_NOTE_DVD = "A DVD disc image."
IMAGE_NOTE_GAME = GAME_OURS_IMAGE
IMAGE_NOTE_DATA = (
    "A disc image. Goldwing can tell this is a disc, but not a film, "
    "an album, or a Blu-ray. If it is a game, put it in a drive or open "
    "the folder laid out like the disc."
)
# Protected-disc messages explain current support and the licensing roadmap.

#: Where the whole of what Goldwing plays and does not play is written out.
#: Named in both encrypted-disc dialogs so nobody has to go looking for it.
PLAYER_PAGE = "wetheindies.com/player"
#: Where the file for every system lies.
DOWNLOADS = "github.com/playtabegg/goldwing-media-player/releases"

#: One sentence, said the same way in both dialogs.
UNPROTECTED_ONLY = (
    "Goldwing plays unprotected discs only: unprotected Blu-rays and DVDs, "
    "audio CDs, data discs, game discs, and every disc we make."
)

#: The headline over each of those dialogs. It says what the disc is, not
#: what a codec did.
PROTECTED_BLU_RAY_TITLE = "This is a locked commercial Blu-ray"
PROTECTED_DVD_TITLE = "This is a locked commercial DVD"

PROTECTED_BLU_RAY = (
    "This is a locked commercial Blu-ray, so it will not play here.\n\n"
    "Protected Blu-rays require licensed playback software. Goldwing does "
    "not currently include that licensed support.\n\n"
    "Our roadmap includes officially licensed playback for protected DVDs "
    "and Blu-rays, subject to obtaining the licences, meeting their "
    "requirements and releasing an update. There is no release date yet.\n\n"
    "Goldwing carries no lock-breaker. " + UNPROTECTED_ONLY + " Take this "
    "disc out and put in one of those, or read the whole list at "
    f"{PLAYER_PAGE}.\n\n"
    "We think this is the wrong way round. A disc you own should outlive the "
    "company that sold it to you, and the shop it came from, and us. That is "
    "the whole reason we make discs."
)

PROTECTED_DVD = (
    "This is a locked commercial DVD, so it will not play here.\n\n"
    "We plan to add officially licensed playback for protected DVDs and "
    "Blu-rays, and we are going after it through the appropriate licensing "
    "processes. Support depends on obtaining the licences, meeting their "
    "requirements and releasing an update. There is no release date yet.\n\n"
    "Goldwing carries no lock-breaker. " + UNPROTECTED_ONLY + " "
    "Take this disc out and put in one of those, or read the whole list at "
    f"{PLAYER_PAGE}.\n\n"
    "A disc you own should outlive the company that sold it to you. That is "
    "the whole reason we make discs, and it is why we would rather pay for the "
    "key than break the lock."
)

#: Short forms, for the About box and anywhere a paragraph will not fit.
PROTECTED_SHORT = (
    "Copy-protected commercial discs will not play. We would rather pay for the "
    "key than break the lock, and this build carries neither licence."
)
NEEDS_JAVA = (
    "This disc's menus are written in BD-J, which needs a Java runtime "
    "Goldwing does not include. Its titles still play: pick one below."
)
DAMAGED_INDEX = (
    "This disc's seek index is damaged, so Goldwing will not open it. "
    "That usually means the disc is scratched or the copy is incomplete. "
    "A wipe with a soft cloth, or another copy, is the thing to try."
)
NOTHING_TO_PLAY = (
    "There is nothing on this disc Goldwing knows how to play. "
    "Its files are listed in the panel, so you can still see what is on it."
)
UNEXPECTED_PROBLEM = (
    "Something went wrong that Goldwing did not expect. Nothing on the disc "
    "was changed. Take the disc out and put it back in. If it keeps happening, "
    "choose Write a diagnostics log from the Help menu, do it again, and "
    "Goldwing writes what happened to a file. Send that file to "
    "support@wetheindies.com and we will look."
)

# -- menu preview mode -----------------------------------------------------

PREVIEW_TITLE = "Menu preview"
PREVIEW_BODY = (
    "Open a BDMV folder and walk its menus before anything is made by hand. "
    "Arrow keys, the mouse or a gamepad all move the highlight."
)
PREVIEW_NO_MENU = (
    "This disc has no interactive menu, only a first-play title. "
    "There is nothing here to walk through."
)

NO_DVD_MENU = (
    "This DVD's menu could not be read, so the titles are listed instead. "
    "Everything on the disc still plays."
)

#: A disc built by a newer factory than this Player knows. Nothing is wrong
#: with it, so the note says so before it says anything else. Lived in
#: ui/views.py until 1 Sep 2026; copy belongs in this file.
DISC_FROM_A_NEWER_FACTORY = (
    "This disc was made with newer tools than this Goldwing knows about. "
    "Everything listed here still plays. There may be more on the disc than "
    "Goldwing can show."
)

#: Different from the one above, and it matters: a disc with no menu is
#: not a disc whose menu is broken, and telling somebody their disc is
#: damaged when it is fine is the kind of thing they remember.
DVD_HAS_NO_MENU = "This DVD has no menu. Its titles are in the panel."

TITLE_ENDED = "That is the end. Pick something else from the panel, or press play to watch it again."
TITLE_ENDED_MENU = "That is the end. Back to the menu."
ALBUM_ENDED = "That is the end of the album. Pick a track, or press play to hear the album again."


def fresh_copy() -> str:
    """What puts a broken Goldwing right, on this kind of computer."""
    if sys.platform == "darwin":
        return "Dragging a fresh copy of Goldwing to your Applications folder usually fixes this."
    if sys.platform == "linux":
        return f"Downloading Goldwing again from {DOWNLOADS} usually fixes this."
    return "Reinstalling Goldwing usually fixes this."


def engine_would_not_start(error: BaseException) -> str:
    """The last thing said before the Player gives up on starting."""
    if sys.platform == "darwin":
        return (
            f"{APP_NAME} could not start its video engine.\n\n{error}\n\n" + fresh_copy()
        )
    if sys.platform == "linux":
        return (
            f"{APP_NAME} could not start its video engine.\n\n{error}\n\n" + fresh_copy() +
            " Starting Goldwing with --log writes what happened to a file."
        )
    return (
        f"{APP_NAME} could not start its video engine.\n\n{error}\n\n"
        "Reinstalling Goldwing usually fixes this. Running it with --log "
        "writes what happened to a file."
    )


def cannot_open_file(name: str) -> str:
    computer = {"darwin": "This Mac", "linux": "This computer"}.get(sys.platform, "Windows")
    return (
        f"{computer} has nothing set up to open {name}, so Goldwing left it "
        "alone. Everything on this disc that plays is in the panel."
    )


NOTHING_TO_FILL_THE_SCREEN = (
    "There is no picture to fill the screen with. This disc is a folder of "
    "files, and they are all listed in the panel."
)


def menu_command_unsupported(reason: str) -> str:
    """A menu button asked for something the Player does not follow.

    Said out loud rather than guessed at: sending somebody to the wrong part
    of a disc is the worse failure. A reason that is a sentence says it all:
    that is the disc's own trouble, and not something Goldwing has yet to learn.
    """
    if reason.endswith("."):
        return f"{reason} The titles all play from the list."
    detail = f" ({reason})" if reason else ""
    return (
        "That button asks this disc to do something Goldwing does not "
        f"follow yet{detail}. The titles all play from the list."
    )

# -- checking for a new Player (only when asked) ----------------------------

UPDATE_MENU = "Check for a new Goldwing…"
UPDATE_CHECKING = "Asking We the Indies for a newer Goldwing…"
UPDATE_UNEXPECTED = (
    "The check did not finish. Nothing was changed, and you can ask again "
    "from the Help menu."
)
UPDATE_NOT_OURS = (
    "The download is not signed by We the Indies, so it was thrown away. "
    "Nothing was installed."
)
UPDATE_COULD_NOT_START = (
    "The installer could not be started. Nothing was changed, and the "
    "Goldwing you have is untouched."
)
UPDATE_INSTALLING = "The installer is running. Goldwing will close for it."
UPDATE_GET = "Download and install"
UPDATE_NOTES = "What changed"
UPDATE_NOT_NOW = "Not now"
UPDATE_DOWNLOADING = "Downloading and checking the new Goldwing…"
UPDATE_CANCEL = "Cancel"
UPDATE_STOPPED = "The download was stopped. Nothing was installed."


def update_progress(done: int, total: int) -> str:
    """How far the download is, in megabytes: "Downloading the new Goldwing: 12 of 38 MB"."""
    mb = 1024 * 1024
    if total > 0:
        return f"Downloading the new Goldwing: {done // mb} of {max(1, round(total / mb))} MB"
    return f"Downloading the new Goldwing: {done // mb} MB"


# -- writing to us, and the software decoding switch (1.0.3; his word of 2 Oct 2026) --
SUPPORT_EMAIL = "support@wetheindies.com"
HELP_SUPPORT = f"&Write to us: {SUPPORT_EMAIL}"
SUPPORT_NO_MAIL = f"No mail program opened. Write to {SUPPORT_EMAIL} from wherever you send mail."
SOFTWARE_DECODING = "&Software decoding"
SOFTWARE_DECODING_TIP = (
    "For video that shows green, blocky or black with sound: Goldwing decodes it itself instead of asking the "
    "graphics card. Slower, and it uses more of the processor."
)
SOFTWARE_DECODING_ON = "Software decoding is on, from the next disc you open. Goldwing remembers it."
SOFTWARE_DECODING_OFF = "Software decoding is off, from the next disc you open."

HELP_LOG = "Write a &diagnostics log"
HELP_DIAGNOSTICS = "Open the diagnostics &folder"
LOG_ON = "Goldwing is writing what happens to a file until it closes. Do the thing that went wrong, then open the diagnostics folder from the Help menu."
LOG_FAILED = "The diagnostics file could not be written."


def update_offer(version: str, running: str) -> str:
    """The sentence on the offer, before the two buttons."""
    return (
        f"Goldwing {version} is out. You have {running}. "
        "It downloads from We the Indies, is checked twice before it runs, "
        "and Goldwing closes while it installs."
    )


# -- about -----------------------------------------------------------------

ABOUT_TITLE = f"About {APP_NAME}"


def about_text() -> str:
    # On Windows the folder sits under the program's own. A Mac program is one icon
    # with everything inside it, and on Linux Goldwing is one file, so there a
    # menu item opens the folder instead.
    where = (
        "in the <b>licences</b> folder. Open the licences, in the Help menu, shows it."
        if sys.platform in ("darwin", "linux")
        else "in the <b>licences</b> folder, inside <b>_internal</b> beside the program."
    )
    return (
        f"<h3>{APP_NAME}</h3>"
        f"<p>Version {display_version()}<br>Build {build_stamp()}<br>{COMPANY}</p>"
        "<p>One app for the discs we make and the discs you already own.</p>"
        "<p><b>Copy-protected commercial discs will not play</b>: AACS "
        "Blu-rays, and DVDs with CSS. We would rather pay for the key than "
        "break the lock, and this build carries neither licence. Put one in "
        "and Goldwing will explain properly.</p>"
        "<p>A disc you own should outlive the company that sold it to you. "
        "That is the whole reason we make discs.</p>"
        "<p>No account, no telemetry, no update nag. Goldwing checks for a "
        "new version only when you ask it to, from the Help menu, and remembers "
        "only the number of the newest version it has seen.</p>"
        f"<p>Stuck, or something looks wrong? Write to <b>{SUPPORT_EMAIL}</b>. A person answers.</p>"
        "<p style='color:#888'>Playback uses libVLC, © the VideoLAN team, and "
        "decoders from FFmpeg. This program is under the GNU General Public "
        "License v3, which means you are entitled to its source: "
        f"github.com/playtabegg/goldwing-media-player. The full terms are {where}</p>"
    )


# -- what a disc of ours carries (1.0.3) -------------------------------------
# Only what the disc HAS is said. A service its maker left off is not
# mentioned at all (the rule of 2 Oct 2026): "Cloud saves: off" would be a
# note about something the disc does not have.
DISC_GETS_UPDATES = "This disc can get updates, from its own menu."
DISC_HAS_CLOUD_SAVES = "Its menu can carry your saves to another computer with a Save Code."
KEY_ON_LABEL = (
    "This copy's preservation key is printed on the disc label. "
    "It names this one copy. It is not a lock. More at wetheindies.com/editions."
)
KEY_FACT = "Preservation key on the label"
# The key is on the disc too (1.0.3; his word of 2 Oct 2026): said, and shown only when asked.
KEY_ON_DISC = (
    "This copy has a preservation key. It is on the disc label, and on the disc itself: Show key reads it. "
    "It names this one copy. It is not a lock. More at wetheindies.com/editions."
)
KEY_FACT_ON_DISC = "Preservation key on this disc"
SHOW_KEY = "Show key"
HIDE_KEY = "Hide key"
COPY_KEY = "Copy"
KEY_COPIED = "The key is copied. Goldwing keeps no note of it; the clipboard holds it until you copy something else."
# Said beside a key whose record We The Indies did not sign (a disc built on a machine without our key, or a copy
# of a copy): the key is still shown, and what it proves is said plainly.
KEY_NOT_SIGNED = "This record is not signed by We the Indies, so the disc alone does not prove the key. wetheindies.com/editions says which copy a key names."
SOUNDTRACK_FACT = "Soundtrack CD in the case"


def soundtrack_line(title: str, tracks: int) -> str:
    """The soundtrack CD that comes in the same case, in one sentence."""
    name = f": {title}" if title else ""
    count = f", {tracks} tracks" if tracks > 1 else ", 1 track" if tracks == 1 else ""
    return f"A soundtrack CD comes in the same case{name}{count}."


def game_carries(*, online_updates: bool, cloud_saves: bool | None, soundtrack: tuple[str, int] | None, has_key: bool, key_on_disc: bool = False) -> list[str]:
    """The lines under a game disc's note: what this disc carries, and nothing it does not."""
    lines: list[str] = []
    if online_updates:
        lines.append(DISC_GETS_UPDATES)
    if online_updates and cloud_saves:
        lines.append(DISC_HAS_CLOUD_SAVES)
    if soundtrack is not None:
        lines.append(soundtrack_line(*soundtrack))
    if has_key:
        lines.append(KEY_ON_DISC if key_on_disc else KEY_ON_LABEL)
    return lines


def game_note(*, ours: bool, image: bool) -> str:
    """The paragraph on a game disc screen. Two discs, two sentences."""
    if ours:
        return GAME_OURS_IMAGE if image else GAME_OURS
    return GAME_OTHER_IMAGE if image else GAME_OTHER


def disc_summary(kind: str, label: str, titles: int) -> str:
    """One line under the title list: what this disc is."""
    name = KIND_NAMES.get(kind, "Disc")
    parts = [name]
    if label:
        parts.append(f"“{label}”")
    if titles == 1:
        parts.append("1 title")
    elif titles:
        parts.append(f"{titles} titles")
    return " · ".join(parts)


def file_size(byte_count: int) -> str:
    size = float(byte_count)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def timecode(milliseconds: int) -> str:
    seconds = max(0, milliseconds) // 1000
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def where_in(position_ms: int, duration_ms: int) -> str:
    """The timeline, read aloud: "Timeline, 12:05 of 1:32:10"."""
    if duration_ms <= 0:
        return TIMELINE
    return f"{TIMELINE}, {timecode(position_ms)} of {timecode(duration_ms)}"


# -- on a Mac ---------------------------------------------------------------
#
# A Mac cannot run a Windows game or its disc menu, and a promise that it will
# is worse than saying so. The sentences below are the Mac's own; the ones
# under the ``if`` stand in for the sentence of the same name above. Windows
# says exactly what it said before.

#: The same, where it is not a Mac.
IMAGE_DID_NOT_OPEN = (
    "Goldwing could not open that disc image. The copy may be incomplete. "
    "Copy it again, or open the folder it was made from."
)
#: Windows goes by the name, and by nothing else.
IMAGE_NEEDS_ISO = (
    "Windows opens a disc image only when its name ends in .iso. "
    "Rename the file so that it does, then open it again."
)
#: Windows starts nothing from a disc that has no drive letter.
IN_AN_IMAGE = (
    "This is inside a disc image. Double-click the image in File Explorer, "
    "and open it from the drive that appears."
)
IMAGE_WOULD_NOT_OPEN = (
    "This Mac could not open that disc image. The copy may be incomplete. "
    "Copy it again, or open the folder it was made from."
)
MAC_NOT_ALLOWED = (
    "This Mac is not letting Goldwing read that disc or folder. Open System "
    "Settings, then Privacy & Security, then Files & Folders. Under Goldwing, "
    "turn on the place the disc or folder is in, such as Removable Volumes. "
    "On macOS 12 or earlier, open System Preferences, then Security & Privacy, "
    "then Privacy, then Files and Folders."
)
#: Linux: the disc, the image or the folder belongs to somebody else on this computer.
LINUX_NOT_ALLOWED = (
    "Your account on this computer is not allowed to read that disc, image or folder. "
    "Nothing is wrong with the disc. Somebody who looks after this computer can let you."
)
#: Linux: a DVD or Blu-ray image, and nothing here that opens one.
LINUX_NO_UDISKS = (
    "Goldwing opens disc images with udisks, and udisks is not on this computer. "
    "Install the package udisks2, or open the folder the image was made from."
)
LINUX_NO_IMAGES_FOR_YOU = (
    "Your account on this computer is not allowed to open disc images. "
    "Open the folder the image was made from."
)
MAC_MENU_NEEDS_WINDOWS = (
    "The disc menu is a Windows program, so it does not open on a Mac. "
    "The other files on the disc still open from the list."
)
MAC_GAME_OPEN = "Open the Mac game"
MAC_GAME_COPY = "Copy the Mac game to Downloads"
MAC_GAME_OPENED = "Opened the Mac game. Goldwing stays where it is."
MAC_GAME_COPYING = "Copying the Mac game to your Downloads folder. Leave the disc in until it is done."
MAC_GAME_COPIED = "The Mac game is in your Downloads folder. Double-click it there to unpack it."
MAC_GAME_NOT_COPIED = (
    "The Mac game could not be copied. This Mac may be short of space, or the "
    "disc may be scratched. Nothing half-copied was left behind."
)
MAC_GAME_WOULD_NOT_OPEN = (
    "The Mac game did not open. The game is in the list of files on this disc, "
    "so you can try opening the game from there."
)
HELP_LICENCES = "Open the licences"
MAC_CLOSE_WINDOW = "Close the window"
MAC_WINDOW_MENU = "Window"
MAC_MINIMIZE = "Minimize"
MAC_ZOOM = "Zoom"
UPDATE_PAGE = "Open the download page"
UPDATE_NOT_ON_A_MAC = "On a Mac, the new Goldwing comes from the download page. Nothing was downloaded."
LICENCES_MISSING = "The licences folder is not in this copy of Goldwing. The terms are at github.com/playtabegg/goldwing-media-player."


def windows_program(name: str) -> str:
    """Somebody opened an ``.exe`` from a disc's file list, on a Mac."""
    return f"{name} is a Windows program, so it does not run on a Mac."


def mac_game_button(kind: str) -> str:
    """A packed game is copied off the disc. Every other kind opens from it."""
    return MAC_GAME_COPY if kind == "archive" else MAC_GAME_OPEN


def mac_game_note(*, ours: bool, kind: str = "", instructions: str = "", listed: bool = True) -> str:
    """The paragraph on a game disc's page, on a Mac.

    ``kind`` is what the disc has for a Mac ("app", "image", "archive"), or
    nothing, which is most game discs.
    """
    said = ["This is a We the Indies game." if ours else "This is a game from someone else."]
    if kind == "app":
        said.append("The Mac version is on this disc, and Goldwing can start it for you.")
    elif kind == "image":
        said.append("The Mac version is on this disc. Goldwing opens it, and your Mac shows you the next step.")
    elif kind == "archive":
        said.append(
            "The Mac version is on this disc, packed in one file. Goldwing can copy the file to your "
            "Downloads folder. Double-click the copy, then drag the game to your Applications folder."
        )
    else:
        said.append("The game needs Windows. The game and its disc menu do not run on a Mac.")
        if listed:
            said.append("The files on the disc are below.")
    if kind and instructions:
        said.append(f"{instructions}, on the same disc, has the maker's own steps.")
    return " ".join(said)


def mac_update_offer(version: str, running: str) -> str:
    return (
        f"Goldwing {version} is out. You have {running}. "
        "Download the new one, then drag it onto Applications to replace this one."
    )


#: What a disc's own menu does, where that menu does not run.
_UPDATES_ON_WINDOWS = "On Windows, this disc can get updates from its own menu."
_CLOUD_SAVES_ON_WINDOWS = (
    "On Windows, the disc menu can carry your saves to another computer with a Save Code."
)
#: What Goldwing plays, where a game's disc menu does not run.
_FILMS_AND_ALBUMS_ONLY = (
    "Goldwing plays unprotected discs only: unprotected Blu-rays and DVDs, "
    "audio CDs, data discs, and every film and album we make."
)

if sys.platform == "darwin":
    update_offer = mac_update_offer
    OPEN_GAME_MENU = MAC_GAME_OPEN
    GAME_MENU_MISSING = MAC_MENU_NEEDS_WINDOWS
    GAME_OURS = mac_game_note(ours=True)
    GAME_OURS_IMAGE = mac_game_note(ours=True, listed=False)
    GAME_OTHER = mac_game_note(ours=False)
    GAME_OTHER_IMAGE = mac_game_note(ours=False, listed=False)
    IMAGE_NOTE_GAME = GAME_OURS_IMAGE
    IMAGE_NOTE_DATA = (
        "A disc image this Mac could not open, so its files cannot be listed. "
        "Copy it again, or open the folder it was made from."
    )
    DISC_GETS_UPDATES = _UPDATES_ON_WINDOWS
    DISC_HAS_CLOUD_SAVES = _CLOUD_SAVES_ON_WINDOWS
    WELCOME_BODY = (
        "An unprotected Blu-ray or DVD, an album, an audio CD, or a data disc from twenty years ago. "
        "Goldwing opens game discs too, and says whether the game has a Mac version. " + DROP_HINT
    )
    _everywhere = UNPROTECTED_ONLY
    UNPROTECTED_ONLY = _FILMS_AND_ALBUMS_ONLY
    PROTECTED_BLU_RAY = PROTECTED_BLU_RAY.replace(_everywhere, UNPROTECTED_ONLY)
    PROTECTED_DVD = PROTECTED_DVD.replace(_everywhere, UNPROTECTED_ONLY)
    EJECTED = "The disc is on its way out. Put another one in when you like."
    EJECT_BY_HAND = (
        "Playback stopped. The disc did not come out. Another program may be "
        "using it: close that program, or eject the disc in Finder."
    )
    SOFTWARE_DECODING_TIP = (
        "For video that shows green, blocky or black with sound: Goldwing decodes it itself instead of "
        "asking the Mac's video chip. Slower, and it uses more of the battery."
    )


# -- on Linux ---------------------------------------------------------------
#
# The same promise as on a Mac: a Windows game and its disc menu do not run
# here, so nothing below offers either.

LINUX_GAME_COPY = "Copy the Linux game to Downloads"
LINUX_GAME_SHOW = "Show the Linux game"
LINUX_GAME_COPYING = "Copying the Linux game to your Downloads folder. Leave the disc in until the copy is done."
LINUX_GAME_COPIED = "The Linux game is in your Downloads folder. Unpack the file there."
LINUX_APPIMAGE_COPIED = (
    "The Linux game is in your Downloads folder. Open the file's Properties, "
    "allow running the file as a program, then double-click the file."
)
LINUX_GAME_NOT_COPIED = (
    "The Linux game could not be copied. This computer may be short of space, or the "
    "disc may be scratched. Nothing half-copied was left behind."
)
LINUX_MENU_NEEDS_WINDOWS = (
    "The disc menu is a Windows program, so the disc menu does not open on Linux. "
    "The other files on the disc still open from the list."
)
LINUX_GAME_GONE = "Goldwing does not find the Linux game any more. Put the disc back in, then open the disc again."
LINUX_FILES_WOULD_NOT_OPEN = "The file manager did not open. The files on the disc are in the list on this page."
UPDATE_NOT_ON_LINUX = "On Linux, the new Goldwing comes from the download page. Nothing was downloaded."


def runs_only_on_windows(name: str) -> str:
    """Somebody opened a Windows program from a disc's file list, on Linux."""
    return f"{name} is a Windows program, so {name} does not run on Linux."


def cannot_be_read(name: str) -> str:
    """Something in a disc's file list that is no file, or that the drive cannot read, on Linux."""
    return f"{name} could not be read, so {name} was not opened. The disc may be scratched or already out."


def left_to_you(name: str) -> str:
    """A Linux program in a disc's file list. Goldwing shows the file and starts nothing."""
    return f"{name} is a program. Goldwing does not start programs, so the file manager shows you the file."


def linux_game_button(kind: str) -> str:
    """A game in one file is copied off the disc. A folder is shown."""
    return LINUX_GAME_SHOW if kind == "folder" else LINUX_GAME_COPY


def linux_game_note(*, ours: bool, kind: str = "", instructions: str = "", image: bool = False) -> str:
    """The paragraph on a game disc's page, on Linux.

    ``kind`` is what the disc has for Linux ("packed", "appimage", "folder"),
    or nothing, which is most game discs. An image is a disc Goldwing has not
    looked inside, so nothing is said about what is on it.
    """
    if image:
        said = ["This is a We the Indies game" if ours else "This is a game from someone else"]
        said[0] += ", saved as a disc image."
        said.append(
            "Open the image in your file manager. Then open the folder that appears, from the Disc menu, "
            "and Goldwing says whether the game has a Linux version."
        )
        return " ".join(said)
    said = ["This is a We the Indies game." if ours else "This is a game from someone else."]
    if kind == "packed":
        said.append(
            "The Linux version is on this disc, packed in one file. Goldwing can copy the file to your "
            "Downloads folder. Unpack the copy there, then start the game from the folder that appears."
        )
    elif kind == "appimage":
        said.append(
            "The Linux version is on this disc, as one file. Goldwing can copy the file to your Downloads "
            "folder. In the copy's Properties, allow running the file as a program, then double-click the copy."
        )
    elif kind == "folder":
        said.append(
            "The Linux version is on this disc, in a folder. Goldwing can show you the folder. "
            "Copy the folder to your computer before you start the game."
        )
    else:
        said.append("The game needs Windows. The game and its disc menu do not run on Linux.")
        said.append("The files on the disc are below.")
    if kind and instructions:
        said.append(f"{instructions}, on the same disc, has the maker's own steps.")
    return " ".join(said)


def linux_update_offer(version: str, running: str) -> str:
    return (
        f"Goldwing {version} is out. You have {running}. "
        "Download the new one, then use the new file in place of the old one."
    )


if sys.platform == "linux":
    update_offer = linux_update_offer
    OPEN_GAME_MENU = LINUX_GAME_SHOW
    GAME_MENU_MISSING = LINUX_MENU_NEEDS_WINDOWS
    GAME_OURS = linux_game_note(ours=True)
    GAME_OURS_IMAGE = linux_game_note(ours=True, image=True)
    GAME_OTHER = linux_game_note(ours=False)
    GAME_OTHER_IMAGE = linux_game_note(ours=False, image=True)
    IMAGE_NOTE_GAME = GAME_OURS_IMAGE
    IMAGE_NOTE_DATA = (
        "A disc image. Goldwing can tell this is a disc, but cannot list the files inside. "
        "Open the image in your file manager. Then open the folder that appears, from the Disc menu."
    )
    DISC_GETS_UPDATES = _UPDATES_ON_WINDOWS
    DISC_HAS_CLOUD_SAVES = _CLOUD_SAVES_ON_WINDOWS
    WELCOME_BODY = (
        "An unprotected Blu-ray or DVD, an album, an audio CD, or a data disc from twenty years ago. "
        "Goldwing opens game discs too, and says whether the game has a Linux version. " + DROP_HINT
    )
    _everywhere = UNPROTECTED_ONLY
    UNPROTECTED_ONLY = _FILMS_AND_ALBUMS_ONLY
    PROTECTED_BLU_RAY = PROTECTED_BLU_RAY.replace(_everywhere, UNPROTECTED_ONLY)
    PROTECTED_DVD = PROTECTED_DVD.replace(_everywhere, UNPROTECTED_ONLY)
    EJECT_BY_HAND = (
        "Playback stopped. The disc did not come out. Another program may be using the disc: "
        "close that program, or press the button on the drive."
    )
