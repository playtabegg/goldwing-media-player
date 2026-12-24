"""The Player's one window.

It owns the engine, the drive watcher and the gamepad, and it is the only
place where those three meet. The rule it keeps: **a person never sees a
traceback**. Every path that can fail ends in :meth:`MainWindow.report`, which
takes a sentence.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import (
    QEvent,
    QRunnable,
    QStandardPaths,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent, QKeyEvent
from PyQt6.QtWidgets import (
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import outside, repairs, shelf, strings
from ..dvd import menu as menu_reader
from ..dvd.navigator import (
    FOLLOW,
    PLAY_CHAPTER,
    PLAY_TITLE,
    RESUME,
    SHOW_MENU,
    STOP,
    UNSUPPORTED,
)
from ..dvd.session import MenuSession
from ..engine.base import (
    AudioCdInfo,
    EngineEvent,
    EngineTitle,
    MediaTarget,
    PlaybackEngine,
    PlaybackState,
    Track,
)
from ..errands import Errands
from ..formats import dvd_vm as vm
from ..formats import ifo
from ..inputs.actions import SKIP_MS, VOLUME_STEP, PlayerAction
from ..inputs.gamepad import GamepadSource, XInputReader
from ..inputs.keymap import action_for
from ..optical import linux_game, mac_game, mac_images, opened, win_images
from ..optical.drives import DriveEventKind, DriveWatcher, OpticalDrive
from ..optical.identify import DiscKind, DiscProfile, album_copy_tracks
from ..optical.reader import DiscReader, ThreadedReader
from ..version import window_title
from . import artwork, awake, fit, theme, views
from .menu_surface import MenuSurface
from .prefs import IMAGE_SUFFIXES, Preferences, QtPreferences, remember
from .preview import PreviewPanel
from .reach import KeysPress
from .track_names import named, streams_of
from .transport import Mode, TransportBar
from .views import (
    AudioCdView,
    Banner,
    BrowserView,
    GameView,
    TitleListView,
    TopBar,
    VideoSurface,
    WelcomeView,
)

#: How often to look for a disc going in. A drive takes longer than this to
#: spin up, so nothing is gained by looking harder.
DRIVE_POLL_MS = 1500
#: The position readout only has to be right to the second.
TICK_MS = 250
#: A gamepad has to feel immediate, so it is read every frame-ish.
PAD_POLL_MS = 33
#: How long the chrome stays up in full screen once the mouse stops. Three
#: seconds: long enough to find a control, short enough to get out of the way.
CHROME_IDLE_MS = 3000
#: A menu called this early in a title and left again starts the title from its
#: beginning. It is the same place to a viewer, and asking libvlc to go there
#: while the first pictures are still arriving can end the title on the spot.
RESUME_FROM_MS = 1000
#: A page of a DVD's menu that takes longer than this to read is worth a word.
SLOW_PAGE_MS = 400
#: A title shorter than this can end when it likes. A longer one that runs out
#: before it is half played has not ended: the disc stopped being readable.
WHOLE_TITLE_MS = 60_000
#: How long quitting waits for a disc that was told to come out, or for a copy
#: to clear up after itself.
QUIT_WAIT = 2.0

#: And this long for a check for an update. Nobody sees it: the window is gone.
CHECK_WAIT = 1.0

#: How far a pressed chapter mark may sit from the time the document names
#: and still be the same chapter. An encoder snaps a mark to the nearest
#: keyframe, so a second or two of drift is normal and expected; ten seconds
#: is a different chapter.
CHAPTER_MATCH_MS = 4000


#: The actions that act on what is playing, beside the ones that move in a menu.
FOR_WHAT_IS_ON = frozenset(
    {
        PlayerAction.PLAY_PAUSE,
        PlayerAction.STOP,
        PlayerAction.SKIP_BACK,
        PlayerAction.SKIP_FORWARD,
        PlayerAction.PREVIOUS_CHAPTER,
        PlayerAction.NEXT_CHAPTER,
    }
)


#: Where a DVD keeps which of a film's sounds and subtitles were chosen.
THE_DVDS_CHOICES = frozenset({vm.SPRM_AUDIO_STREAM, vm.SPRM_SUBTITLE_STREAM})


def _name_for(mark_ms: int, chapters) -> str:
    """The document's name for a mark, matched on time.

    Empty when no chapter is close enough. An unnamed mark is honest; a mark
    wearing the next chapter's name is not.
    """
    best = ""
    closest = CHAPTER_MATCH_MS + 1
    for chapter in chapters:
        distance = abs(chapter.start_ms - mark_ms)
        if distance < closest:
            best, closest = chapter.title, distance
    return best


def licences_folder() -> Path | None:
    """The licences this Goldwing came with: inside the app, or in the checkout."""
    inside = getattr(sys, "_MEIPASS", None)
    places = [Path(inside) / "licences"] if inside else []
    places.append(Path(__file__).resolve().parents[2] / "licences")
    return next((place for place in places if place.is_dir()), None)


class MainWindow(QMainWindow):
    #: libvlc calls its listeners from its own threads. Touching a widget from
    #: one of those is how a player ends up frozen with the video still
    #: running, so every engine event crosses back onto the GUI thread here
    #: before anything looks at it.
    engine_event = pyqtSignal(object)
    #: A drive scan made off the interface thread, handed back to it.
    _drives_scanned = pyqtSignal(object)

    def __init__(
        self,
        engine: PlaybackEngine,
        *,
        watcher: DriveWatcher | None = None,
        gamepad: GamepadSource | None = None,
        reader: DiscReader | None = None,
        auto_play: bool = True,
        prefs: Preferences | None = None,
    ) -> None:
        super().__init__()
        self.engine = engine
        self.watcher = watcher or DriveWatcher()
        # Reading a disc touches an optical drive, which can take seconds. It
        # happens on a worker so the window keeps painting.
        self.reader: DiscReader = reader or ThreadedReader()
        self.profile: DiscProfile | None = None
        self.preview_mode = False
        self.auto_play = auto_play
        #: What the Player remembers between runs: window, volume, recent.
        self.prefs: Preferences = prefs if prefs is not None else QtPreferences()
        self._elapsed_ms = 0
        #: The DVD title playing, when one is. DVDs carry their structure in
        #: their IFOs, not in anything the engine can tell us.
        self._dvd_title: ifo.Title | None = None
        self._pending_seek_ms = 0
        #: The Blu-ray title to go to once the disc is playing. libvlc does not
        #: hear a title asked for while nothing is.
        self._pending_title: int | None = None
        #: A Blu-ray's title by the number the files give it, asked for before
        #: the engine had numbers of its own.
        self._wanted_title: int | None = None
        self._engines_list = False
        #: The menu that is up came by itself, after the end of the film.
        self._film_over = False
        #: The disc being read, until its answer is in.
        self._reading: Path | None = None
        #: What was picked to open the disc that is on.
        self._opened_by: Path | None = None
        #: Whether anything has been opened since Goldwing started, and the
        #: drives whose disc was there before that and has yet to be reported.
        self._opened_something = False
        self._there_at_start: set[str] | None = None
        #: The engine still holds a menu's video after the menu has been left.
        self._menu_was_last = False
        #: How long the DVD title has been running, by the clock on the wall.
        self._watched_ms = 0
        #: The last track of an album has run out.
        self._album_over = False
        #: The end of a film brought the panel up in full screen.
        self._panel_for_the_end = False
        self._volume = 100
        self._volume_before_mute = 100
        #: The title we asked for. libbluray reports First Play as the
        #: current title for the whole run of a feature, so what we chose is
        #: the only reliable answer to "what is playing".
        self._chosen_title: int | None = None
        #: The length the transport was last told about, so a disc that
        #: discovers its own duration late gets its chapter marks redrawn.
        self._known_duration_ms = 0
        #: A DVD menu, when one is up. Its own widget and its own video sink,
        #: so that if this path has a bad day, films still play.
        self._dvd_menu: MenuSession | None = None
        #: Where the film was when the menu was called for.
        self._resume_ms = 0
        #: What the DVD that is on remembers between its menus and its films.
        #: Nothing until its menus have been asked for the first time.
        self._dvd_memory: vm.Registers | None = None
        #: A DVD's title was opened, and these registers of the disc's say
        #: which sound or subtitles to put on, once the engine lists them.
        self._choices_due: frozenset[int] = frozenset()
        #: The sound and the subtitles chosen in the boxes before the disc was
        #: asked for anything. From then on its memory has them.
        self._chosen_by_hand: dict[int, int | None] = {}
        #: The DVD title that ended with nobody there, and whose menu we
        #: opened by ourselves. 0 once somebody does something.
        self._ended_alone = 0
        #: A page of its menu that is being read, by its generation.
        self._turning = 0
        #: Whether the side panel was showing before full screen took it away.
        self._panel_wanted = True
        #: Whether anything has actually played off the disc now in the
        #: drive. Cleared on every open, set on the first PLAYING.
        self._playing_started = False
        #: The audio CD track playing, when one is. A CD has no chapters
        #: and no titles the engine will talk about, so this is the only
        #: record of where on the disc we are.
        self._track = 0
        #: An album's locker copy on the audio CD page: its WAVs, one per track, played as files. Empty for a disc.
        self._album_copy: list[Path] = []
        #: Set in closeEvent. A worker's answer can still be queued when
        #: the window goes, and acting on it means driving a released
        #: engine.
        self._closing = False
        #: The update check, made the first time the Help menu asks for one
        #: and never before. The update package is not imported until then,
        #: so a disc plays whether or not that package works.
        self._update_check = None
        self._update_box = None
        #: macOS: the window fills the screen (its own green button does it too).
        self._filled = False
        #: Linux: what full screen was entered from. GNOME maximizes a window by
        #: itself on a small screen, and would find it shrunk afterwards.
        self._was_maximized = False
        #: What the sound and subtitle boxes were last given.
        self._shown_tracks: tuple | None = None
        #: macOS and Linux: the game's own version for them is on its way to Downloads.
        self._copying_mac_game = False
        self._after_the_copy = ("", "")
        self._mac = None
        self._linux = None
        #: Keeps the screen on for a film. On a Mac the half above does it.
        self._awake = awake.for_this_system() if repairs.ON else None
        self._errands = Errands()

        self.setWindowTitle(window_title())
        self.setWindowIcon(theme.window_icon())
        self.resize(*self._default_size())
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menus()
        KeysPress(self)
        remembered = self.prefs.geometry()
        if remembered:
            # After the UI, so a layout's minimum size cannot undo it. A
            # saved shape from a monitor that is gone is Qt's problem to
            # clamp; a shape that does not restore leaves the default.
            self.restoreGeometry(remembered)
        # Every label in the window, told not to render markup. A disc
        # supplies its own title, author and chapter names, and a QLabel
        # left on AutoText turns those into a document that fetches files.
        views.keep_labels_plain(self)

        self._scanning_drives = False
        self._drives_scanned.connect(self._on_drives_scanned)
        self.engine_event.connect(self._on_engine_event, Qt.ConnectionType.QueuedConnection)
        self.engine.add_listener(self.engine_event.emit)
        if repairs.ON:
            self._volume_before_mute = self.prefs.volume_before_mute() or 100
        saved_volume = self.prefs.volume()
        self._set_volume(saved_volume if saved_volume is not None else 100)

        self._gamepad = gamepad if gamepad is not None else GamepadSource()
        self._pad_reader = XInputReader()
        if sys.platform == "darwin":
            from .mac import MacTouches

            self._mac = MacTouches(self)
        #: Linux: sends the pointer on to libvlc, which hears nothing of it.
        self._film_pointer = None
        if sys.platform == "linux":
            from .film_pointer import FilmPointer
            from .linux import LinuxTouches

            self._linux = LinuxTouches(self)
            self._film_pointer = FilmPointer(self)

        self._drive_timer = QTimer(self)
        self._drive_timer.timeout.connect(self.poll_drives)
        self._drive_timer.start(DRIVE_POLL_MS)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start(TICK_MS)

        if self._gamepad.available:
            self._pad_timer = QTimer(self)
            self._pad_timer.timeout.connect(self._poll_gamepad)
            self._pad_timer.start(PAD_POLL_MS)

        self.poll_drives()

    # -- construction ------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.top_bar = TopBar()
        self.top_bar.toggle_panel.connect(self.toggle_panel)
        self.top_bar.go_home.connect(self.show_welcome)
        layout.addWidget(self.top_bar)

        self.banner = Banner()
        layout.addWidget(self.banner)

        self.stack = QStackedWidget()
        self.welcome = WelcomeView()
        self.welcome.open_folder.connect(self.choose_folder)
        self.welcome.open_image.connect(self.choose_image)
        self.welcome.open_drive.connect(lambda mount: self.open_path(Path(mount)))
        self.welcome.add_to_shelf.connect(self.choose_shelf_folder)
        self.welcome.open_shelf_entry.connect(lambda root: self.open_shelf_entry(Path(root)))

        self.video = VideoSurface()
        self.video.double_clicked.connect(self.toggle_fullscreen)

        self.titles = TitleListView()
        self.titles.play_title.connect(self.play_title)
        self.titles.play_main_feature.connect(self.play_main_feature)
        self.titles.open_menu.connect(lambda: self.do(PlayerAction.TOP_MENU))

        self.preview = PreviewPanel()
        self.preview.hide()

        self.player_page = QSplitter(Qt.Orientation.Horizontal)
        self.player_page.setHandleWidth(1)
        self.player_page.setChildrenCollapsible(False)
        self.player_page.addWidget(self.video)

        # The panel can leave. A film should be able to have the whole window
        # without going full screen, and a film is the point.
        self.panel = QWidget()
        self.panel.setObjectName("panel")
        self.panel.setMinimumWidth(360)
        side_layout = QVBoxLayout(self.panel)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(0)
        side_layout.addWidget(self.titles)
        side_layout.addWidget(self.preview)
        self.player_page.addWidget(self.panel)
        self.player_page.setStretchFactor(0, 1)
        self.player_page.setStretchFactor(1, 0)
        self.player_page.setSizes([1010, theme.PANEL_W])

        # A DVD menu draws itself: the surface owns the queued connection
        # that gets a frame from libvlc's thread onto this one.
        self.menu_surface = MenuSurface()
        self.menu_surface.button_clicked.connect(self._on_menu_click)
        self.menu_surface.cursor_moved.connect(self._on_menu_pointer)

        self.browser = BrowserView()
        self.browser.open_file.connect(self.open_from_browser)
        self.game = GameView()
        self.game.go_home.connect(self.show_welcome)
        self.game.open_menu.connect(self.open_game_menu_now)
        self.game.key_copied.connect(lambda: self.report(strings.KEY_COPIED, tone="notice"))
        self.game.open_file.connect(self.open_from_browser)
        self.audio_cd = AudioCdView()
        self.audio_cd.play_track.connect(self.play_track)

        for widget in (
            self.welcome,
            self.player_page,
            self.browser,
            self.game,
            self.audio_cd,
            self.menu_surface,
        ):
            self.stack.addWidget(widget)
        layout.addWidget(self.stack, 1)

        self.transport = TransportBar()
        self.transport.play_pause.connect(lambda: self.do(PlayerAction.PLAY_PAUSE))
        self.transport.stop.connect(self._stop_pressed)
        self.transport.seek.connect(self.engine.seek)
        self.transport.step.connect(
            lambda direction: self.do(
                PlayerAction.SKIP_FORWARD if direction > 0 else PlayerAction.SKIP_BACK
            )
        )
        self.transport.previous_chapter.connect(
            lambda: self.do(PlayerAction.PREVIOUS_CHAPTER)
        )
        self.transport.next_chapter.connect(lambda: self.do(PlayerAction.NEXT_CHAPTER))
        self.transport.top_menu.connect(lambda: self.do(PlayerAction.TOP_MENU))
        self.transport.volume_changed.connect(self._set_volume)
        self.transport.mute_toggled.connect(self.toggle_mute)
        self.transport.audio_track_chosen.connect(self.engine.select_audio_track)
        self.transport.subtitle_track_chosen.connect(self.engine.select_subtitle_track)
        self.transport.audio_track_chosen.connect(self._sound_was_chosen)
        self.transport.subtitle_track_chosen.connect(self._subtitles_were_chosen)
        self.transport.fullscreen.connect(self.toggle_fullscreen)
        self.transport.eject.connect(self.eject)
        self.transport.hide()
        layout.addWidget(self.transport)

        self.setCentralWidget(central)
        # The transport is the footer. A status bar under it was a second
        # strip of chrome, and with the play button it read as a doubled bar.
        self.statusBar().hide()

        # Full screen: the chrome fades once the pointer has been still for a
        # few seconds, and comes back on the first movement.
        self._chrome_timer = QTimer(self)
        self._chrome_timer.setSingleShot(True)
        self._chrome_timer.timeout.connect(self._hide_chrome)
        self.setMouseTracking(True)
        central.setMouseTracking(True)

    def _build_menus(self) -> None:
        bar = self.menuBar()

        disc_menu = bar.addMenu("&Disc")
        self._add(disc_menu, "Open a &folder…", self.choose_folder, "Ctrl+O")
        self._add(disc_menu, "Open a disc &image…", self.choose_image, "Ctrl+I")
        self.recent_menu = disc_menu.addMenu(strings.OPEN_RECENT)
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        self._fill_recent_menu()
        disc_menu.addSeparator()
        # W2: the shelf, and a game's own menu, by path and nothing else.
        add_shelf = self._add(disc_menu, strings.ADD_TO_SHELF, self.choose_shelf_folder)
        add_shelf.setToolTip(strings.ADD_TO_SHELF_TIP)
        add_shelf.setStatusTip(strings.ADD_TO_SHELF_TIP)
        self.game_menu_action = self._add(disc_menu, strings.OPEN_GAME_MENU, self.open_game_menu_now)
        self.game_menu_action.setEnabled(False)
        disc_menu.addSeparator()
        self._add(disc_menu, strings.GO_HOME, self.show_welcome)
        self._add(disc_menu, "&Eject", self.eject, "Ctrl+E")
        disc_menu.addSeparator()
        if sys.platform == "darwin":
            self._add(disc_menu, strings.MAC_CLOSE_WINDOW, self.close, "Ctrl+W")
        leave = self._add(disc_menu, "E&xit", self.close, "Ctrl+Q")
        # A Mac keeps this one and About in the menu with the program's name.
        leave.setMenuRole(QAction.MenuRole.QuitRole)

        play_menu = bar.addMenu("&Play")
        self._add(play_menu, strings.PLAY_MAIN_FEATURE, self.play_main_feature)
        self._add(play_menu, "Play / pause", lambda: self.do(PlayerAction.PLAY_PAUSE), "Space")
        self._add(play_menu, "Stop", self._stop_pressed)
        play_menu.addSeparator()
        self._add(play_menu, "Top menu", lambda: self.do(PlayerAction.TOP_MENU), "M")
        self._add(play_menu, "Pop-up menu", lambda: self.do(PlayerAction.POPUP_MENU), "P")
        play_menu.addSeparator()
        self._add(
            play_menu, "Previous chapter", lambda: self.do(PlayerAction.PREVIOUS_CHAPTER), "B"
        )
        self._add(play_menu, "Next chapter", lambda: self.do(PlayerAction.NEXT_CHAPTER), "N")
        self._play_actions = [item for item in play_menu.actions() if not item.isSeparator()]
        self._offer_the_play_menu()

        view_menu = bar.addMenu("&View")
        self._add(view_menu, "Full screen", self.toggle_fullscreen, "F")
        view_menu.addSeparator()
        self.preview_action = QAction(strings.PREVIEW_TITLE, self, checkable=True)
        self.preview_action.triggered.connect(self.set_preview_mode)
        view_menu.addAction(self.preview_action)
        view_menu.addSeparator()
        # The fallback for a graphics card that shows video wrong (the audit of 8 Sep 2026; his word of 2 Oct):
        # remembered, and started with --no-hardware-decoding it is on for this run whatever was remembered.
        self.software_action = QAction(strings.SOFTWARE_DECODING, self, checkable=True)
        self.software_action.setToolTip(strings.SOFTWARE_DECODING_TIP)
        self.software_action.setStatusTip(strings.SOFTWARE_DECODING_TIP)
        if self.prefs.software_decoding():
            self.engine.set_software_decoding(True)
        self.software_action.setChecked(self.engine.software_decoding)
        self.software_action.triggered.connect(self.set_software_decoding)
        view_menu.addAction(self.software_action)
        # Goldwing for Linux decodes everything itself, so there is nothing to switch.
        self.software_action.setVisible(sys.platform != "linux")

        if sys.platform == "darwin":
            window_menu = bar.addMenu(strings.MAC_WINDOW_MENU)
            self._add(window_menu, strings.MAC_MINIMIZE, self.showMinimized, "Ctrl+M")
            self._add(window_menu, strings.MAC_ZOOM, self._zoom)

        help_menu = bar.addMenu("&Help")
        self._add(help_menu, strings.UPDATE_MENU, self.check_for_updates)
        help_menu.addSeparator()
        # The log a stuck person is told about, reachable without a command line (audit of 8 Sep 2026, PLAYERUX-9).
        self.log_action = QAction(strings.HELP_LOG, self, checkable=True)
        self.log_action.triggered.connect(self.set_logging)
        help_menu.addAction(self.log_action)
        self._add(help_menu, strings.HELP_DIAGNOSTICS, self.open_diagnostics_folder)
        self._add(help_menu, strings.HELP_SUPPORT, self.write_to_us)
        if sys.platform in ("darwin", "linux"):
            self._add(help_menu, strings.HELP_LICENCES, self.open_licences)
        help_menu.addSeparator()
        about = self._add(help_menu, strings.ABOUT_TITLE, self.show_about)
        about.setMenuRole(QAction.MenuRole.AboutRole)

    def _offer_the_play_menu(self) -> None:
        """The Play menu is for a disc that plays. On any other page there is nothing to press it for."""
        for item in self._play_actions:
            item.setEnabled(self._can_play or not repairs.ON)

    def _fill_recent_menu(self) -> None:
        """The last few folders and images opened by hand, newest first."""
        menu = self.recent_menu
        menu.clear()
        recent = self.prefs.recent()
        if not recent:
            empty = menu.addAction(strings.RECENT_EMPTY)
            empty.setEnabled(False)
            return
        for path in recent:
            action = menu.addAction(str(path))
            action.triggered.connect(lambda _checked=False, p=path: self.open_path(p))
        menu.addSeparator()
        menu.addAction(strings.CLEAR_RECENT, self._forget_recent)

    def _forget_recent(self) -> None:
        self.prefs.set_recent([])
        self.prefs.sync()
        self._fill_recent_menu()

    def _remember(self, path: Path) -> None:
        """Only what a person chose: a folder or an image, never a drive,
        and nothing that lives on a drive a disc can leave."""
        known = self.watcher.drives
        drives = known() if callable(known) else known
        roots = {d.mount for d in drives}
        updated = remember(self.prefs.recent(), path, drive_roots=roots)
        if updated != self.prefs.recent():
            self.prefs.set_recent(updated)
            self.prefs.sync()

    # -- drag and drop -----------------------------------------------------

    @staticmethod
    def _dropped_path(event) -> Path | None:
        mime = event.mimeData()
        if mime is None or not mime.hasUrls():
            return None
        for url in mime.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_dir() or path.suffix.lower() in IMAGE_SUFFIXES:
                return path
        return None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._dropped_path(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        path = self._dropped_path(event)
        if path is None:
            event.ignore()
            return
        event.acceptProposedAction()
        self.open_path(path)

    def _add(self, menu, text: str, slot, shortcut: str = "") -> QAction:
        action = QAction(text, self)
        # A Mac moves items by guessing at their words. Only the two that are
        # meant to move are told to.
        action.setMenuRole(QAction.MenuRole.NoRole)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    # -- opening things ----------------------------------------------------

    def poll_drives(self) -> None:
        """What is in the drives now, and what to do about it.

        Asking Windows can take seconds while a drive spins up, and the timer
        fires on the interface thread: the window froze for as long (audit of
        8 Sep 2026, PLAYERUX-15). The real scan now runs on a worker; one at
        a time, so a slow drive makes the next tick skip rather than queue.
        """
        if not self.watcher.slow:
            try:
                drives = self.watcher.scan()
            except OSError:
                return
            self._apply_drive_scan(drives)
            return
        if self._scanning_drives:
            return
        self._scanning_drives = True
        if repairs.ON:
            self._errands.run(self.watcher.scan, self._on_drives_scanned)
            return
        watcher, scanned = self.watcher, self._drives_scanned

        class _Scan(QRunnable):
            def run(self) -> None:
                try:
                    drives: object = watcher.scan()
                except OSError:
                    drives = None
                scanned.emit(drives)

        job = _Scan()
        job.setAutoDelete(True)
        (QThreadPool.globalInstance() or QThreadPool(self)).start(job)

    def _on_drives_scanned(self, drives: object) -> None:
        self._scanning_drives = False
        if drives is not None and not self._closing:
            self._apply_drive_scan(drives)  # type: ignore[arg-type]

    def _apply_drive_scan(self, drives: list) -> None:
        events = self.watcher.apply(drives)
        self.welcome.set_drives(self.watcher.drives)
        # A Mac can need several looks before a disc is ready to be opened, so
        # the discs that were there first are remembered until they are.
        loaded = {drive.key for drive in drives if drive.has_media or drive.settling or drive.unreadable}
        waiting = loaded if self._there_at_start is None else self._there_at_start & loaded
        self._there_at_start = waiting
        for event in events:
            if event.kind is DriveEventKind.INSERTED:
                there_first = event.drive.key in waiting
                waiting.discard(event.drive.key)
                if repairs.ON and there_first and self._opened_something:
                    # Somebody opened Goldwing with a film, or has chosen one
                    # since. A disc that was in the drive all along is offered
                    # on the Home page and does not push in front of it.
                    continue
                self.on_disc_inserted(event.drive)
            elif event.kind in (DriveEventKind.EJECTED, DriveEventKind.REMOVED):
                if self.profile is not None and self.profile.root == event.drive.root:
                    self.stop()
                    if repairs.ON and self._reading is not None and event.drive.root not in (
                        self._reading, *self._reading.parents
                    ):
                        # Another disc is on its way, and it is not this one.
                        continue
                    self.show_welcome()

    def on_disc_inserted(self, drive) -> None:
        if self.auto_play:
            self.open_path(drive.root, label=drive.label)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open a disc folder")
        if folder:
            self.open_path(Path(folder))

    def choose_image(self) -> None:
        kinds = "*.iso *.img *.bin"
        if sys.platform == "linux":
            # GNOME's own window for this goes by the case, and leaves out FILM.ISO.
            kinds = " ".join((kinds, kinds.title(), kinds.upper()))
        image, _ = QFileDialog.getOpenFileName(
            self, "Open a disc image", "", f"Disc images ({kinds});;All files (*)"
        )
        if image:
            self.open_path(Path(image))

    def open_from_browser(self, path: Path) -> None:
        """Somebody double-clicked a file in the disc's file listing.

        Not every file on a data disc is a disc. Handing a README to the disc
        reader threw the listing away, put the welcome screen up and said
        "That is a file, not a disc" — for doing the one obvious thing the
        listing invites. A file goes to whatever opens it on this machine;
        the listing stays where it is.
        """
        if sys.platform == "darwin" and mac_game.is_app(path):
            self._open_on_this_mac(path, strings.MAC_GAME_OPENED)
            return
        if path.is_dir() or path.suffix.lower() in (".iso", ".img", ".bin"):
            self.open_path(path)
            return
        if sys.platform == "darwin":
            if mac_game.is_windows_program(path):
                self.report(strings.windows_program(path.name), tone="notice")
                return
            mac_images.shared().lend(path)
        if sys.platform == "linux":
            self._open_on_linux(path)
            return
        if win_images.inside_one(path):
            self.report(strings.IN_AN_IMAGE, tone="notice")
            return
        self._open_outside(
            QUrl.fromLocalFile(str(path)),
            lambda: self.report(strings.cannot_open_file(path.name), tone="notice"),
        )

    def _open_outside(self, url: QUrl, otherwise: Callable[[], None] = lambda: None) -> None:
        """Hand a file, a folder or an address to whatever opens it on this computer."""
        if sys.platform == "linux":
            address = bytes(url.toEncoded()).decode("ascii")
            self._errands.run(
                lambda: outside.open_outside(address), lambda opened: None if opened else otherwise()
            )
            return
        if not QDesktopServices.openUrl(url):
            otherwise()

    def open_path(self, path: Path, *, label: str = "", preview: bool = False) -> None:
        """Look at what is there, then hand the right thing to the engine.

        The looking happens on a worker: an optical drive can spin up, seek
        and retry for seconds, and a window that stops painting while it does
        looks broken.
        """
        if (
            not preview
            and self.profile is not None
            and (path in (self.profile.root, self.profile.image) or (repairs.ON and path == self._opened_by))
            and self.engine.state.is_active
        ):
            # Opening what is already open used to restart it from the
            # beginning without a word, which is not what anyone means by it.
            if repairs.ON and self._reading is not None:
                self._back_to_what_is_on()
            return
        # Whatever was on before is over: its menu session holds the engine's
        # frame callback, and leaving it running means the arrow keys go on
        # driving a menu that is no longer on the screen.
        self.leave_dvd_menu(resume=False)
        if self.preview_mode and not preview:
            self.set_preview_mode(False)
        if not repairs.ON:
            self._playing_started = False
        self.banner.hide()
        self.top_bar.set_where(strings.READING_DISC)
        self.top_bar.set_home_visible(True)
        # Something has to say the drive is being read. It is the one moment
        # the Player can look like it has stopped working.
        self.transport.set_mode(Mode.READING)
        self.transport.show()
        if not repairs.ON:
            self._chosen_title = None
        artwork.forget()
        # The last copy's key does not sit on the screen while another disc is read (the re-read of 2 Oct).
        self.game.forget()
        self._opened_something = True
        self._reading = path
        self.reader.read(path, label, lambda profile: self._on_disc_read(path, profile))

    def _back_to_what_is_on(self) -> None:
        """The disc being read is not wanted: the one still playing was asked for again."""
        self.reader.cancel()
        self._reading = None
        self._turning = 0
        self.top_bar.set_where("")
        self.transport.set_mode(Mode.MENU if self.in_menu else Mode.PLAYBACK)
        self._rest_the_bar()

    def _on_disc_read(self, path: Path, profile: DiscProfile) -> None:
        if self._closing:
            return
        self._reading = None
        if repairs.ON:
            # A menu can have come up since, and it is the last disc's.
            self.leave_dvd_menu(resume=False)
        if sys.platform == "win32" and self.profile is not None and self.profile.image is not None:
            # Its image is about to go. libvlc takes a second to stop a film that
            # has gone from under it, and none to stop one that is still there.
            self.engine.stop()
        self.profile = profile
        # The BDMV or VIDEO_TS folder of a disc opens the disc it is in, so the
        # path that was picked need not be the disc's own.
        self._opened_by = path
        if repairs.ON:
            # Only now. What was on goes on playing while the next disc is
            # read, and may be gone back to.
            self._chosen_title = None
            self._playing_started = False
            self._dvd_title = None
            self._menu_was_last = False
            self._film_over = False
            self._dvd_memory = None
            self._chosen_by_hand = {}
            self._watched_ms = 0
            self._engines_list = False
            self._album_over = False
            self._forget_what_was_coming()
            self._offer_the_play_menu()
        if (images := opened.here()) is not None:
            # The image that was open is finished with, whatever this is.
            images.shared().keep_only(
                profile.root if profile.image is not None else None, profile.image or path
            )
        self.transport.set_mode(Mode.PLAYBACK)
        # The disc's name is on the page and in the window title. Putting it
        # in the top bar as well was a second header next to the bird.
        self.top_bar.set_where("")
        self.top_bar.set_home_visible(True)

        # A disc somebody paid for deserves the whole reason, not a shrug.
        if profile.protection == "aacs":
            self._say_locked(strings.PROTECTED_BLU_RAY_TITLE, strings.PROTECTED_BLU_RAY)
            return
        if profile.protection == "css":
            self._say_locked(strings.PROTECTED_DVD_TITLE, strings.PROTECTED_DVD)
            return
        if profile.problem:
            self.report(profile.problem)
            # A refusal is not advice. Saying "the Player will not open it" and
            # then opening it is worse than either on its own, and on a damaged
            # seek index it is the crash the message exists to prevent.
            if profile.refuses or not profile.titles:
                self.show_welcome(keep_message=True)
                return

        if profile.kind is DiscKind.EMPTY:
            self.report(strings.DRIVE_EMPTY, tone="notice")
            self.show_welcome(keep_message=True)
            return
        if profile.kind is DiscKind.UNREADABLE:
            self.show_welcome()
            return
        # A disc that read as a disc, chosen by hand: worth a place in Recent.
        self._remember(path)
        if profile.kind is DiscKind.AUDIO_CD:
            self.open_audio_cd(profile)
            return
        # W2: a game disc in the drive can open its own menu from the Disc menu.
        # On a Mac and on Linux the same item is for the version made for them,
        # on a disc that carries one, and says what the button on the page says.
        if sys.platform == "darwin":
            game = mac_game.find(profile.root) if profile.kind is DiscKind.GAME_DISC else None
            self.game_menu_action.setEnabled(game is not None)
            self.game_menu_action.setText(strings.mac_game_button(game.kind.value if game is not None else ""))
        elif sys.platform == "linux":
            ours = linux_game.on(profile) if profile.kind is DiscKind.GAME_DISC else None
            self.game_menu_action.setEnabled(ours is not None)
            self.game_menu_action.setText(strings.linux_game_button(ours.kind.value if ours is not None else "folder"))
        else:
            self.game_menu_action.setEnabled(
                profile.kind is DiscKind.GAME_DISC
                and profile.ours
                and shelf.menu_executable(profile.root) is not None
            )
        if repairs.ON and profile.browsable:
            # The page that is coming has no controls on it, so nothing may go
            # on playing behind it.
            self.stop()
        if profile.kind is DiscKind.GAME_DISC:
            self.game.show_disc(profile)
            self.stack.setCurrentWidget(self.game)
            self.transport.hide()
            self.top_bar.set_panel_available(False)
            if self._filled:
                self._dress_for_the_screen()
            self.setWindowTitle(window_title(profile.display_name))
            return
        if profile.browsable:
            self.browser.show_disc(profile)
            self.stack.setCurrentWidget(self.browser)
            self.transport.hide()
            self.top_bar.set_panel_available(False)
            if self._filled:
                self._dress_for_the_screen()
            self.setWindowTitle(window_title(profile.display_name))
            return

        if profile.kind is DiscKind.DVD_VIDEO:
            if profile.root.is_file():
                self.start(MediaTarget.dvd(profile.root), profile)
                return
            self.start_dvd(profile)
            return
        self.start(MediaTarget.blu_ray(profile.root), profile)

    def open_audio_cd(self, profile: DiscProfile) -> None:
        self._album_copy = album_copy_tracks(profile.root)
        info = self._audio_cd_info(profile)
        named = info.album or profile.album
        album = named or profile.display_name
        self.audio_cd.show_disc(
            profile, info.names(), album=album, artist=info.artist or profile.artist
        )
        self.stack.setCurrentWidget(self.audio_cd)
        self.transport.set_chapters([])
        # A CD has tracks, not chapters, and the skip buttons hide themselves
        # when there are no chapters. On a CD they are the whole interaction,
        # so they are asked for by name.
        self.transport.set_skip_available(len(profile.titles) > 1)
        if repairs.ON:
            self.transport.set_menu_available(False)
        self.transport.set_mode(Mode.PLAYBACK)
        self.top_bar.set_panel_available(False)
        self.transport.show()
        if self._filled:
            self._dress_for_the_screen()
        self.setWindowTitle(window_title(named or strings.AUDIO_CD))
        self.play_track(0)

    def _audio_cd_info(self, profile: DiscProfile) -> AudioCdInfo:
        """What the disc says about itself, when the engine can ask it.

        A disc that will not tell us its track names is not an error; it is a
        disc with no CD-TEXT, and it gets numbered tracks and a drawn face.
        """
        reader = getattr(self.engine, "audio_cd_info", None)
        if not callable(reader) or self._album_copy or any(t.duration_ms for t in profile.titles):
            # A locker copy has no disc to ask: its tracks are files. On Linux
            # the disc has been asked already, when it was read.
            return AudioCdInfo()
        try:
            return reader(MediaTarget.audio_cd(str(profile.root)))
        except Exception:
            return AudioCdInfo()

    def play_track(self, index: int) -> None:
        if self.profile is None:
            return
        if not 0 <= index < max(1, len(self.profile.titles)):
            return
        self._track = index
        self._album_over = False
        self._playing_started = False
        self.audio_cd.set_playing(index)
        if index < len(self._album_copy):
            self.engine.open(MediaTarget.file(self._album_copy[index]))
            return
        self.engine.open(MediaTarget.audio_cd(str(self.profile.root), track=index))

    def _step_track(self, direction: int) -> bool:
        """Next or previous track. False when there is no such track.

        Back goes to the start of this one first, then to the one before, the
        way it does on every CD player anyone has ever used.
        """
        if self.profile is None or self.profile.kind is not DiscKind.AUDIO_CD:
            return False
        if direction < 0 and self.engine.position_ms > 3000:
            if self._album_over:
                self.play_track(self._track)
            else:
                self.engine.seek(0)
            return True
        target = self._track + direction
        if not 0 <= target < len(self.profile.titles):
            return False
        self.play_track(target)
        return True

    def _play_next_track(self) -> bool:
        return self._step_track(1)

    def start(self, target: MediaTarget, profile: DiscProfile) -> None:
        self.stack.setCurrentWidget(self.player_page)
        self.top_bar.set_panel_available(True)
        self.transport.show()
        self.titles.show_profile(profile)
        if self._filled:
            self._dress_for_the_screen()
        self.transport.set_menu_available(profile.has_menu)
        self.setWindowTitle(window_title(profile.display_name))
        self.engine.set_video_window(self.video.native_handle())
        self.engine.open(target)
        self.video.setFocus()

    def start_dvd(self, profile: DiscProfile) -> None:
        """Show a DVD's titles, then start whichever one is the feature."""
        self.stack.setCurrentWidget(self.player_page)
        self.top_bar.set_panel_available(True)
        self.transport.show()
        self.titles.show_profile(profile)
        if self._filled:
            self._dress_for_the_screen()
        self.transport.set_menu_available(profile.has_menu)
        self.setWindowTitle(window_title(profile.display_name))
        self.engine.set_video_window(self.video.native_handle())
        self.video.setFocus()
        if profile.main_feature is not None:
            self.play_title(profile.main_feature)
        elif repairs.ON:
            self.stop()  # Nothing here to play, and the last disc is not here either.

    def _publish_chapters(self) -> None:
        """Put the disc's chapter marks on the scrub bar, named where we can.

        The marks come from the disc; the names come from the document the
        factory wrote. They are matched **by time**, not by position, and
        that is the whole point of this method.

        Position looks right and is wrong. The factory always presses a mark
        at zero, whether or not the author put a chapter there — a playlist
        with no marks is not seekable at all — and it drops any mark that
        falls past the end of the film. So the two lists are different
        lengths on most discs, and pairing them by index shifts every name
        onto the chapter before it. On a film whose author did not type a
        chapter at 0:00, which is most of them, every single name was wrong.
        """
        if repairs.ON and self.profile is not None and self.profile.kind is DiscKind.AUDIO_CD:
            # An album has none, and saying so puts away the two skip buttons
            # it goes from track to track with.
            return
        marks = self._chapter_marks()
        chapters = self.profile.meta.movie.chapters if self._has_named_chapters else ()
        self.transport.set_chapters(
            [(mark, _name_for(mark, chapters)) for mark in marks]
        )

    @property
    def _has_named_chapters(self) -> bool:
        return (
            self.profile is not None
            and self.profile.meta is not None
            and self.profile.meta.movie is not None
            and bool(self.profile.meta.movie.chapters)
        )

    def _play_dvd_title(self, number: int) -> bool:
        """Open one DVD title: its own VOBs, seeked to where the title starts."""
        if self.profile is None:
            return False
        try:
            disc = ifo.read(self.profile.root)
        except ifo.IfoError:
            self.report(strings.CANNOT_READ_DISC)
            return False
        title = disc.title(number)
        if title is None or (repairs.ON and title.only_commands):
            self.report(strings.NOTHING_TO_PLAY)
            return False
        vobs = disc.vob_files(title)
        if not vobs:
            self.report(strings.NOTHING_TO_PLAY)
            return False

        self._dvd_title = title
        self._menu_was_last = False
        self._film_over = False
        self._ended_alone = 0
        self._watched_ms = 0
        if repairs.ON and title.sectors:
            # Several titles can share one title set's stream. The engine is
            # given this one alone, so it starts at its start, and it ends.
            title = self._dvd_title = replace(title, start_ms=0)
        self._choices_due = THE_DVDS_CHOICES
        self.engine.open(
            MediaTarget.dvd_title(
                vobs, sectors=title.sectors, streams=streams_of(title), places=title.places
            )
        )
        # Without that, a title that is not the first one starts partway in.
        self._pending_seek_ms = title.start_ms if title.start_ms else 0
        return True

    # -- DVD menus ---------------------------------------------------------
    #
    # A DVD menu is the one thing in the Player that does not go through the
    # ordinary playback path, and it is kept that way on purpose. Its video
    # goes through a buffer rather than a window, because the subpicture and
    # the highlight have to be composited over the picture and nothing can be
    # composited over video the graphics card is painting straight to a
    # window. Leaving the menu puts everything back the way films need it.

    def show_dvd_menu(self, *, kind: str = "", title_set: int | None = None, asked: bool = True) -> bool:
        """Ask for this DVD's menu. False when the disc is not a DVD.

        The read happens off the interface's thread (``reader.run``): it is
        seconds on a warm cache and twenty off a drive, and it used to
        freeze the window for all of it. ``_menu_read`` puts the menu up
        when the answer lands; a stale answer (the user left, ejected, or
        asked again) is dropped by generation.

        ``title_set`` names the menu's title set; a button that jumps to
        another set's menu says which, and the film's own set is the
        default, so a submenu is read from where it actually lives.

        ``asked`` is False when nobody did: the film ended, and its menu is
        what comes next.
        """
        if self.profile is None or self.profile.kind is not DiscKind.DVD_VIDEO:
            return False
        if repairs.ON and self._reading is not None:
            return False  # Another disc is being read, and would open underneath it.

        if self._dvd_menu is None:
            # Only the FIRST menu remembers where the film was. A submenu
            # opened from a menu would otherwise record the menu loop's own
            # position, and "resume" would restart the film from the top.
            self._resume_ms = self.engine.position_ms
            if repairs.ON and self._pending_seek_ms:
                # It is on its way there, and has not said so yet.
                self._resume_ms = self._pending_seek_ms
        # A menu opened over a menu keeps the old one on screen until the
        # new one has been read; it is taken down in _menu_read, so a slow
        # read never shows a dead surface and a failed one leaves the menu
        # the viewer had.

        chosen_set = title_set or getattr(self._dvd_title, "title_set", 0) or 1
        root = self.profile.root
        self._menu_generation = getattr(self, "_menu_generation", 0) + 1
        generation = self._menu_generation
        memory, chosen = self._disc_memory(), dict(self._chosen_by_hand)
        film = self._dvd_title
        on = (film.title_set, film.title_set_title) if film is not None else None
        if asked:
            self._ended_alone = 0
        self.transport.set_mode(Mode.READING, waiting_for=strings.READING_MENU)
        self.transport.show()
        self.reader.run(
            "dvd menu",
            lambda: menu_reader.read(
                root, title_set=chosen_set, kind=kind, registers=memory, chosen=chosen, on=on
            ),
            lambda found: self._menu_read(found, generation, asked=asked),
        )
        return True

    def _disc_memory(self) -> vm.Registers | None:
        """What this DVD remembers, and what is on now, for its commands to read."""
        memory = self._dvd_menu.memory if self._dvd_menu is not None else self._dvd_memory
        if memory is None:
            return None
        memory = memory.copy()
        if self._dvd_title is not None:
            memory.system[vm.SPRM_TITLE] = self._dvd_title.number
            memory.system[vm.SPRM_VTS_TITLE] = self._dvd_title.title_set_title
        return memory

    def _turn_the_page(self, work, done) -> None:
        """Read another page of the menu, with the one that is up left on the screen.

        A disc in a drive can take its time over it, and then the bar says so.
        """
        self._menu_generation = getattr(self, "_menu_generation", 0) + 1
        generation = self._turning = self._menu_generation

        def arrived(found) -> None:
            if self._turning == generation:
                self._turning = 0
            if self._closing or generation != self._menu_generation:
                return
            done(found)

        def say_so() -> None:
            if self._turning == generation == self._menu_generation:
                self.transport.set_mode(Mode.READING, waiting_for=strings.READING_MENU)

        self.reader.run("dvd menu", work, arrived)
        if self._turning == generation:
            QTimer.singleShot(SLOW_PAGE_MS, say_so)

    def _follow_a_button(self, link: vm.Instruction) -> None:
        session = self._dvd_menu
        if session is None or session.menu is None or self._reading is not None:
            return
        self._ended_alone = 0
        menu, memory = session.menu, session.memory
        self._turn_the_page(
            lambda: menu_reader.follow(menu, link, memory),
            lambda found: self._menu_read(found, self._menu_generation),
        )

    def _menu_ran_out(self) -> None:
        """The page that is up has been shown to its end. The disc says what is next."""
        session = self._dvd_menu
        page = session.page
        if page is None:
            session.go_round()
            return
        if page.stays:
            return

        def go_on() -> None:
            if self._closing or self._dvd_menu is not session:
                return
            if self._turning == self._menu_generation:
                # Somebody has just pressed a button. That goes first.
                QTimer.singleShot(SLOW_PAGE_MS, go_on)
                return
            menu, before = session.menu, session.memory
            after = before.copy()
            self._turn_the_page(
                lambda: menu_reader.carry_on(menu, after),
                lambda found: self._went_on(found, before),
            )

        if page.still_seconds:
            QTimer.singleShot(page.still_seconds * 1000, go_on)
        else:
            go_on()

    def _went_on(self, found, before: vm.Registers) -> None:
        session = self._dvd_menu
        if session is None:
            return
        if self.transport.mode is Mode.READING:
            self.transport.set_mode(Mode.MENU)
        if isinstance(found, menu_reader.DiscMenu):
            if found.page.key != session.page.key:
                self._menu_read(found, self._menu_generation, asked=False)
                return
            session.remember(found.navigator.registers, since=before)
            self._redraw_menu()
        elif found is not None and found.action.kind in (PLAY_TITLE, PLAY_CHAPTER, RESUME):
            if not (self._would_go_on_for_ever(found.action) and session.menu.navigator.active):
                self._menu_read(found, self._menu_generation, asked=False)
                return
        # The same page again. So does one whose disc says no more, or says to
        # stop: a menu that goes dark by itself is no use to anybody.
        session.go_round()

    def _take_detour(self, found: menu_reader.Detour, *, asked: bool) -> None:
        """The disc's commands led to a film, and not to a page of its menu."""
        if not asked and self._would_go_on_for_ever(found.action):
            self.leave_dvd_menu(resume=False)
            self.transport.set_mode(Mode.PLAYBACK)
            self._say_it_is_over()
            return
        self.transport.set_mode(Mode.MENU if self._dvd_menu is not None else Mode.PLAYBACK)
        if self._dvd_menu is not None:
            self._dvd_menu.remember(found.registers)
        elif asked and self.engine.state.is_active:
            # Somebody asked for the menu, and all that is behind it is a film.
            # The one that is on is not to be started over for that.
            self.report(strings.NO_DVD_MENU, tone="notice")
            return
        else:
            self._dvd_memory = found.registers
        self._carry_out(found.action, pressed=asked)

    def _would_go_on_for_ever(self, action) -> bool:
        """Is that the title that has just ended, with nobody there who wants it again?

        It said nothing about what comes after it, so the menu was our idea and
        not the disc's. When all that is behind the menu is the same film, it
        would play again and again to an empty room.
        """
        return (
            action.kind in (PLAY_TITLE, PLAY_CHAPTER)
            and self._ended_alone != 0
            and action.title == self._ended_alone
        )

    def _menu_read(self, found, generation: int, *, asked: bool = True) -> None:
        """The menu came back from the reader; put it up if it is still wanted."""
        if self._closing or generation != getattr(self, "_menu_generation", 0):
            return
        if found is None:
            # The menu that is still up keeps its bar.
            still_up = repairs.ON and self._dvd_menu is not None
            self.transport.set_mode(Mode.MENU if still_up else Mode.PLAYBACK)
            self.report(strings.NO_DVD_MENU, tone="notice")
            return
        if isinstance(found, menu_reader.Detour):
            self._take_detour(found, asked=asked)
            return

        if found.page is not None and self._dvd_menu is not None and self._dvd_menu.can_turn_to(found):
            self._pending_seek_ms = 0
            self._dvd_menu = self._dvd_menu.turned_to(found)
            session = self._dvd_menu
            self.menu_surface.show_menu_with_its_picture(
                has_come=lambda: session.has_its_picture, **session.presentation()
            )
            self.transport.set_mode(Mode.MENU)
            self._heed_the_entry(found, asked=asked)
            return
        if self._dvd_menu is not None:
            # The old one lets go of the engine before the new one takes it,
            # or its buffer and its callbacks are both left behind.
            self._dvd_menu.stop()
            self._dvd_menu = None
        if repairs.ON:
            # A film still on its way was to begin part way in. The menu's own
            # video is not to be sent there.
            self._pending_seek_ms = 0
        session = MenuSession(self.engine)
        session.start_with(found, on_frame=self.menu_surface.frame_ready.emit)
        self._dvd_menu = session
        self._menu_was_last = False
        buffer = session.buffer
        if buffer is not None:
            self.menu_surface.attach_buffer(
                buffer,
                session.width,
                session.height,
                getattr(self.engine, "frame_lock", lambda: None)(),
            )
        self.menu_surface.show_menu(**session.presentation())
        self.stack.setCurrentWidget(self.menu_surface)
        self.transport.set_mode(Mode.MENU)
        self.menu_surface.setFocus()
        self._heed_the_entry(found, asked=asked)

    def _heed_the_entry(self, found: menu_reader.DiscMenu, *, asked: bool) -> None:
        """The disc's own entry action.

        A menu that arrives with a button already activated says what to do,
        and it used to be dropped. A menu whose entry action is another menu is
        a loop by definition (each read would re-enter here), so that one is
        declined.
        """
        entry = found.entry_action
        if entry is not None and entry.kind in (SHOW_MENU, FOLLOW):
            self.report(strings.menu_command_unsupported("a menu that opens a menu on arrival"), tone="notice")
        elif entry is not None and (asked or not self._would_go_on_for_ever(entry)):
            # Whoever pressed Play or Menu wanted what the menu says.
            self._carry_out(entry, pressed=asked)

    def leave_dvd_menu(self, *, resume: bool = True) -> None:
        """Take the menu down and give the engine back to the film.

        The screen is restored whether or not a session is up. A submenu
        that never came up after a menu that did (a dead submenu) left
        ``_dvd_menu`` empty and the surface current, and the early return
        that used to sit here stranded the viewer on a blank surface.
        """
        # Anything still being read for the menu we are leaving is stale now.
        self._menu_generation = getattr(self, "_menu_generation", 0) + 1
        surface_up = self.stack.currentWidget() is self.menu_surface
        if self._dvd_menu is None and not surface_up:
            return
        if self._dvd_menu is not None:
            if repairs.ON:
                self._dvd_memory = self._dvd_menu.memory or self._dvd_memory
            self._dvd_menu.stop()
            self._dvd_menu = None
            self._menu_was_last = True
        self.menu_surface.clear_menu()
        self.stack.setCurrentWidget(self.player_page)
        self.transport.set_mode(Mode.PLAYBACK)
        self.engine.set_video_window(self.video.native_handle())
        if resume and repairs.ON and self._film_over:
            # The film had ended. Its last moment is nowhere to go back to: it
            # would end again, and the menu would be back.
            self.stop()
        elif resume and self.profile is not None and self._chosen_title is not None:
            started = self.play_title(self._chosen_title)
            if repairs.ON:
                begins = self._dvd_title.start_ms if self._dvd_title is not None else 0
                if started and self._resume_ms > begins + RESUME_FROM_MS:
                    self._pending_seek_ms = self._resume_ms
            elif self._resume_ms:
                self._pending_seek_ms = self._resume_ms
        self.video.setFocus()

    def _redraw_menu(self) -> None:
        """The selection moved, so the lit button changed.

        ``set_selection`` rather than ``show_menu``: the picture and the
        palette have not changed, and re-sending them throws away the caches
        that make moving a highlight cost 0.009 ms instead of 98.
        """
        if self._dvd_menu is not None:
            self.menu_surface.set_selection()

    def _on_menu_pointer(self, x: int, y: int) -> None:
        if self._dvd_menu is not None and self._dvd_menu.point_at(x, y):
            self._redraw_menu()

    def _on_menu_click(self, x: int, y: int) -> None:
        if self._dvd_menu is not None:
            self._carry_out(self._dvd_menu.click_at(x, y))

    def _carry_out(self, action, *, pressed: bool = True) -> None:
        """Do what a menu button asked for, in the player's own terms.

        ``pressed`` is False when nobody did: the menu came at the end of the
        film and asked for it by itself.
        """
        if action.kind == UNSUPPORTED:
            self.report(strings.menu_command_unsupported(action.reason), tone="notice")
            return
        if action.kind in (PLAY_TITLE, PLAY_CHAPTER):
            # A DVD's titles are 1-based in its own tables, and that is the
            # numbering everything here speaks. Only libvlc counts from zero,
            # and a DVD never reaches it — so subtracting one sent "play
            # title 1", which is what nearly every disc's Play button says,
            # to a title that does not exist. An instruction that names no
            # title at all (LinkPTT, LinkPGN) means "this one".
            number = action.title or self._chosen_title or 1
            self.leave_dvd_menu(resume=False)
            if not self.play_title(number):
                return
            if action.kind == PLAY_CHAPTER and action.chapter > 1:
                self._seek_to_chapter(action.chapter)
            return
        if action.kind == FOLLOW:
            self._redraw_menu()
            self._follow_a_button(action.link)
            return
        if action.kind == SHOW_MENU:
            self.show_dvd_menu(kind=action.menu, title_set=action.title_set or None)
            return
        if action.kind == RESUME:
            if repairs.ON and pressed and self._film_over and self._chosen_title is not None:
                # There is nothing left to go on with, and somebody pressed
                # something to see the film. A menu that asks by itself at the
                # end of the film would start it again every time, for ever.
                self.leave_dvd_menu(resume=False)
                self.play_title(self._chosen_title)
                return
            self.leave_dvd_menu(resume=True)
            return
        if action.kind == STOP:
            self.leave_dvd_menu(resume=False)
            self.stop()
            return
        # "nothing" — a move, or a button the disc left empty.
        self._redraw_menu()

    def _seek_to_chapter(self, chapter: int) -> None:
        marks = self._chapter_marks()
        if 1 <= chapter <= len(marks):
            self._pending_seek_ms = marks[chapter - 1]

    def show_welcome(self, *, keep_message: bool = False) -> None:
        # A read still in flight will otherwise land after this and put the
        # disc somebody just walked away from straight back on the screen.
        self.reader.cancel()
        self.leave_dvd_menu(resume=False)
        # A copy's key leaves with its page (Eject comes through here too).
        self.game.forget()
        if self.preview_mode:
            self.set_preview_mode(False)
        if not keep_message:
            self.banner.hide()
        self.profile = None
        self._reading = None
        self._chosen_title = None
        self._playing_started = False
        self._menu_was_last = False
        self.stop()
        self._offer_the_play_menu()
        self.stack.setCurrentWidget(self.welcome)
        self.transport.hide()
        self.transport.set_mode(Mode.PLAYBACK)
        self.transport.set_chapters([])
        self.top_bar.set_where("")
        self.top_bar.set_home_visible(False)
        self.top_bar.set_panel_available(False)
        self.setWindowTitle(window_title())
        self.welcome.set_drives(self.watcher.drives)
        self.welcome.set_shelf(shelf.scan(self.prefs.shelf()))
        self.game_menu_action.setEnabled(False)
        if (images := opened.here()) is not None:
            images.shared().keep_only(None)
        if sys.platform == "darwin" and self._filled:
            self._dress_for_the_screen()
        # A disc that has left the drive should not keep its picture in memory.
        artwork.forget()

    # -- the shelf (W2) ----------------------------------------------------

    def choose_shelf_folder(self) -> None:
        """Add a local copy of a disc to the shelf, by its folder."""
        chosen = QFileDialog.getExistingDirectory(self, strings.ADD_TO_SHELF)
        if not chosen:
            return
        root = Path(chosen)
        if shelf.read_entry(root) is None:
            self.report(strings.NOT_A_COPY)
            return
        self.prefs.set_shelf(shelf.add_root(self.prefs.shelf(), root))
        self.prefs.sync()
        self.welcome.set_shelf(shelf.scan(self.prefs.shelf()))

    def open_shelf_entry(self, root: Path) -> None:
        """A film or an album plays from its copy; a game's copy opens its own menu."""
        entry = shelf.read_entry(root)
        if entry is None:
            self.prefs.set_shelf(shelf.remove_root(self.prefs.shelf(), root))
            self.prefs.sync()
            self.welcome.set_shelf(shelf.scan(self.prefs.shelf()))
            self.report(strings.NOT_A_COPY)
            return
        if entry.kind == "game" and sys.platform not in ("darwin", "linux"):
            self._open_game_menu(root)
            return
        self.open_path(root)

    def open_game_menu_now(self) -> None:
        """The Disc menu action: the current game disc's own menu."""
        if sys.platform == "darwin":
            self._open_mac_game()
            return
        if sys.platform == "linux":
            self._offer_linux_game()
            return
        if (
            self.profile is not None
            and self.profile.kind is DiscKind.GAME_DISC
            and self.profile.ours
        ):
            self._open_game_menu(self.profile.root)

    def _open_game_menu(self, root: Path) -> None:
        if win_images.inside_one(root):
            self.report(strings.IN_AN_IMAGE, tone="notice")
            return
        try:
            shelf.open_game_menu(root)
        except shelf.MenuMissing:
            self.report(strings.GAME_MENU_MISSING)
            return
        except OSError as error:
            self.report(f"{strings.GAME_MENU_MISSING} ({error})")
            return
        self.report(strings.GAME_MENU_OPENED, tone="notice")

    # -- the Mac version of a game (macOS only) ----------------------------

    def _open_mac_game(self) -> None:
        """The game page's button: the Mac version this disc carries."""
        if self.profile is None or self.profile.kind is not DiscKind.GAME_DISC:
            return
        found = mac_game.find(self.profile.root)
        if found is None:
            self.report(strings.MAC_MENU_NEEDS_WINDOWS, tone="notice")
        elif found.kind is mac_game.MacGameKind.ARCHIVE:
            self._copy_mac_game(found.path)
        else:
            self._open_on_this_mac(found.path, strings.MAC_GAME_OPENED)

    def _open_on_this_mac(self, path: Path, said: str) -> None:
        """Hand something to the Mac to open, the way a double-click in Finder does."""
        mac_images.shared().lend(path)
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.report(said, tone="notice")
        else:
            self.report(strings.MAC_GAME_WOULD_NOT_OPEN)

    def _copy_mac_game(self, archive: Path) -> None:
        """An archive has to come off the disc before it can be unpacked."""
        if not self._copying_mac_game:
            mac_images.shared().lend(archive)
        self._copy_a_game(
            archive, strings.MAC_GAME_COPYING, strings.MAC_GAME_COPIED, strings.MAC_GAME_NOT_COPIED
        )

    def _copy_a_game(self, archive: Path, copying: str, copied: str, not_copied: str) -> None:
        downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        folder = Path(downloads) if downloads else Path.home() / "Downloads"
        if self._copying_mac_game:
            # The menu item, while the button's copy is still going.
            self.report(copying, tone="notice")
            return
        self._copying_mac_game = True
        self.game.menu_button.setEnabled(False)
        self.report(copying, tone="notice")

        errands = self._errands

        def copy() -> Path:
            return mac_game.copy_off_the_disc(archive, folder, stop=lambda: errands.over)

        # Not one of the reader's jobs: walking away from the page forgets
        # those, and a copy somebody asked for is finished and spoken of
        # wherever they have gone.
        self._after_the_copy = copied, not_copied
        self._errands.run(copy, self._on_mac_game_copied, worth_a_wait=True)

    def _on_mac_game_copied(self, target: object) -> None:
        self._copying_mac_game = False
        if self._closing:
            return
        self.game.menu_button.setEnabled(True)
        copied, not_copied = self._after_the_copy
        if isinstance(target, Path):
            self.report(copied, tone="notice")
            self._show_in_finder(target)
        else:
            self.report(not_copied)

    def _show_in_finder(self, path: Path) -> None:
        if sys.platform == "linux":
            self._show_in_files(path)
            return
        subprocess.Popen(
            ["/usr/bin/open", "-R", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    # -- the Linux version of a game (Linux only) --------------------------

    def _offer_linux_game(self) -> None:
        """The game page's button: the Linux version this disc carries. Nothing is started."""
        if self.profile is None or self.profile.kind is not DiscKind.GAME_DISC:
            return
        found = linux_game.on(self.profile)
        if found is None:
            # The item in the Disc menu is there when a Linux version was found.
            offered = self.game_menu_action.isEnabled()
            self.report(strings.LINUX_GAME_GONE if offered else strings.LINUX_MENU_NEEDS_WINDOWS, tone="notice")
        elif found.kind is linux_game.LinuxGameKind.FOLDER:
            self._show_in_files(found.path)
        else:
            packed = found.kind is linux_game.LinuxGameKind.PACKED
            self._copy_a_game(
                found.path,
                strings.LINUX_GAME_COPYING,
                strings.LINUX_GAME_COPIED if packed else strings.LINUX_APPIMAGE_COPIED,
                strings.LINUX_GAME_NOT_COPIED,
            )

    def _open_on_linux(self, path: Path) -> None:
        """A file in the list. The desktop is never handed a program: Wine would start one for Windows."""
        named = linux_game.by_name(path)
        if named is not None:
            self._on_looked_at(path, named)
            return
        # Not on the window's thread: a disc can be a long time over its first bytes.
        self._errands.run(lambda: linux_game.what_it_is(path), lambda kind: self._on_looked_at(path, kind))

    def _on_looked_at(self, path: Path, kind: linux_game.FileKind | None) -> None:
        if kind is linux_game.FileKind.WINDOWS:
            self.report(strings.runs_only_on_windows(path.name), tone="notice")
        elif kind is linux_game.FileKind.PROGRAM:
            self.report(strings.left_to_you(path.name), tone="notice")
            self._show_in_files(path)
        elif kind is linux_game.FileKind.FILE:
            self._open_outside(
                QUrl(outside.address_of(path)),
                lambda: self.report(strings.cannot_open_file(path.name), tone="notice"),
            )
        else:
            self.report(strings.cannot_be_read(path.name), tone="notice")

    def _show_in_files(self, path: Path) -> None:
        from . import linux

        def plainly() -> None:
            # No file manager that can point at a file. Any can open a folder.
            self._open_outside(
                QUrl(outside.address_of(path if path.is_dir() else path.parent)),
                lambda: self.report(strings.LINUX_FILES_WOULD_NOT_OPEN, tone="notice"),
            )

        linux.show_in_files(path, self._linux.bus, plainly)

    # -- playback ----------------------------------------------------------

    def play_main_feature(self) -> None:
        if self.profile is None or (repairs.ON and not self._can_play):
            return
        number = self._engines_main_feature()
        if number is None:
            number = self.profile.main_feature
            if repairs.ON and self._is_blu_ray and number is not None:
                self._want_title(number)
                return
        if number is None:
            self.report(strings.NOTHING_TO_PLAY)
            return
        self.play_title(number)

    def play_title(self, number: int) -> bool:
        """Start one title. False when there was nothing to start.

        The answer matters: a caller that seeks afterwards must not arm a
        seek for a title that never opened, or the next thing somebody plays
        silently starts partway in.
        """
        if repairs.ON and self._is_dvd:
            # The Play menu can ask for a title over a menu, or while one is
            # still being read. Either would end up in front of the film.
            self.leave_dvd_menu(resume=False)
        if repairs.ON and self._is_blu_ray and not self._engines_list:
            self._want_title(number)
            return True
        before, self._chosen_title = self._chosen_title, number
        self.titles.set_playing(number)
        if self.profile is not None and self.profile.kind is DiscKind.DVD_VIDEO:
            started = self._play_dvd_title(number)
            if repairs.ON and not started:
                # Whatever was on would play on under this title's name, and
                # Play would start it again under that name.
                self.stop()
                self._chosen_title = before
                self.titles.set_playing(before)
            return started
        self._pending_title = None
        self._wanted_title = None
        self._watched_ms = 0
        running = self.engine.state in (PlaybackState.PLAYING, PlaybackState.PAUSED)
        if repairs.ON and self._is_blu_ray and not running:
            # A disc that is not playing starts from its own beginning, which
            # is its menu. It is sent on from there the moment it plays.
            self._pending_title = number
        self.engine.select_title(number)
        self.engine.play()
        # A title change does not raise PLAYING when something is already
        # playing, so the marks are asked for again here rather than waiting
        # for an event that is not coming.
        QTimer.singleShot(400, self._publish_chapters)
        return True

    def _stop_pressed(self) -> None:
        """The bar's Stop and the Play menu's, which mean what the S key means."""
        if repairs.ON:
            self.do(PlayerAction.STOP)
        else:
            self.stop()

    def _want_title(self, number: int) -> None:
        """Play the title of a Blu-ray that has this number in its files.

        The engine has numbers of its own, and says which only once the disc
        plays. Until then the wish is kept in the files' numbers.
        """
        self._pending_title = None
        self._wanted_title = number
        self.titles.set_playing(number)
        if self.engine.state is PlaybackState.PLAYING:
            self._find_the_wanted_title()
        else:
            self.engine.play()

    def _find_the_wanted_title(self) -> None:
        """The engine plays, so its titles have numbers now. The wish becomes one of them."""
        if self._wanted_title is None or self.profile is None or not self.engine.titles():
            return
        wanted, self._wanted_title = self._wanted_title, None
        number = self._as_the_engine_counts(wanted)
        if number is None and wanted == self.profile.main_feature:
            number = self._engines_main_feature()
        if number is not None:
            self._chosen_title = number
            self._watched_ms = 0
            self.engine.select_title(number)
            QTimer.singleShot(400, self._publish_chapters)

    def _as_the_engine_counts(self, wanted: int) -> int | None:
        """The engine's number for a title of the Blu-ray's files, once it has numbers.

        A disc with a menu is counted by the titles it declares, and what each
        of those plays is written on the disc. Where it is not, the two lists
        are taken to be in the same order if they are equally long.
        """
        titles = self.engine.titles()
        if self.profile is None or not titles:
            return None
        first_play = self._first_play(titles)
        theirs = [
            t.number for t in titles if not t.is_menu and not t.is_interactive and t.number != first_play
        ]
        plays = self.profile.plays if titles[0].is_menu else ()
        for number, played in enumerate(plays, start=1):
            if played == wanted and number in theirs:
                return number
        ours = [t.number for t in self.profile.titles if not t.is_menu]
        if wanted not in ours or len(ours) != len(theirs):
            return None
        number = theirs[ours.index(wanted)]
        known = 1 <= number <= len(plays) and plays[number - 1] is not None
        return None if known else number

    def _first_play(self, titles: list[EngineTitle]) -> int | None:
        """The engine's number for what the disc does on its own when it goes in.

        It is listed after the last title the disc declares, and some discs
        mark it as a film.
        """
        if self.profile is None or not self.profile.plays or not titles or not titles[0].is_menu:
            return None
        return len(self.profile.plays) + 1

    def _engines_main_feature(self) -> int | None:
        """The main film, by the engine's own number, or ``None`` before it has any.

        The files know which it is. The engine only looks for the longest
        title, and learns how long one is by playing it.
        """
        if repairs.ON and self._is_blu_ray and self.profile.main_feature is not None:
            number = self._as_the_engine_counts(self.profile.main_feature)
            if number is not None:
                return number
        feature = getattr(self.engine, "main_feature_title", None)
        number = feature() if callable(feature) else None
        titles = self.engine.titles() if repairs.ON and self._is_blu_ray else []
        if number is not None and number == self._first_play(titles):
            # Its length may be the only one the engine knows so far.
            own = [t for t in titles if not t.is_menu and not t.is_interactive and t.number != number]
            if own:
                return max(own, key=lambda title: title.duration_ms).number
            # The disc marks every title of its own as something to use, and
            # not to watch. It may still say which one plays the film.
            main, plays = self.profile.main_feature, self.profile.plays
            return plays.index(main) + 1 if main is not None and main in plays else number
        return number

    def _forget_what_was_coming(self) -> None:
        """What was to happen next to a film that has been stopped or left: a jump, a title, a menu."""
        self._pending_seek_ms = 0
        self._pending_title = None
        self._wanted_title = None
        self._menu_generation = getattr(self, "_menu_generation", 0) + 1

    def stop(self) -> None:
        if repairs.ON:
            self._forget_what_was_coming()
            if self.transport.mode is Mode.READING and self._reading is None:
                self.transport.set_mode(Mode.PLAYBACK)
        self.engine.stop()
        self.transport.set_state(PlaybackState.STOPPED)

    def _default_size(self) -> tuple[int, int]:
        """The design size, or the screen's free area when that is smaller."""
        screen = self.screen()
        if screen is None:
            return fit.DEFAULT_WIDTH, fit.DEFAULT_HEIGHT
        free = screen.availableGeometry()
        return fit.fit_size(free.width(), free.height())

    def eject(self) -> None:
        """Stop, let go of the disc, and open the drive it came from.

        A folder or an image has no tray, so only a disc from a drive the
        watcher knows is ejected. When the drive will not open (it is busy,
        or it has no motor), say so and name the button on the drive.
        """
        drive = self._drive_of_this_disc()
        self.stop()
        self.show_welcome()
        self._open_the_drive(drive)

    def _drive_of_this_disc(self) -> OpticalDrive | None:
        return self.watcher.find(str(self.profile.root)) if self.profile is not None else None

    def _open_the_drive(self, drive: OpticalDrive | None) -> None:
        if drive is None:
            return
        if sys.platform in ("darwin", "linux") and self.watcher.slow:
            # Unmounting and opening takes several seconds.
            watcher = self.watcher
            self._errands.run(
                lambda: watcher.eject(drive.mount), self._say_ejected, worth_a_wait=True
            )
            return
        self._say_ejected(self.watcher.eject(drive.mount))

    def _say_ejected(self, came_out: bool) -> None:
        if not self._closing:
            self.report(strings.EJECTED if came_out else strings.EJECT_BY_HAND, tone="notice")

    def toggle_fullscreen(self) -> None:
        if not self.isFullScreen() and not self._has_picture():
            # A file listing full screen has no menu bar, no top bar and no
            # transport: nothing on the screen a pointer can press, and
            # nothing saying that Esc gets the window back.
            self.report(strings.NOTHING_TO_FILL_THE_SCREEN, tone="notice")
            return
        if sys.platform == "darwin":
            # The green button on the window does this without asking here, so
            # everything that goes with it follows the window: changeEvent.
            if self.isFullScreen():
                self.showNormal()
            else:
                self.showFullScreen()
            return
        if self.isFullScreen():
            self._chrome_timer.stop()
            self._show_chrome()
            if sys.platform == "linux" and self._was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
            self.menuBar().show()
            self.top_bar.show()
            self.panel.setVisible(self._panel_wanted)
        else:
            self._panel_wanted = self.panel.isVisible()
            self._was_maximized = self.isMaximized()
            self.menuBar().hide()
            self.top_bar.hide()
            self.panel.hide()
            self.showFullScreen()
            self._chrome_timer.start(CHROME_IDLE_MS)
        self.transport.set_fullscreen(self.isFullScreen())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if (
            sys.platform == "darwin"
            and event.type() == QEvent.Type.WindowStateChange
            and self._filled != self.isFullScreen()
        ):
            self._filled = self.isFullScreen()
            if self._filled:
                self._panel_wanted = not self.panel.isHidden()
            self._dress_for_the_screen()

    def _dress_for_the_screen(self) -> None:
        """macOS: a film that fills the screen has it to itself; anything else keeps its bars.

        The menu bar is the Mac's own and is never hidden: in full screen it
        waits above the top edge, and its shortcuts go on working.
        """
        alone = self._filled and self._has_picture()
        self.top_bar.setVisible(not alone)
        self.panel.setVisible(self._panel_wanted and not alone)
        self.transport.set_fullscreen(self._filled)
        self._chrome_timer.stop()
        self._show_chrome()
        if alone:
            self._chrome_timer.start(CHROME_IDLE_MS)

    def _rest_the_bar(self) -> None:
        """A film in full screen is running again: it has the screen to itself.

        The timer that puts the bar away does nothing while a film is paused,
        still opening or over, and it goes off only once.
        """
        if not repairs.ON or not self.isFullScreen() or not self._has_picture():
            return
        if self._panel_for_the_end:
            self._panel_for_the_end = False
            self.panel.hide()
        if self._dvd_menu is None and not self.transport.isHidden():
            self._chrome_timer.start(CHROME_IDLE_MS)

    def pointer_moved(self) -> None:
        """macOS and Linux: the pointer moved, over the film or anywhere else."""
        self._show_chrome()
        self._chrome_timer.start(CHROME_IDLE_MS)

    def _zoom(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def now_playing(self) -> tuple[str, str]:
        """What is on, in the words the disc uses, and whose it is."""
        if self.profile is None:
            return "", ""
        meta = self.profile.meta
        by = (meta.author if meta is not None else "") or self.profile.artist
        name = self.profile.display_name
        if self.profile.kind is DiscKind.AUDIO_CD and self._track < len(self.profile.titles):
            return self.profile.titles[self._track].name, by or name
        return name, by

    def toggle_panel(self) -> None:
        """Let the film have the whole window without going full screen."""
        showing = not self.panel.isVisible()
        self.panel.setVisible(showing)
        self._panel_wanted = showing
        self._panel_for_the_end = False
        self.top_bar.panel_button.setToolTip(
            strings.HIDE_PANEL if showing else strings.SHOW_PANEL
        )

    def toggle_mute(self) -> None:
        if self._volume:
            self._volume_before_mute = self._volume
            self._set_volume(0)
        else:
            self._set_volume(self._volume_before_mute or 100)

    def _set_volume(self, percent: int) -> None:
        self._volume = max(0, min(100, percent))
        self.engine.set_volume(self._volume)
        self.transport.set_volume(self._volume)

    def _has_picture(self) -> bool:
        """Is there video on the screen right now?"""
        if self._dvd_menu is not None:
            return True
        return self.profile is not None and self.profile.kind.is_video

    # -- chrome in full screen ---------------------------------------------

    def _hide_chrome(self) -> None:
        if sys.platform == "darwin" and not self._has_picture():
            # An album can fill a Mac's screen, by the green button. Its page
            # is worked with the pointer, so the pointer and the bar both stay.
            return
        if self.isFullScreen() and self.engine.state is PlaybackState.PLAYING:
            self.transport.hide()
            self.setCursor(Qt.CursorShape.BlankCursor)
            if self._mac is not None:
                self._mac.hide_pointer()

    def _show_chrome(self) -> None:
        self.unsetCursor()
        if self.profile is not None and self.profile.playable:
            self.transport.show()

    def mouseMoveEvent(self, event) -> None:
        if self.isFullScreen():
            self._show_chrome()
            self._chrome_timer.start(CHROME_IDLE_MS)
        super().mouseMoveEvent(event)

    def set_preview_mode(self, on: bool) -> None:
        """Menu preview mode: open a BDMV folder and walk its menus.

        The menu plays as it would on a disc, and beside it the panel says
        what the disc's own files claim — which is where the answer is when a
        menu that should come up does not.
        """
        self.preview_mode = on
        self.preview_action.setChecked(on)
        self.preview.setVisible(on)
        self.titles.setVisible(not on)
        if not on:
            self.banner.hide()
            return

        folder = QFileDialog.getExistingDirectory(self, "Open a BDMV folder to preview")
        if not folder:
            self.set_preview_mode(False)
            return
        report = self.preview.show_folder(Path(folder))
        self.open_path(Path(folder), preview=True)
        if not report.healthy:
            self.report(report.problems[0])
        elif self.profile is not None and not self.profile.has_menu:
            self.report(strings.PREVIEW_NO_MENU, tone="notice")
        else:
            self.banner.show_message(
                f"{strings.PREVIEW_TITLE}. {strings.PREVIEW_BODY}", tone="notice"
            )

    # -- actions -----------------------------------------------------------

    @property
    def _can_play(self) -> bool:
        """Is there a film or an album here, and not a page of files or the Home page?"""
        return self.profile is not None and self.profile.playable

    @property
    def _is_blu_ray(self) -> bool:
        return self.profile is not None and self.profile.kind is DiscKind.BLU_RAY

    @property
    def _is_dvd(self) -> bool:
        return self.profile is not None and self.profile.kind is DiscKind.DVD_VIDEO

    @property
    def in_menu(self) -> bool:
        """True when the arrow keys should move a highlight, not seek."""
        if self._dvd_menu is not None:
            return True
        if self.profile is not None and not self.profile.kind.is_video:
            # An audio CD has no menu to be in, and neither has a folder of
            # files. Asking the engine would get an answer about the wrong
            # kind of thing.
            return False
        titles = self.engine.titles()
        current = self.engine.current_title
        for title in titles:
            if title.number == current:
                return title.is_menu
        return False

    def do(self, action: PlayerAction) -> None:
        """Run one action, whatever asked for it.

        The menu keys are tested BEFORE the navigation branch, not after.
        ``TOP_MENU`` and ``POPUP_MENU`` are both members of the navigation
        set, so a check for them below ``is_navigation`` is a check that
        never runs. That is how the DVD menu shipped unreachable: the code
        was all there and nothing could call it.
        """
        if repairs.ON and not self._can_play and (action.is_navigation or action in FOR_WHAT_IS_ON):
            # The engine keeps what it played last, and would start it again
            # behind a page with no controls on it.
            return

        if action in (PlayerAction.TOP_MENU, PlayerAction.POPUP_MENU) and self._is_dvd:
            if self._dvd_menu is not None:
                self.leave_dvd_menu()
            elif self.profile is not None and not self.profile.has_menu:
                # The button for this is already disabled; the key was not,
                # and it answered with the message for a disc whose menu is
                # damaged. Most discs with no menu are simply discs with no
                # menu.
                self.report(strings.DVD_HAS_NO_MENU, tone="notice")
            else:
                self.show_dvd_menu()
            return

        if action.is_navigation:
            nav = action.to_nav()
            if nav is None:
                return
            # A DVD menu is navigated by us; a Blu-ray menu by libbluray.
            if self._dvd_menu is not None:
                self._carry_out(self._dvd_menu.press(nav))
            else:
                self.engine.navigate(nav)
            return

        # Leaving a menu must not leave somebody in a chrome-less full screen
        # needing a second press to get the window back.
        if action is PlayerAction.LEAVE_FULLSCREEN and self._dvd_menu is not None:
            self.leave_dvd_menu()
            if self.isFullScreen():
                self.toggle_fullscreen()
            return

        if action is PlayerAction.PLAY_PAUSE:
            if repairs.ON and not self.engine.state.is_active:
                self._start_again()
            else:
                self.engine.toggle_pause()
        elif action is PlayerAction.STOP:
            # Stopping the menu's own video leaves the menu drawn over a dead
            # picture with the keycaps still offering to move a highlight.
            if self._dvd_menu is not None:
                self.leave_dvd_menu(resume=False)
            self.stop()
        elif action is PlayerAction.SKIP_BACK:
            self.engine.seek(max(0, self.engine.position_ms - SKIP_MS))
        elif action is PlayerAction.SKIP_FORWARD:
            self.engine.seek(self.engine.position_ms + SKIP_MS)
        elif action in (PlayerAction.NEXT_CHAPTER, PlayerAction.PREVIOUS_CHAPTER):
            step = 1 if action is PlayerAction.NEXT_CHAPTER else -1
            # On a CD the same button means the next track. It is the same
            # gesture and the same expectation; only the unit differs.
            if self.profile is not None and self.profile.kind is DiscKind.AUDIO_CD:
                self._step_track(step)
            else:
                self._step_chapter(step)
        elif action in (PlayerAction.VOLUME_UP, PlayerAction.VOLUME_DOWN):
            step = VOLUME_STEP if action is PlayerAction.VOLUME_UP else -VOLUME_STEP
            self._set_volume(self._volume + step)
        elif action is PlayerAction.TOGGLE_PANEL:
            self.toggle_panel()
        elif action is PlayerAction.FULLSCREEN:
            self.toggle_fullscreen()
        elif action is PlayerAction.LEAVE_FULLSCREEN and self.isFullScreen():
            self.toggle_fullscreen()
        elif action is PlayerAction.EJECT:
            self.eject()

    def _start_again(self) -> None:
        """Play, when nothing is playing: from the beginning of what was on.

        The engine only knows the last file it was given, and that is not
        always the thing a person was watching or hearing.
        """
        if self._album_over:
            self.play_track(0)
        elif self._dvd_menu is not None and self._dvd_menu.page is not None:
            self._dvd_menu.go_round()
        elif self._is_dvd and (self._menu_was_last or self._dvd_menu is not None):
            # Its buttons are drawn by us. Without the menu there is only its
            # background, going round.
            self.show_dvd_menu()
        elif self._is_blu_ray and self._chosen_title is not None:
            # The disc itself would start from its menu, with the list still
            # saying that this title is on.
            self.play_title(self._chosen_title)
        elif repairs.ON and self._is_dvd and self._dvd_title is None:
            # Nothing of this disc has played, and the engine would start the
            # last one.
            self.play_main_feature()
        else:
            if self._is_dvd and self._dvd_title is not None:
                # The film, and not the menu that may be on its way since the
                # film ended. A title can begin part way into its files.
                self._forget_what_was_coming()
                self._pending_seek_ms = self._dvd_title.start_ms
                self._choices_due = THE_DVDS_CHOICES
                self._watched_ms = 0
                self._film_over = False
            self.engine.toggle_pause()

    def _chapter_marks(self) -> list[int]:
        if (
            self.profile is not None
            and self.profile.kind is DiscKind.DVD_VIDEO
            and self._dvd_title is not None
        ):
            return [self._dvd_title.start_ms + mark for mark in self._dvd_title.chapters_ms]
        return self.engine.chapters()

    def _step_chapter(self, direction: int) -> None:
        marks = self._chapter_marks()
        if not marks:
            return
        position = self.engine.position_ms
        if direction > 0:
            following = [mark for mark in marks if mark > position + 1000]
            if following:
                self.engine.seek(following[0])
        else:
            # Like every disc player: back once returns to the start of this
            # chapter, back again goes to the one before.
            earlier = [mark for mark in marks if mark < position - 3000]
            self.engine.seek(earlier[-1] if earlier else 0)

    # -- input -------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        held = Qt.KeyboardModifier
        if sys.platform == "darwin" and event.modifiers() & (
            held.ControlModifier | held.MetaModifier | held.AltModifier
        ):
            # Command-S is somebody reaching for a menu that is not there, and
            # it must not stop the film the way S does.
            super().keyPressEvent(event)
            return
        action = action_for(int(event.key()), in_menu=self.in_menu)
        if action is None:
            super().keyPressEvent(event)
            return
        self.do(action)
        event.accept()

    def _poll_gamepad(self) -> None:
        state = self._gamepad.read()
        if state is None:
            self._pad_reader.release_all()
            return
        for action in self._pad_reader.poll(state, self._elapsed_ms):
            resolved = action
            if not self.in_menu and action in (PlayerAction.LEFT, PlayerAction.RIGHT):
                resolved = (
                    PlayerAction.SKIP_BACK
                    if action is PlayerAction.LEFT
                    else PlayerAction.SKIP_FORWARD
                )
            self.do(resolved)

    # -- the engine talking back -------------------------------------------

    def _on_engine_event(self, event: EngineEvent) -> None:
        if repairs.ON and self._closing:
            # Letting the engine go turns the Mac's event loop, so an event
            # that was queued arrives here in the middle of it.
            return
        if (
            repairs.ON
            and event.state is PlaybackState.ENDED
            and self.engine.state.is_active
        ):
            # Its end was on the way here while something else was opened.
            # Taken for the end of that, a DVD would go to its menu before it began.
            return
        self.transport.set_state(event.state)
        if repairs.ON and not self._can_play and event.state is not PlaybackState.ERROR:
            # The last word about something that has been left.
            return
        if event.state is PlaybackState.ERROR:
            # A DVD that will not open is usually CSS, but not always: the
            # disc can have been taken out, or have a bad sector. Claiming
            # copy protection for those tells somebody their own disc is
            # something it is not, and throws them out of playback for it.
            # Where Goldwing itself refused to play, the disc was never asked.
            if not event.refused and self._looks_like_css():
                self._say_locked(strings.PROTECTED_DVD_TITLE, strings.PROTECTED_DVD)
                return
            self.report(event.message or strings.CANNOT_READ_DISC)
        elif event.state is PlaybackState.ENDED:
            self._on_title_ended()
        elif event.state is PlaybackState.PLAYING:
            self._playing_started = True
            if self._pending_seek_ms:
                self.engine.seek(self._pending_seek_ms)
                self._pending_seek_ms = 0
            if self._pending_title is not None and self.engine.state is PlaybackState.PLAYING:
                self.engine.select_title(self._pending_title)
                self._pending_title = None
                QTimer.singleShot(400, self._publish_chapters)
            self._find_the_wanted_title()
            self.banner.hide()
            if not repairs.ON:
                self.transport.set_tracks(
                    self.engine.audio_tracks(), self.engine.subtitle_tracks()
                )
            self._refresh_titles()
            self._publish_chapters()
            self.transport.set_mode(Mode.MENU if self.in_menu else Mode.PLAYBACK)
            if repairs.ON:
                # After the mode, which puts the boxes away for anything the
                # engine calls a menu, and it goes on calling a film that.
                self._shown_tracks = None
                self._show_tracks()
            self.titles.set_playing(
                self.engine.current_title if self._chosen_title is None else self._chosen_title
            )
            self._rest_the_bar()

    def _show_tracks(self) -> None:
        """The sound and subtitle boxes, whenever what belongs in them changes.

        The engine says it is playing before it knows what is on the disc, so
        asking once finds an empty list and a film in two languages offers one.
        """
        in_use = getattr(self.engine, "tracks_in_use", None)
        sounds, lines = self.engine.audio_tracks(), self.engine.subtitle_tracks()
        title = self._dvd_title if repairs.ON and self._dvd_menu is None else None
        if title is not None:
            self._put_on_what_was_chosen(title, sounds, lines)
            sounds, lines = named(sounds, title.audio), named(lines, title.subtitles)
        found = (sounds, lines, in_use() if callable(in_use) else None)
        # A DVD's menu is ours, so it is known to be up. A Blu-ray's is the
        # disc's own, and the engine goes on calling the film it started a
        # menu: the boxes stay, or that film has no way to change its sound.
        menu_up = self._dvd_menu is not None
        if (found, menu_up) != self._shown_tracks:
            self._shown_tracks = (found, menu_up)
            self.transport.set_tracks(*found)
            if menu_up and self.transport.mode is Mode.MENU:
                self.transport.set_mode(Mode.MENU)

    # What was chosen on a DVD's own page of languages holds for the film, and
    # what is chosen in the two boxes is what that page then shows.

    def _put_on_what_was_chosen(
        self, title: ifo.Title, sounds: list[Track], lines: list[Track]
    ) -> None:
        if self._dvd_memory is not None:
            remembered = self._dvd_memory.system
        else:
            remembered = vm.Registers.of_a_player().system
            vm.choose(remembered, self._chosen_by_hand)
        for register, streams, chosen, tracks, put_on in (
            (vm.SPRM_AUDIO_STREAM, title.audio, vm.chosen_sound,
             sounds, self.engine.select_audio_track),
            (vm.SPRM_SUBTITLE_STREAM, title.subtitles, vm.chosen_subtitles,
             lines, self.engine.select_subtitle_track),
        ):
            # The engine lists a film's sounds a moment before its subtitles.
            if register not in self._choices_due or all(track.stream is None for track in tracks):
                continue
            self._choices_due -= {register}
            number = chosen(remembered)
            wanted = next((s.stream for s in streams if s.number == number), None)
            for track in tracks:
                if wanted is not None and track.stream == wanted:
                    put_on(track.identifier)

    def _sound_was_chosen(self, identifier: int) -> None:
        self._remember_the_choice(identifier, self.engine.audio_tracks(), sound=True)

    def _subtitles_were_chosen(self, identifier: int) -> None:
        self._remember_the_choice(identifier, self.engine.subtitle_tracks(), sound=False)

    def _remember_the_choice(self, identifier: int, tracks: list[Track], *, sound: bool) -> None:
        register = vm.SPRM_AUDIO_STREAM if sound else vm.SPRM_SUBTITLE_STREAM
        self._choices_due -= {register}
        if self._dvd_title is None:
            return
        chosen = next((track.stream for track in tracks if track.identifier == identifier), None)
        streams = self._dvd_title.audio if sound else self._dvd_title.subtitles
        number = next((s.number for s in streams if chosen is not None and s.stream == chosen), None)
        self._chosen_by_hand[register] = number
        if self._dvd_memory is not None:
            vm.choose(self._dvd_memory.system, {register: number})

    def _looks_like_css(self) -> bool:
        """Is this DVD failing because it is scrambled, or for a duller reason?

        Encryption is the answer when the disc is still in the drive, is
        still a DVD, and nothing has ever played from it. A disc that was
        playing a moment ago is not one, and telling somebody their own
        disc is copy-protected is both wrong and rude.

        Asked as "has anything played", not "where is the film now":
        pressing Stop sets the position back to zero, so the second
        question calls an hour of successful playback a scrambled disc.
        """
        if self.profile is None or self.profile.kind is not DiscKind.DVD_VIDEO:
            return False
        # A disc that carries our own document was made by Rialto, and Rialto
        # never scrambles one. Whatever stopped it, it is not copy protection
        # (audit of 8 Sep 2026, PLAYERUX-3: a scratched disc of ours was
        # called a locked commercial DVD).
        if self.profile.meta is not None:
            return False
        try:
            if not self.profile.root.exists():
                return False
        except OSError:
            return False
        return not self._playing_started

    def _on_title_ended(self) -> None:
        """Something ran out. Say so, and leave somewhere to go next.

        A blank picture and a dead Play button is what this looked like
        before: no message, nothing on screen changed, and the only way on
        was to pick another title or take the disc out and put it back.

        On an audio CD it goes on to the next track, because that is what a
        CD player does and there is no reason for this one to be the
        exception.
        """
        if self.profile is None:
            return
        if self.profile.kind is DiscKind.AUDIO_CD and self._play_next_track():
            return
        if repairs.ON and self._dvd_menu is not None:
            self._menu_ran_out()
            return
        self.transport.set_state(PlaybackState.STOPPED)
        if repairs.ON and self._reading is not None:
            return  # The next disc is being read, and has the window.
        if repairs.ON and self.profile.kind is DiscKind.AUDIO_CD:
            # Its page has the tracks on it, and no panel beside it.
            self._album_over = True
            self.report(strings.ALBUM_ENDED, tone="notice")
            return
        broke_off = repairs.ON and self._broke_off()
        if repairs.ON and self._is_dvd and self._dvd_title is not None and not broke_off:
            self._ask_what_comes_next(self._dvd_title)
            return
        self._leave_somewhere_to_go(broke_off=broke_off)

    def _ask_what_comes_next(self, title: ifo.Title) -> None:
        """A DVD's title ends with a word from the disc: the next one, or a page of its menu.

        That is how "Play all" plays all, and how the menu after a film lights
        "Play" and not the button it was left on.
        """
        if self.profile.has_menu:
            self._film_over = True
        root, memory = self.profile.root, self._disc_memory()
        chosen = dict(self._chosen_by_hand)

        def answered(found) -> None:
            if isinstance(found, menu_reader.DiscMenu):
                self._menu_read(found, self._menu_generation, asked=False)
                return
            if found is not None and found.action.kind in (PLAY_TITLE, PLAY_CHAPTER):
                if found.action.title != title.number:
                    self._take_detour(found, asked=False)
                    return
            self._leave_somewhere_to_go(broke_off=False)

        self._turn_the_page(
            lambda: menu_reader.after_title(
                root,
                title_set=title.title_set,
                title=title.title_set_title,
                registers=memory,
                chosen=chosen,
            ),
            answered,
        )

    def _leave_somewhere_to_go(self, *, broke_off: bool) -> None:
        """The disc has nothing more to say. Its menu then, or the list of titles."""
        if self.transport.mode is Mode.READING and self._reading is None:
            self.transport.set_mode(Mode.PLAYBACK)
        if self.profile.has_menu and self._is_dvd and not broke_off:
            self.report(strings.TITLE_ENDED_MENU, tone="notice")
            if self._dvd_menu is None:
                # And not the menu's own video, which goes round and round.
                self._film_over = True
                self._ended_alone = self._dvd_title.number if self._dvd_title else 0
            self.show_dvd_menu(asked=False)
            return
        self._say_it_is_over(broke_off=broke_off)

    def _say_it_is_over(self, *, broke_off: bool = False) -> None:
        if broke_off:
            self.report(strings.CANNOT_READ_DISC)
        else:
            self.report(strings.TITLE_ENDED, tone="notice")
        if self.profile.titles:
            self.top_bar.set_panel_available(True)
            self._panel_for_the_end = self.isFullScreen() and self.panel.isHidden()
            self.panel.setVisible(True)
            self._panel_wanted = True

    def _broke_off(self) -> bool:
        """Did a title stop long before its end? Then the disc could not be read further.

        The engine calls both of them the end. A DVD's own tables know how long
        the title is. How much of it was played is the larger of where the film
        had got to and how long it had been running, because a disc may start
        its clock again half way through a film.

        A Blu-ray's clock does not do that. It can stand a little short at the
        end of a healthy film, or not have moved at all.
        """
        if self._is_blu_ray:
            played = self.engine.position_ms or self._watched_ms
            return self._known_duration_ms - played > WHOLE_TITLE_MS
        title = self._dvd_title
        if title is None or not self._is_dvd or self._dvd_menu is not None:
            return False
        played = max(self.engine.position_ms - title.start_ms, self._watched_ms)
        return title.duration_ms > WHOLE_TITLE_MS and played < title.duration_ms // 2

    def _refresh_titles(self) -> None:
        """Swap the file-read title list for the engine's, once it has one.

        The two number their titles differently — a disc's playlists are not a
        player's titles — and ``select_title`` speaks the engine's. Showing
        one list and acting on the other plays the wrong thing.
        """
        titles = self.engine.titles()
        if not titles or self.profile is None:
            return
        if self.profile.kind is DiscKind.DVD_VIDEO:
            # A DVD's titles come from its IFOs, not from the engine, which
            # sees one concatenated stream and would report a single title.
            return
        if repairs.ON and self.profile.kind is DiscKind.AUDIO_CD:
            return  # Its tracks are on its own page, and it has no menu.
        self._engines_list = True
        self.titles.show_engine_titles(
            self._with_their_lengths(titles), self._engines_main_feature()
        )
        self.transport.set_menu_available(any(title.is_menu for title in titles))

    def _with_their_lengths(self, titles: list[EngineTitle]) -> list[EngineTitle]:
        """A Blu-ray's titles, with the length and the chapters its files give them.

        The engine learns both by playing a title. The list had them from the
        files, and would lose them the moment the disc starts. A title that
        does not say what it plays has no length: a guess would look like a fact.
        """
        if not repairs.ON or not self._is_blu_ray or not titles:
            return titles
        if titles[0].is_menu:
            files = {title.number: title for title in self.profile.titles}
            ours = {
                number: files[played]
                for number, played in enumerate(self.profile.plays, start=1)
                if played in files
            }
        else:
            ours = {
                self._as_the_engine_counts(title.number): title
                for title in self.profile.titles
                if not title.is_menu
            }
        return [
            replace(
                title,
                duration_ms=title.duration_ms or ours[title.number].duration_ms,
                chapters=title.chapters or ours[title.number].chapters,
            )
            if title.number in ours and not title.is_menu
            else title
            for title in titles
        ]

    def _follow_the_disc(self) -> None:
        """A Blu-ray goes from its menu to its film by itself, and no event says so.

        Only that way round. The engine may go on naming the menu for the whole
        of a film that was started from it, and a film without its timeline is
        worse than a menu with one.
        """
        if (
            self._is_blu_ray
            and self._reading is None
            and self.engine.state is PlaybackState.PLAYING
            and self.transport.mode is Mode.MENU
            and not self.in_menu
        ):
            self.transport.set_mode(Mode.PLAYBACK)
            self._shown_tracks = None

    def _on_tick(self) -> None:
        self._elapsed_ms += TICK_MS
        if self._mac is not None:
            self._mac.tick(self._elapsed_ms)
        if self._linux is not None:
            self._linux.tick()
        if self._awake is not None:
            self._awake.hold(awake.what_to_hold(self, self.engine.state))
        if not self.engine.state.is_active:
            return
        if self.engine.state is PlaybackState.PLAYING and self._dvd_menu is None:
            self._watched_ms += TICK_MS
        if repairs.ON and not self._elapsed_ms % 1000:
            self._follow_the_disc()
        if repairs.ON and not self._elapsed_ms % 1000:
            self._show_tracks()
        duration = self.engine.duration_ms
        self.transport.set_position(self.engine.position_ms, duration)
        # A disc does not always know its own length or its own chapters the
        # instant it starts. When either answer changes, the marks are redrawn.
        if duration != self._known_duration_ms:
            self._known_duration_ms = duration
            self._publish_chapters()

    # -- talking to a person -----------------------------------------------

    def _say_locked(self, headline: str, body: str) -> None:
        """A disc with a lock on it: the whole reason, and back to the Home page."""
        if not repairs.ON:
            self.explain(headline, body, offer_eject=True)
            self.show_welcome()
            return
        # Home first. The message waits for an answer, and another disc can be
        # opened behind it in the meantime.
        drive = self._drive_of_this_disc()
        self.show_welcome(keep_message=True)

        def let_out() -> None:
            if self._closing or drive not in self.watcher.drives:
                return  # the drive is empty by now, or has another disc in it
            self._open_the_drive(drive)

        self.explain(headline, body, offer_eject=True, let_out=let_out)
        if self.banner.message() == headline + ".":
            self.banner.hide()

    def explain(
        self,
        headline: str,
        body: str,
        *,
        offer_eject: bool = False,
        let_out: Callable[[], None] | None = None,
    ) -> None:
        """Say the whole reason, in a window someone can read and close.

        The banner is one line and this is not a one-line thing. Anything that
        amounts to "we would play this for you if we were allowed to" gets the
        paragraphs it needs. ``offer_eject`` adds the one thing a person can
        do about a disc that will not play: take it out. ``let_out`` does that
        when the disc is no longer the one on screen.
        """
        box = QMessageBox(self)
        box.setWindowTitle(headline)
        box.setIcon(QMessageBox.Icon.NoIcon)
        box.setText(f"<b>{headline}</b>")
        box.setInformativeText(body)
        ok = box.addButton(QMessageBox.StandardButton.Ok)
        eject = box.addButton(strings.EJECT, QMessageBox.ButtonRole.ActionRole) if offer_eject else None
        box.setDefaultButton(ok)
        if repairs.ON:
            box.setEscapeButton(ok)  # With two buttons, Qt lets neither Esc nor Quit close the box.
        self.report(headline + ".", tone="notice")
        self._last_explain = box
        box.exec()
        if eject is not None and box.clickedButton() is eject:
            (let_out or self.eject)()

    def report(self, message: str, *, tone: str = "problem") -> None:
        """The one way anything in the Player tells someone what happened."""
        self.banner.show_message(message, tone=tone)

    def set_logging(self, on: bool) -> None:
        """Start the diagnostics log from the Help menu. Once on, it stays on until Goldwing closes."""
        from .. import app

        if not on or app.start_logging(app.log_path()):
            # Standard error now points at the file, and cannot be pointed back: the item stays ticked.
            self.log_action.setChecked(True)
            self.log_action.setEnabled(False)
            self.report(strings.LOG_ON, tone="notice")
        else:
            self.log_action.setChecked(False)
            self.report(strings.LOG_FAILED)

    def open_diagnostics_folder(self) -> None:
        """Open the folder the log is written to, made first so there is something to open."""
        from .. import app

        folder = app.log_path().parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.report(strings.LOG_FAILED)
            return
        self._open_outside(QUrl.fromLocalFile(str(folder)))

    def open_licences(self) -> None:
        """macOS and Linux: Help > Open the licences. They are inside the program, where nobody would look."""
        folder = licences_folder()

        def missing() -> None:
            self.report(strings.LICENCES_MISSING, tone="notice")

        if folder is None:
            missing()
        else:
            self._open_outside(QUrl.fromLocalFile(str(folder)), missing)

    def set_software_decoding(self, on: bool) -> None:
        """View > Software decoding: remembered, and used from the next disc opened."""
        self.engine.set_software_decoding(bool(on))
        self.prefs.set_software_decoding(bool(on))
        self.software_action.setChecked(bool(on))
        self.report(strings.SOFTWARE_DECODING_ON if on else strings.SOFTWARE_DECODING_OFF, tone="notice")

    def write_to_us(self) -> None:
        """Help > Write to us: the mail program, or the address in words when there is none."""
        self._open_outside(
            QUrl(f"mailto:{strings.SUPPORT_EMAIL}"),
            lambda: self.report(strings.SUPPORT_NO_MAIL, tone="notice"),
        )

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(strings.ABOUT_TITLE)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(strings.about_text())
        box.exec()

    # -- a new Player, only when asked --------------------------------------

    def check_for_updates(self, checked: bool = False, *, check=None) -> None:
        """Help > Check for a new Player. Off-thread; one sentence back.

        ``check`` is a seam for tests: a callable returning an ``Outcome``
        in place of the real request.
        """
        from ..update.ui import UpdateCheck

        if self._update_check is None:
            self._update_check = UpdateCheck(self)
        if self._update_check.busy:
            return
        self.report(strings.UPDATE_CHECKING, tone="notice")
        self._update_check.start(self._on_update_checked, check=check)

    def _on_update_checked(self, outcome) -> None:
        if self._closing:
            return
        if outcome.release is None:
            self.report(outcome.sentence, tone="notice")
            return
        self.report(outcome.sentence, tone="notice")
        self._offer_update(outcome.release)

    def _offer_update(self, release) -> None:
        from ..update.keys import RELEASE_PAGE
        from ..version import VERSION

        box = QMessageBox(self)
        box.setWindowTitle(strings.UPDATE_MENU.rstrip("…"))
        box.setText(strings.update_offer(release.version, VERSION))
        get = page = None
        if sys.platform in ("darwin", "linux"):
            # The feed names a Windows installer. The copy for a Mac and the
            # one for Linux are on the release's own page.
            page = box.addButton(strings.UPDATE_PAGE, QMessageBox.ButtonRole.AcceptRole)
        else:
            get = box.addButton(strings.UPDATE_GET, QMessageBox.ButtonRole.AcceptRole)
        notes = None
        if release.notes_url and page is None:
            notes = box.addButton(strings.UPDATE_NOTES, QMessageBox.ButtonRole.HelpRole)
        later = box.addButton(strings.UPDATE_NOT_NOW, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(page or get or later)

        def clicked(button) -> None:
            if page is not None and button is page:
                self._open_outside(QUrl(release.notes_url or RELEASE_PAGE))
                return
            if button is notes and release.notes_url:
                self._open_outside(QUrl(release.notes_url))
                return
            if get is not None and button is get:
                self._install_update(release)

        box.buttonClicked.connect(clicked)
        self._update_box = box
        box.open()

    def _install_update(self, release) -> None:
        if self._update_check is None:
            return
        stop = (strings.UPDATE_CANCEL, self._cancel_update)
        self.banner.show_message(strings.UPDATE_DOWNLOADING, tone="notice", action=stop)

        def installed(sentence: str) -> None:
            if self._closing:
                return
            self.report(sentence, tone="notice")
            if sentence == strings.UPDATE_INSTALLING:
                self.close()

        def progress(done: int, total: int) -> None:
            if not self._closing:
                self.banner.show_message(strings.update_progress(done, total), tone="notice", action=stop)

        self._update_check.install(release, installed, progress)

    def _cancel_update(self) -> None:
        """Cancel on the download's banner: the read stops at its next piece and nothing is installed."""
        if self._update_check is not None:
            self._update_check.cancel()
        self.report(strings.UPDATE_STOPPED, tone="notice")

    def wait_for_check(self) -> None:
        """Once the window is closed and before the program ends."""
        if self._update_check is not None:
            self._update_check.wait(CHECK_WAIT)

    def closeEvent(self, event) -> None:
        # Every timer, before the engine goes. The gamepad one was being
        # missed, and a poll that runs after release() calls into a media
        # player that is no longer there.
        for name in ("_drive_timer", "_tick", "_chrome_timer", "_pad_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        # And the disc being read, which is not a timer. A read that lands
        # after release() runs _on_disc_read against a freed engine and calls
        # open() on it — an access violation, reproducibly, three runs in
        # three. The excepthook catches it often enough to look survivable,
        # which is worse than crashing.
        self.reader.close()
        self._closing = True
        if self._film_pointer is not None:
            self._film_pointer.close()
        self._errands.stop_listening()
        if self._update_check is not None:
            self._update_check.cancel()
        # The shape of the window and the volume, for next time. Written
        # here and nowhere else, so a crash mid-run keeps the last good pair.
        try:
            if not self.isFullScreen():
                self.prefs.set_geometry(bytes(self.saveGeometry()))
            self.prefs.set_volume(self._volume)
            if repairs.ON:
                self.prefs.set_volume_before_mute(self._volume_before_mute)
            self.prefs.sync()
        except Exception:
            pass
        if self._dvd_menu is not None:
            self._dvd_menu.stop()
            self._dvd_menu = None
        if self._mac is not None:
            self._mac.close()
        if self._awake is not None:
            self._awake.hold("")
        self.engine.release()
        # After the engine as well: a disc only comes out once it is let go of.
        self._errands.wait(QUIT_WAIT)
        if (images := opened.here()) is not None:
            # After the engine, which had the disc open.
            images.shared().close()
        super().closeEvent(event)
