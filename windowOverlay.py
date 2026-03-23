import sys
import time as _time

from PyQt5 import QtGui, QtCore
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QPixmap, QPen, QPainter
from PyQt5.QtWidgets import QMainWindow, QApplication, QLabel, QGraphicsDropShadowEffect

SHOW_DURATION = 2.0
FADE_DURATION = 0.5

window = None
lastChanged = 0.0


def notifyChanged():
    global lastChanged
    lastChanged = _time.time()



ROW_H = 52
SIDE_PAD = 16
TOP_PAD = 14
BAR_H = 6
WIN_W = 260


class MainWindow(QMainWindow):
    audioLevels = {'tabs': []}
    page = "audioInfos"
    pixmap = None
    functionCallOnUpdate = None

    def __init__(self, callOnUpdate):
        QMainWindow.__init__(self)
        self.functionCallOnUpdate = callOnUpdate
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setWindowFlags(
            QtCore.Qt.WindowStaysOnTopHint |
            QtCore.Qt.FramelessWindowHint |
            QtCore.Qt.Tool |
            QtCore.Qt.WindowTransparentForInput
        )
        self.setDimensions(WIN_W, TOP_PAD * 2)
        self.label = QLabel(self)
        self.setCentralWidget(self.label)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(100)

    def setDimensions(self, width, height):
        screens = QApplication.screens()
        primary = QApplication.primaryScreen()
        target = next((s for s in screens if s != primary), primary)
        geom = target.geometry()
        self.setGeometry(geom.right() - width - 20, geom.top() + 20, width, height)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setColor(QtGui.QColor(0, 0, 0, 160))
        shadow.setOffset(0, 4)
        self.setGraphicsEffect(shadow)

        self.pixmap = QPixmap(self.size())
        self.pixmap.fill(QtCore.Qt.transparent)

    def update(self):
        self.functionCallOnUpdate()

        tabs = [t for t in self.audioLevels['tabs'] if t['title'].strip()]
        needed_h = TOP_PAD + len(tabs) * ROW_H + 24
        if self.pixmap.width() != WIN_W or self.pixmap.height() != needed_h:
            self.setDimensions(WIN_W, needed_h)

        self.pixmap.fill(QtCore.Qt.transparent)
        painter = QPainter(self.pixmap)
        painter.setRenderHint(QPainter.Antialiasing)

        # Background card
        painter.setBrush(QtGui.QColor(14, 14, 20))
        painter.setPen(QPen(QtGui.QColor(55, 55, 75), 1))
        painter.drawRoundedRect(self.pixmap.rect().adjusted(1, 1, -1, -1), 12, 12)

        bar_w = WIN_W - 2 * SIDE_PAD

        for i, app in enumerate(tabs):
            y = TOP_PAD + i * ROW_H
            bar_y = y + 27

            # Label
            painter.setFont(QtGui.QFont('Segoe UI', 9))
            painter.setPen(QPen(QtGui.QColor(200, 200, 218)))
            label_rect = QtCore.QRect(SIDE_PAD, y, WIN_W - SIDE_PAD * 2 - 44, bar_y - y)
            painter.drawText(label_rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, app['title'])

            # Percentage
            painter.setFont(QtGui.QFont('Segoe UI', 8))
            painter.setPen(QPen(QtGui.QColor(105, 105, 128)))
            pct_rect = QtCore.QRect(WIN_W - SIDE_PAD - 44, y, 44, bar_y - y)
            painter.drawText(pct_rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                             f"{int(app['percentage'] * 100)}%")

            # Bar track
            painter.setBrush(QtGui.QColor(35, 35, 48))
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawRoundedRect(SIDE_PAD, bar_y, bar_w, BAR_H, 3, 3)

            # Bar fill
            fill_w = max(0, int(bar_w * min(1.0, app['percentage'])))
            if fill_w > 0:
                c = QtGui.QColor(app['color'])
                c.setAlpha(210)
                painter.setBrush(c)
                painter.drawRoundedRect(SIDE_PAD, bar_y, fill_w, BAR_H, 3, 3)

        painter.end()

        elapsed = _time.time() - lastChanged
        if elapsed < SHOW_DURATION:
            opacity = 0.95
        elif elapsed < SHOW_DURATION + FADE_DURATION:
            opacity = 0.95 * (1.0 - (elapsed - SHOW_DURATION) / FADE_DURATION)
        else:
            opacity = 0.0
        self.setWindowOpacity(opacity)
        try:
            self.label.setPixmap(self.pixmap)
        except Exception:
            pass


def instantiateEverything(callOnUpdate=None):
    global window
    app = QApplication(sys.argv)
    window = MainWindow(callOnUpdate)
    window.show()
    app.exec_()
    window.update()



def setInformation(information):
    global window
    if window is not None:
        window.audioLevels = information
        window.page = "audioInfos"



def __init__(callOnUpdate=None):
    instantiateEverything(callOnUpdate)


if __name__ == '__main__':
    __init__()
