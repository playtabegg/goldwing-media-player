"""The screen stays on for a film, and may sleep under a menu, a pause and an album."""

from __future__ import annotations

import ctypes
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from tests.unit.test_window_repairs import make
from wti_player import repairs
from wti_player.engine.base import PlaybackState
from wti_player.ui import awake, linux

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="asks Windows itself")
on_linux = pytest.mark.skipif(sys.platform != "linux", reason="asks Linux itself")


def a_window(*, picture: bool = True, menu: bool = False) -> SimpleNamespace:
    return SimpleNamespace(_has_picture=lambda: picture or menu, _dvd_menu=object() if menu else None)


@pytest.mark.parametrize(
    ("shows", "state", "held"),
    [
        (a_window(), PlaybackState.PLAYING, awake.SCREEN),
        (a_window(picture=False), PlaybackState.PLAYING, awake.MACHINE),
        (a_window(menu=True), PlaybackState.PLAYING, ""),
        (a_window(), PlaybackState.PAUSED, ""),
        (a_window(), PlaybackState.STOPPED, ""),
        (a_window(picture=False), PlaybackState.ENDED, ""),
    ],
)
def test_what_is_held(shows, state, held) -> None:
    assert awake.what_to_hold(shows, state) == held


@on_windows
class TestWindows:
    @pytest.fixture
    def told(self, monkeypatch) -> list[int]:
        """What Windows is told, without telling it."""
        flags: list[int] = []
        kernel = SimpleNamespace(SetThreadExecutionState=lambda now: flags.append(now) or 1)
        monkeypatch.setattr(awake.ctypes, "WinDLL", lambda _name: _Kernel(kernel))
        return flags

    def test_a_film_an_album_and_nothing(self, told) -> None:
        held = awake.WindowsAwake()
        for what in (awake.SCREEN, awake.SCREEN, awake.MACHINE, "", ""):
            held.hold(what)
        # Said once each, and always "until it is said again".
        assert told == [0x80000003, 0x80000001, 0x80000000]

    def test_windows_itself_agrees(self) -> None:
        # Each answer is what this thread held before, whatever other programs hold.
        ask = ctypes.WinDLL("kernel32").SetThreadExecutionState
        ask.argtypes, ask.restype = [ctypes.c_uint32], ctypes.c_uint32
        ours = awake.WindowsAwake()
        for what, held in ((awake.SCREEN, 0x80000003), (awake.MACHINE, 0x80000001), ("", 0x80000000)):
            ours.hold(what)
            assert ask(0x80000000) == held
            ours.holding = "asked"  # The question let go of it.
        ours.hold("")

    def test_the_window_says_it_and_lets_go(self, qapp, monkeypatch, feature_disc) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        window = make()
        try:
            window.open_path(feature_disc)
            window.engine.play()
            window._on_tick()
            assert window._awake.holding == awake.SCREEN
            window._dvd_menu = SimpleNamespace(stop=lambda: None)
            window._on_tick()
            assert window._awake.holding == ""
            window._dvd_menu = None
            window._on_tick()
            assert window._awake.holding == awake.SCREEN
        finally:
            window.close()
        assert window._awake.holding == ""

    def test_without_the_repairs_libvlc_does_it_as_it_did(self, qapp, monkeypatch) -> None:
        monkeypatch.setattr(repairs, "ON", False)
        window = make()
        assert window._awake is None
        window.close()


class FakeBus:
    """The desktop's services, answering when they are told to."""

    def __init__(self, *services: str) -> None:
        self.services = set(services)
        self.said: list[tuple[str, str, tuple]] = []
        self.waiting: list = []
        self.late = False
        self._number = 40

    def ask(self, call, heard) -> None:
        name = call.interface.rsplit(".", 1)[-1]
        self.said.append((name, call.method, call.arguments))
        self._number += 1
        portal = call.interface.endswith("portal.Inhibit")
        answer = [f"/request/{self._number}" if portal else self._number]
        answers = answer if call.service in self.services else None
        if self.late:
            self.waiting.append(lambda: heard(answers))
        else:
            heard(answers)

    def answer(self) -> None:
        waiting, self.waiting = self.waiting, []
        for one in waiting:
            one()

    def methods(self) -> list[tuple[str, str]]:
        return [(name, method) for name, method, _ in self.said]


SAVER, SESSION = "org.freedesktop.ScreenSaver", "org.gnome.SessionManager"
POWER, PORTAL = "org.freedesktop.PowerManagement", "org.freedesktop.portal.Desktop"


