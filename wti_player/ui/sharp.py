"""Pictures at the size of the screen they land on.

A Retina screen has two pixels for each point, and a picture scaled to points
and handed over is stretched to fill them: soft covers, a soft bird. On a Mac
and on Linux each picture is scaled to the pixels it will really cover.

On Windows every function here answers the way the code did before it existed,
so nothing Windows draws has moved. Windows at 200 percent has the same
softness, and turning this on there is a choice for the machine that can look.
"""

from __future__ import annotations

import sys

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QPaintDevice, QPixmap

#: The systems whose pictures are drawn to the pixel.
TO_THE_PIXEL = sys.platform in ("darwin", "linux")


def ratio(device: QPaintDevice | None) -> float:
    """Pixels to a point on whatever is being painted."""
    if not TO_THE_PIXEL or device is None:
        return 1.0
    return max(1.0, float(device.devicePixelRatioF()))


def scaled(
    picture: QPixmap, size: QSize, shape: Qt.AspectRatioMode, pixels: float
) -> QPixmap:
    """``picture`` at ``size`` points. Lay it out by :func:`width` and :func:`height`."""
    out = picture.scaled(
        QSize(round(size.width() * pixels), round(size.height() * pixels)) if pixels != 1.0 else size,
        shape,
        Qt.TransformationMode.SmoothTransformation,
    )
    if pixels != 1.0:
        out.setDevicePixelRatio(pixels)
    return out


def width(picture: QPixmap) -> float:
    return picture.deviceIndependentSize().width() if TO_THE_PIXEL else picture.width()


def height(picture: QPixmap) -> float:
    return picture.deviceIndependentSize().height() if TO_THE_PIXEL else picture.height()


__all__ = ["height", "ratio", "scaled", "width"]
