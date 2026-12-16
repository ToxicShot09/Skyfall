"""Skyfall's icon: the same ring that marks where it acts. `python -m skyfall_desktop.icon FILE` saves it."""

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap


def _draw(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    line = size / 7
    p.setPen(QPen(QColor("#0a84ff"), line))
    p.setBrush(QColor(10, 132, 255, 60))
    inset = line / 2 + size / 16
    p.drawEllipse(pixmap.rect().toRectF().adjusted(inset, inset, -inset, -inset))
    p.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 64):
        icon.addPixmap(_draw(size))
    return icon


if __name__ == "__main__":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QGuiApplication([])
    os.makedirs(os.path.dirname(os.path.abspath(sys.argv[1])), exist_ok=True)
    if not _draw(256).save(sys.argv[1]):
        sys.exit(f"could not write {sys.argv[1]}")
