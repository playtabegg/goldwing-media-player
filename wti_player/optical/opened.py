"""Who opens disc images here: each system does it in a way of its own."""

from __future__ import annotations

import sys
from types import ModuleType

from .. import repairs


def here() -> ModuleType | None:
    """The module that opens images on this system, or None where nobody does.

    It has ``identify_anything`` for the reader and ``shared`` for the window,
    which lets an image go with ``put_away``, ``keep_only`` and ``close``.
    """
    if sys.platform == "darwin":
        from . import mac_images

        return mac_images
    if sys.platform == "win32" and repairs.ON:
        from . import win_images

        return win_images
    if sys.platform.startswith("linux"):
        from . import linux_images

        return linux_images
    return None


__all__ = ["here"]