class TestLinux:
    def test_a_film_an_album_and_nothing(self) -> None:
        bus = FakeBus(SAVER, SESSION)
        held = linux.Awake(bus)
        for what in (awake.SCREEN, awake.SCREEN, awake.MACHINE, "", ""):
            held.hold(what)
        # The album is held before the film is let go of, so the computer never has a moment to sleep in.
        assert bus.methods() == [
            ("ScreenSaver", "Inhibit"), ("SessionManager", "Inhibit"), ("ScreenSaver", "UnInhibit"),
            ("SessionManager", "Uninhibit"),
        ]
        assert bus.said[2][2] == (41,) and bus.said[3][2] == (42,)
        # 4 is sleeping, 8 is the screen: an album does not hold the screen.
        assert bus.said[1][2][3] == 4

    @pytest.mark.parametrize(
        ("there", "what", "asked"),
        [
            (SESSION, awake.SCREEN, ["ScreenSaver", "SessionManager"]),
            (PORTAL, awake.SCREEN, ["ScreenSaver", "SessionManager", "Inhibit"]),
            (POWER, awake.MACHINE, ["SessionManager", "Inhibit"]),
            (PORTAL, awake.MACHINE, ["SessionManager", "Inhibit", "Inhibit"]),
        ],
    )
    def test_the_next_one_is_asked_when_one_is_not_there(self, there: str, what: str, asked: list[str]) -> None:
        bus = FakeBus(there)
        held = linux.Awake(bus)
        held.hold(what)
        assert [name for name, _ in bus.methods()] == asked
        assert held.held == what
        held.hold("")
        let_go = {PORTAL: ("Request", "Close"), SESSION: ("SessionManager", "Uninhibit"), POWER: ("Inhibit", "UnInhibit")}
        assert bus.methods()[-1] == let_go[there]

    def test_the_session_manager_is_asked_to_hold_the_screen_too(self) -> None:
        bus = FakeBus(SESSION)
        linux.Awake(bus).hold(awake.SCREEN)
        # 4 is sleeping, 8 is the screen.
        assert bus.said[-1][2][3] == 4 | 8

    def test_nobody_to_ask_is_nothing_said(self) -> None:
        bus = FakeBus()
        held = linux.Awake(bus)
        held.hold(awake.SCREEN)
        assert held.holding == awake.SCREEN and held.held == ""
        asked = len(bus.said)
        held.hold("")
        assert len(bus.said) == asked

    def test_an_answer_that_comes_too_late_is_let_go_of(self) -> None:
        bus = FakeBus(SAVER)
        bus.late = True
        held = linux.Awake(bus)
        held.hold(awake.SCREEN)
        held.hold("")
        assert bus.methods() == [("ScreenSaver", "Inhibit")]
        bus.answer()
        assert bus.methods()[-1] == ("ScreenSaver", "UnInhibit")
        assert held.held == ""

    def test_a_no_that_comes_too_late_asks_nobody_else(self) -> None:
        bus = FakeBus()
        bus.late = True
        held = linux.Awake(bus)
        held.hold(awake.SCREEN)
        held.hold("")
        bus.answer()
        assert len(bus.said) == 1

    @on_linux
    def test_the_window_says_it_and_lets_go(self, qapp, monkeypatch, feature_disc) -> None:
        monkeypatch.setattr(repairs, "ON", True)
        bus = FakeBus(SAVER, SESSION)
        monkeypatch.setattr(linux, "Bus", lambda: bus)
        window = make()
        try:
            window.open_path(feature_disc)
            window.engine.play()
            window._on_tick()
            assert window._awake.held == awake.SCREEN
            window._dvd_menu = SimpleNamespace(stop=lambda: None)
            window._on_tick()
            assert window._awake.held == ""
            window._dvd_menu = None
            window._on_tick()
            assert window._awake.held == awake.SCREEN
        finally:
            window.close()
        assert window._awake.held == "" and bus.methods()[-1] == ("ScreenSaver", "UnInhibit")

    @on_linux
    def test_the_bus_itself_answers_or_says_no(self, qapp) -> None:
        """Every session bus has a list of who is on it. A computer without a bus says no at once."""
        heard: list = []
        bus = linux.Bus()
        door = "org.freedesktop.DBus"
        bus.ask(linux.Call(door, "/org/freedesktop/DBus", door, "NameHasOwner", (door,)), heard.append)
        bus.ask(linux.Call("com.wetheindies.nobody", "/", "com.wetheindies.nobody", "Ask"), heard.append)
        # A number without a sign goes out as one, or this is a complaint about its kind.
        bus.ask(linux.Call(door, "/org/freedesktop/DBus", door, "RequestName", ("com.wetheindies.test", linux.Number(4))), heard.append)
        for _ in range(500):
            if len(heard) == 3:
                break
            qapp.processEvents()
            time.sleep(0.01)
        connected = bus._bus is not None and bus._bus.isConnected()
        assert heard == ([[True], None, [1]] if connected else [None, None, None])


class _Kernel:
    """Holds a function the way ``ctypes`` does, with room for its types."""

    def __init__(self, kernel: SimpleNamespace) -> None:
        def said(flags: int) -> int:
            return kernel.SetThreadExecutionState(flags)

        self.SetThreadExecutionState = said


@pytest.mark.engine
@on_windows
def test_libvlc_leaves_the_screen_to_the_window(libvlc, monkeypatch) -> None:
    from wti_player.engine import vlc_engine

    def args(on: bool) -> list[str]:
        seen: list[list[str]] = []
        monkeypatch.setattr(repairs, "ON", on)
        monkeypatch.setattr(
            vlc_engine, "load_vlc", lambda: SimpleNamespace(Instance=lambda given: seen.append(given))
        )
        with pytest.raises(vlc_engine.EngineError):
            vlc_engine.VlcEngine()
        return seen[0]

    assert "--no-disable-screensaver" in args(True)
    assert "--no-disable-screensaver" not in args(False)
