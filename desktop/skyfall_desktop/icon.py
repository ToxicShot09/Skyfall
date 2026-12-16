"""Skyfall's icon. `python -m skyfall_desktop.icon FILE` saves it, as an .ico with every size Windows uses or a large .png."""

import os
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Copies of the drawings in the repository's assets folder, made by scripts/make_icons.sh.
_DRAWINGS = Path(__file__).parent / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def draw(size: int) -> QImage:
    """The icon at one size. The smaller it is, the fewer squares its drawing has, so that it stays clear."""
    return _render("favicon-16" if size <= 20 else "favicon" if size <= 48 else "skyfall-app-icon", size)


def mark(size: int, dark: bool, ratio: float = 1) -> QPixmap:
    """The logo by itself, to sit on one of Skyfall's windows. `ratio` is the screen's pixels per point."""
    pixmap = QPixmap.fromImage(_render("skyfall-mark-small-white" if dark else "skyfall-mark-small", round(size * ratio)))
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _render(drawing: str, size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    QSvgRenderer(str(_DRAWINGS / f"{drawing}.svg")).render(p)
    p.end()
    return image


def app_icon() -> QIcon:
    icon = QIcon()
    for size in SIZES:
        icon.addPixmap(QPixmap.fromImage(draw(size)))
    return icon


def _picture(size: int) -> Image.Image:
    image = draw(size)  # in a variable because constBits() is only valid while the QImage exists
    return Image.frombytes("RGBA", (size, size), bytes(image.constBits()))


def save(path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    images = [_picture(size) for size in SIZES]
    largest = images.pop()
    if path.lower().endswith(".ico"):
        largest.save(path, sizes=[(size, size) for size in SIZES], append_images=images)
    else:
        largest.save(path)


if __name__ == "__main__":
    save(sys.argv[1])
