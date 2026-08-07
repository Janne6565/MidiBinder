"""Frameless on-screen volume overlay.

Appears on the secondary monitor when a level changes and fades out again.
The window is click-through (WindowTransparentForInput) so it never steals
focus or blocks what is underneath it.
"""

import sys
import time

from PyQt5 import QtCore, QtGui
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QLabel,
    QMainWindow,
)

from .config import (
    OVERLAY_BAR_HEIGHT,
    OVERLAY_FADE_DURATION,
    OVERLAY_ROW_HEIGHT,
    OVERLAY_SHOW_DURATION,
    OVERLAY_SIDE_PADDING,
    OVERLAY_TOP_PADDING,
    OVERLAY_WIDTH,
)

_last_changed = 0.0

BACKGROUND = QtGui.QColor(14, 14, 20)
BORDER = QtGui.QColor(55, 55, 75)
LABEL_COLOR = QtGui.QColor(200, 200, 218)
PERCENT_COLOR = QtGui.QColor(105, 105, 128)
TRACK_COLOR = QtGui.QColor(35, 35, 48)
MAX_OPACITY = 0.95


def notify_changed():
    """Wake the overlay up; call whenever a displayed level changes."""
    global _last_changed
    _last_changed = time.time()


def _current_opacity():
    elapsed = time.time() - _last_changed
    if elapsed < OVERLAY_SHOW_DURATION:
        return MAX_OPACITY
    if elapsed < OVERLAY_SHOW_DURATION + OVERLAY_FADE_DURATION:
        faded = (elapsed - OVERLAY_SHOW_DURATION) / OVERLAY_FADE_DURATION
        return MAX_OPACITY * (1.0 - faded)
    return 0.0


class VolumeOverlay(QMainWindow):
    """``get_levels`` is polled for a list of {title, percentage, color} dicts."""

    def __init__(self, get_levels, refresh_ms=100):
        super().__init__()
        self.get_levels = get_levels
        self.pixmap = None

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setWindowFlags(
            QtCore.Qt.WindowStaysOnTopHint
            | QtCore.Qt.FramelessWindowHint
            | QtCore.Qt.Tool
            | QtCore.Qt.WindowTransparentForInput
        )
        self._resize_to(OVERLAY_WIDTH, OVERLAY_TOP_PADDING * 2)

        self.label = QLabel(self)
        self.setCentralWidget(self.label)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(refresh_ms)

    def _resize_to(self, width, height):
        """Place the card top-right on the secondary monitor, if there is one."""
        primary = QApplication.primaryScreen()
        target = next((s for s in QApplication.screens() if s != primary), primary)
        geom = target.geometry()
        self.setGeometry(geom.right() - width - 20, geom.top() + 20, width, height)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setColor(QtGui.QColor(0, 0, 0, 160))
        shadow.setOffset(0, 4)
        self.setGraphicsEffect(shadow)

        self.pixmap = QPixmap(self.size())
        self.pixmap.fill(QtCore.Qt.transparent)

    def _refresh(self):
        tabs = [t for t in self.get_levels() if t["title"].strip()]

        needed_height = OVERLAY_TOP_PADDING + len(tabs) * OVERLAY_ROW_HEIGHT + 24
        if self.pixmap.width() != OVERLAY_WIDTH or self.pixmap.height() != needed_height:
            self._resize_to(OVERLAY_WIDTH, needed_height)

        self._paint(tabs)
        self.setWindowOpacity(_current_opacity())
        self.label.setPixmap(self.pixmap)

    def _paint(self, tabs):
        self.pixmap.fill(QtCore.Qt.transparent)
        painter = QPainter(self.pixmap)
        painter.setRenderHint(QPainter.Antialiasing)

        painter.setBrush(BACKGROUND)
        painter.setPen(QPen(BORDER, 1))
        painter.drawRoundedRect(self.pixmap.rect().adjusted(1, 1, -1, -1), 12, 12)

        bar_width = OVERLAY_WIDTH - 2 * OVERLAY_SIDE_PADDING

        for i, tab in enumerate(tabs):
            y = OVERLAY_TOP_PADDING + i * OVERLAY_ROW_HEIGHT
            bar_y = y + 27
            percentage = max(0.0, min(1.0, tab["percentage"]))

            painter.setFont(QtGui.QFont("Segoe UI", 9))
            painter.setPen(QPen(LABEL_COLOR))
            painter.drawText(
                QtCore.QRect(OVERLAY_SIDE_PADDING, y,
                             OVERLAY_WIDTH - OVERLAY_SIDE_PADDING * 2 - 44, bar_y - y),
                QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                tab["title"],
            )

            painter.setFont(QtGui.QFont("Segoe UI", 8))
            painter.setPen(QPen(PERCENT_COLOR))
            painter.drawText(
                QtCore.QRect(OVERLAY_WIDTH - OVERLAY_SIDE_PADDING - 44, y, 44, bar_y - y),
                QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                f"{int(percentage * 100)}%",
            )

            painter.setBrush(TRACK_COLOR)
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawRoundedRect(
                OVERLAY_SIDE_PADDING, bar_y, bar_width, OVERLAY_BAR_HEIGHT, 3, 3
            )

            fill_width = int(bar_width * percentage)
            if fill_width > 0:
                color = QtGui.QColor(tab["color"])
                color.setAlpha(210)
                painter.setBrush(color)
                painter.drawRoundedRect(
                    OVERLAY_SIDE_PADDING, bar_y, fill_width, OVERLAY_BAR_HEIGHT, 3, 3
                )

        painter.end()


def run(get_levels):
    """Show the overlay and run the Qt event loop. Blocks until the app quits."""
    app = QApplication(sys.argv)
    window = VolumeOverlay(get_levels)
    window.show()
    return app.exec_()
