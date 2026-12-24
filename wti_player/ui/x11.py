"""What starting takes on Linux, before there is a window.

Linux has two kinds of screen, X11 and Wayland, and libvlc draws into a window
of the first kind only. A Wayland desktop shows those as well, through a program
called XWayland that nearly every one has.
"""

from __future__ import annotations

import ctypes
import os
import re
from collections.abc import Mapping
from pathlib import Path

#: The name of the file that puts Goldwing in a desktop's menus, less its
#: ``.desktop``. The desktop finds the icon of an open window by it.
DESKTOP_FILE = "com.wetheindies.Goldwing"

NO_X11 = (
    "Goldwing shows films through X11, and this desktop does not offer it.\n\n"
    "On a Wayland desktop, X11 comes from a program called XWayland. Install "
    "XWayland, sign out and in again, and start Goldwing once more."
)


def call_this_program(name: str) -> None:
    """The name in the desktop's list of programs that run. It would be ``AppRun``."""
    try:
        ctypes.CDLL(None).prctl(15, name.encode(), 0, 0, 0)  # 15 is PR_SET_NAME. Fifteen letters at most.
    except (AttributeError, OSError):
        pass


def platform(environment: Mapping[str, str] = os.environ) -> list[str]:
    """What to tell Qt so that it uses X11.

    A desktop may ask every program for Wayland. That is overruled, or the film
    would open in a window of its own. Told to Qt and not written into the
    environment, which every program started from here is given. Anything else
    somebody asked for stays: the tests run on a platform without a screen.
    """
    asked = environment.get("QT_QPA_PLATFORM", "")
    if asked and not asked.startswith(("wayland", "xcb")):
        return []
    return ["-platform", "xcb"]


def theme() -> list[str]:
    """What to tell Qt so that people choose a file in their own desktop's window.

    Qt asks for it through the portal, which GNOME, KDE and most others have.
    The other way is GTK, which cannot be packed without all of GNOME's parts.
    With no portal there, Qt shows a window of its own. Everything else about
    the look stays as it was: Qt asks the desktop as before.
    """
    return ["-platformtheme", "xdgdesktopportal"]


def answers() -> bool:
    """Is there an X11 screen to draw on? Qt ends the program when there is not."""
    try:
        xcb = ctypes.CDLL("libxcb.so.1")
    except OSError:
        return True  # Qt says better than this what it is missing.
    xcb.xcb_connect.restype = ctypes.c_void_p
    xcb.xcb_connect.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
    xcb.xcb_connection_has_error.argtypes = [ctypes.c_void_p]
    xcb.xcb_disconnect.argtypes = [ctypes.c_void_p]
    connection = xcb.xcb_connect(None, None)
    try:
        return not xcb.xcb_connection_has_error(connection)
    finally:
        xcb.xcb_disconnect(connection)


def wayland_answers(environment: Mapping[str, str] = os.environ) -> bool:
    """Is there a Wayland desktop behind its name? Qt ends the program when not."""
    if environment.get("WAYLAND_SOCKET"):
        return True  # A line that is open already, and good for one use only.
    if not environment.get("WAYLAND_DISPLAY"):
        return False
    try:
        wayland = ctypes.CDLL("libwayland-client.so.0")
    except OSError:
        return False  # Qt goes by the same library.
    wayland.wl_display_connect.restype = ctypes.c_void_p
    wayland.wl_display_connect.argtypes = [ctypes.c_char_p]
    wayland.wl_display_disconnect.argtypes = [ctypes.c_void_p]
    connection = wayland.wl_display_connect(None)
    if connection:
        wayland.wl_display_disconnect(connection)
    return bool(connection)


def path_of(target: str) -> Path:
    """A file or folder as a desktop hands it over: a path, or a file:// address."""
    address = re.fullmatch(r"file:(?://[^/]*)?(/.*)", target, re.IGNORECASE | re.DOTALL)
    if address is None:
        return Path(target)
    # A name is bytes on Linux, and in an address a byte may be %20.
    name = re.sub(rb"%([0-9a-fA-F]{2})", lambda two: bytes((int(two[1], 16),)), os.fsencode(address[1]))
    return Path(os.fsdecode(name))
