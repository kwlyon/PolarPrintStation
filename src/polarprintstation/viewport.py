"""Interactive Qt scene surface with a software depth-buffer fallback."""

from time import monotonic

import numpy as np
from PyQt5.QtCore import QLineF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from .model_scene import CameraView, plate_surfaces, raster_image


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 260)
        self.scene = None
        self.diameter = 0
        self.plate = ()
        self.toolpath = ()
        self.travel = ()
        self.warning = False
        self.camera = CameraView()
        self.previous = None
        self.drag_button = Qt.NoButton
        self.frame_ms = 0.0
        self._image = None

    def set_model(self, scene, warning=False, *, fit=False):
        first = self.scene is None
        self.scene = scene
        self.warning = warning
        if fit or first:
            self.fit()
        else:
            self.redraw()

    def set_plate(self, diameter):
        if diameter != self.diameter:
            self.diameter = diameter
            self.plate = plate_surfaces(diameter)
            self.fit()

    def set_toolpath(self, segments, travel=()):
        self.toolpath, self.travel = segments, travel
        self.redraw()

    def fit(self):
        self.camera.fit(self.scene.bounds if self.scene else None, self.diameter if self.scene is None else 0)
        self.redraw()

    def set_view(self, name):
        self.camera.preset(name)
        self.fit()

    def redraw(self):
        self._image = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() in (Qt.LeftButton, Qt.RightButton, Qt.MiddleButton):
            self.previous = event.pos()
            self.drag_button = event.button()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.previous is None:
            return
        delta = event.pos() - self.previous
        if self.drag_button == Qt.LeftButton:
            self.camera.orbit(delta.x(), delta.y())
        else:
            self.camera.pan += (delta.x() / self.width(), delta.y() / self.height())
        self.previous = event.pos()
        self.redraw()

    def mouseReleaseEvent(self, event):
        if event.button() == self.drag_button:
            self.previous = None
            self.drag_button = Qt.NoButton
            self.redraw()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fit()

    def wheelEvent(self, event):
        self.camera.zoom = max(0.2, min(25.0, self.camera.zoom * 1.14 ** (event.angleDelta().y() / 120)))
        self.redraw()
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw()

    def paintEvent(self, event):
        draw = QPainter(self)
        if self.toolpath or self.travel:
            self._draw_path(draw)
            return
        if self.scene is None and not self.plate:
            draw.fillRect(self.rect(), QColor("#0b141d"))
            draw.setPen(QColor("#9eb3c8"))
            draw.drawText(self.rect(), Qt.AlignCenter, "Import a model to preview it")
            return
        if self._image is None:
            start = monotonic()
            limit = 340 if self.previous is not None else 700
            ratio = min(1, limit / max(self.width(), self.height()))
            width, height = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
            surfaces = (self.scene.fallback, *self.plate) if self.scene else self.plate
            pixels = raster_image(surfaces, self.camera, width, height, self.warning)
            self._image = QImage(pixels.data, width, height, width * 3, QImage.Format_RGB888).copy()
            self.frame_ms = (monotonic() - start) * 1000
        draw.setRenderHint(QPainter.SmoothPixmapTransform)
        draw.drawImage(self.rect(), self._image)

    def _draw_path(self, draw):
        draw.fillRect(self.rect(), QColor("#0b141d"))
        segments = np.concatenate(tuple(np.asarray(group) for group in (self.travel, self.toolpath) if group))
        points = segments.reshape(-1, 2)
        lower, upper = points.min(axis=0), points.max(axis=0)
        scale = min((self.width() - 36) / max(1, upper[0] - lower[0]),
                    (self.height() - 36) / max(1, upper[1] - lower[1]))
        projected = (points - (lower + upper) / 2) * (scale, -scale) + (self.width() / 2, self.height() / 2)
        lines = [QLineF(*coords) for coords in projected.reshape(-1, 4)]
        for group, color, title, x in ((lines[:len(self.travel)], "#8196ad", "Travel", 16),
                                       (lines[len(self.travel):], "#6cdfce", "Extrusion", 78)):
            draw.setPen(QPen(QColor(color), 1))
            if group:
                draw.drawLines(group)
            draw.drawText(x, 20, title)
