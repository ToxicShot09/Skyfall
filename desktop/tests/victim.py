"""A small window for the live tests to see, click and type into. Writes what happens to it to a file."""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

out = Path(sys.argv[1])
app = QApplication(["victim"])
window = QWidget()
window.setWindowTitle("Skyfall test window")
window.setStyleSheet("QWidget { background: #00a060; } QLineEdit, QPlainTextEdit { background: white; color: black; }")
field, button, page = QLineEdit(), QPushButton("Press me"), QPlainTextEdit("\n".join(map(str, range(300))))
column = QVBoxLayout(window)
column.setContentsMargins(40, 60, 40, 40)
for widget in (field, button, page):
    column.addWidget(widget)
clicks = []
button.clicked.connect(lambda: clicks.append(1))
screen = app.primaryScreen().geometry()


def spot(widget):
    point = widget.mapToGlobal(QPoint(widget.width() // 2, widget.height() // 2))
    return [(point.x() - screen.left()) / screen.width(), (point.y() - screen.top()) / screen.height()]


def report():
    corner = window.mapToGlobal(QPoint(15, 15))
    state = {
        "text": field.text(), "selected": field.selectedText(), "clicks": len(clicks), "scrolled": page.verticalScrollBar().value(),
        "active": window.isActiveWindow(), "field": spot(field), "button": spot(button), "page": spot(page),
        "corner": [(corner.x() - screen.left()) / screen.width(), (corner.y() - screen.top()) / screen.height()],
    }  # fmt: skip
    temporary = out.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(out)


timer = QTimer()
timer.timeout.connect(report)
timer.start(50)
window.setGeometry(screen.left() + 120, screen.top() + 100, 560, 420)
window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
window.show()
window.activateWindow()
QTimer.singleShot(120_000, app.quit)  # never left behind
app.exec()
