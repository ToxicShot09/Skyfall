"""Line icons, drawn here because a font may not have them. Each fills a 16 by 16 square."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SOLID = 'fill="currentColor" stroke="none"'

_DRAWINGS = {
    # buttons
    "menu": f'<g {_SOLID}><circle cx="3.4" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.6" cy="8" r="1.3"/></g>',
    "minus": '<path d="M3.6 8h8.8"/>',
    "close": '<path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6"/>',
    "pause": f'<g {_SOLID}><rect x="4" y="3" width="2.9" height="10" rx="1"/><rect x="9.1" y="3" width="2.9" height="10" rx="1"/></g>',
    "stop": f'<rect x="3.6" y="3.6" width="8.8" height="8.8" rx="1.6" {_SOLID}/>',
    "play": f'<path d="M4.8 3.5v9a.7.7 0 0 0 1.1.6l7-4.5a.7.7 0 0 0 0-1.2l-7-4.5a.7.7 0 0 0-1.1.6z" {_SOLID}/>',
    "mic": '<rect x="5.8" y="1.9" width="4.4" height="7.6" rx="2.2"/><path d="M3.6 7.6a4.4 4.4 0 0 0 8.8 0M8 12v2.2"/>',
    "mic_on": '<rect x="5.8" y="1.9" width="4.4" height="7.6" rx="2.2" fill="currentColor"/><path d="M3.6 7.6a4.4 4.4 0 0 0 8.8 0M8 12v2.2"/>',
    "send": '<path d="M8 13V3.2M3.7 7.4L8 3.1l4.3 4.3"/>',
    "right": '<path d="M6.2 4.2L10 8l-3.8 3.8"/>',
    "down": '<path d="M4.2 6.2L8 10l3.8-3.8"/>',
    "choose": '<path d="M5 6.2L8 3.2l3 3M5 9.8l3 3 3-3"/>',
    "copy": '<rect x="5.6" y="5.6" width="8" height="8" rx="2"/><path d="M3.8 10.3a1.7 1.7 0 0 1-1.4-1.7V4.1a1.7 1.7 0 0 1 1.7-1.7h4.5a1.7 1.7 0 0 1 1.7 1.4"/>',
    "check": '<path d="M3.2 8.5l3.2 3.2 6.4-7.2"/>',
    "retry": '<path d="M13.2 8a5.2 5.2 0 1 1-1.5-3.7l1.5 1.5M13.2 2.6v3.2H10"/>',
    "log": '<path d="M4 2.2h5l3.4 3.4v8.2H4zM6.4 8.2H10M6.4 10.8H10"/>',
    # what Skyfall does
    "look": '<path d="M1.7 8S4.1 3.7 8 3.7 14.3 8 14.3 8 11.9 12.3 8 12.3 1.7 8 1.7 8z"/><circle cx="8" cy="8" r="1.9"/>',
    "click": '<path d="M6.4 6.4l7.2 2.7-3.1 1.4-1.4 3.1zM3.1 3.1l1.2 1.2M6.6 1.7v1.6M1.7 6.6h1.6"/>',
    "write": '<rect x="1.7" y="4" width="12.6" height="8" rx="1.9"/><path d="M4.5 6.8h.01M6.9 6.8h.01M9.2 6.8h.01M11.5 6.8h.01M5.4 9.4h5.2"/>',
    "key": '<rect x="2.3" y="2.3" width="11.4" height="11.4" rx="2.8"/><path d="M10.6 5.6v2.9H5.7M7.3 6.8L5.6 8.5l1.7 1.7"/>',
    "scroll": '<path d="M5 2.8v10.4M2.9 11L5 13.2 7.1 11M11 13.2V2.8M8.9 5L11 2.8 13.1 5"/>',
    "open_app": '<rect x="1.9" y="3" width="12.2" height="10" rx="2"/><path d="M1.9 6.1h12.2"/>',
    "open_url": '<circle cx="8" cy="8" r="5.8"/><path d="M2.2 8h11.6M8 2.2c3.2 3.4 3.2 8.2 0 11.6M8 2.2C4.800 5.600 4.800 10.400 8 13.800"/>',
    "note": '<path d="M3 2.8h10v6.800L9.600 13.200H3zM5.600 6h4.800M5.600 8.700h2.600"/>',
    "point": '<circle cx="8" cy="8" r="4"/><path d="M8 1.7V4M8 12v2.300M1.700 8H4M12 8h2.300"/>',
    "drag": '<path d="M8 2v12M2 8h12M6.400 3.600L8 2l1.600 1.600M6.400 12.400L8 14l1.600-1.600M3.600 6.400L2 8l1.600 1.600M12.400 6.400L14 8l-1.600 1.600"/>',
    "wait": '<path d="M4.400 2.400h7.200M4.400 13.600h7.200M5.200 2.400c0 3 1.800 4 2.800 5.600 1-1.600 2.800-2.600 2.800-5.600M5.200 13.600c0-3 1.800-4 2.800-5.600 1 1.600 2.800 2.600 2.800 5.600"/>',
    "said": '<path d="M2.600 4.600a2 2 0 0 1 2-2h6.800a2 2 0 0 1 2 2v3.800a2 2 0 0 1-2 2H7.600l-3 2.700v-2.700a2 2 0 0 1-2-2z"/>',
    "step": '<circle cx="8" cy="8" r="3"/>',
    # ideas
    "clock": '<circle cx="8" cy="8" r="5.700"/><path d="M8 4.900V8.200l2.200 1.300"/>',
    "lines": '<path d="M2.800 4.300h10.400M2.800 8h10.400M2.800 11.700h6.400"/>',
    "list": '<path d="M6.600 4.300h6.800M6.600 8h6.800M6.600 11.700h6.800M2.900 4.300h.01M2.900 8h.01M2.900 11.700h.01"/>',
    "app": '<rect x="2.300" y="2.300" width="11.400" height="11.400" rx="3"/>',
}  # fmt: skip


@lru_cache(maxsize=256)
def _pixmap(name: str, size: float, rgba: int, ratio: float, stroke: float) -> QPixmap:
    colour = QColor.fromRgba(rgba)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
        f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{_DRAWINGS[name]}</svg>'
    ).replace("currentColor", colour.name())
    pixels = max(1, round(size * ratio))
    pixmap = QPixmap(pixels, pixels)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setOpacity(colour.alphaF())
    QSvgRenderer(QByteArray(svg.encode())).render(p)
    p.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def has(name: str) -> bool:
    return name in _DRAWINGS


def draw(p: QPainter, name: str, box: QRectF, colour: QColor, stroke: float = 1.4) -> None:
    """Draw an icon in the middle of a box, as large as fits."""
    size = min(box.width(), box.height())
    pixmap = _pixmap(name, size, colour.rgba(), p.device().devicePixelRatioF(), stroke)
    p.drawPixmap(QRectF(box.center().x() - size / 2, box.center().y() - size / 2, size, size), pixmap, QRectF(pixmap.rect()))
