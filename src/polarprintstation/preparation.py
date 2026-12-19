"""Qt model preparation and offline slicing workspace."""

from math import cos, pi, sin
from pathlib import Path
from uuid import uuid4

from PyQt5.QtCore import QPointF, Qt, QUrl
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from .mesh import read_mesh, staged_name, write_stl
from .email_ui import EmailOptIn
from .protocol import NATIVE_PROFILES
from .slicing import SliceSettings, run_cura
from .widgets import button, duration, label


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 260)
        self.facets = ()
        self.diameter = 0
        self.toolpath = ()
        self.yaw = -0.62
        self.previous = None

    def mousePressEvent(self, event):
        self.previous = event.x()

    def mouseMoveEvent(self, event):
        if self.previous is not None:
            self.yaw += (event.x() - self.previous) * 0.012
            self.previous = event.x()
            self.update()

    def mouseReleaseEvent(self, event):
        self.previous = None

    def paintEvent(self, event):
        draw = QPainter(self)
        draw.setRenderHint(QPainter.Antialiasing)
        draw.fillRect(self.rect(), QColor("#0b141d"))
        if not self.facets and not self.toolpath:
            draw.setPen(QColor("#9eb3c8"))
            draw.drawText(self.rect(), Qt.AlignCenter, "Import a model to preview it")
            return
        if self.toolpath:
            self._draw_path(draw)
            return
        c, s = cos(self.yaw), sin(self.yaw)

        def project(point):
            x, y, z = point
            return x * c - y * s, (x * s + y * c) * 0.5 - 0.87 * z

        radius = self.diameter / 2
        surface = ([project((radius * cos(i * pi / 32), radius * sin(i * pi / 32), 0))
                    for i in range(64)] if radius else [])
        projected = [tuple(project(point) for point in face) for face in self.facets]
        points = [*surface, *(point for face in projected for point in face)]
        min_x, max_x = min(x for x, y in points), max(x for x, y in points)
        min_y, max_y = min(y for x, y in points), max(y for x, y in points)
        zoom = min((self.width() - 36) / max(1, max_x - min_x),
                   (self.height() - 48) / max(1, max_y - min_y))
        cx = (self.width() - zoom * (min_x + max_x)) / 2
        cy = (self.height() - zoom * (min_y + max_y)) / 2

        def polygon(points):
            return QPolygonF([QPointF(cx + x * zoom, cy + y * zoom) for x, y in points])

        if surface:
            draw.setBrush(QColor("#142e39"))
            draw.setPen(QPen(QColor("#3c6876"), 1))
            draw.drawPolygon(polygon(surface))
        draw.setBrush(Qt.NoBrush)
        draw.setPen(QPen(QColor("#6cdfce"), 0.7))
        for face in projected:
            draw.drawPolygon(polygon(face))

    def _draw_path(self, draw):
        xs = [value for x, y, nx, ny in self.toolpath for value in (x, nx)]
        ys = [value for x, y, nx, ny in self.toolpath for value in (y, ny)]
        zoom = min((self.width() - 36) / max(1, max(xs) - min(xs)),
                   (self.height() - 36) / max(1, max(ys) - min(ys)))
        cx, cy = self.width() / 2 - zoom * (min(xs) + max(xs)) / 2, self.height() / 2 + zoom * (min(ys) + max(ys)) / 2
        draw.setPen(QPen(QColor("#6cdfce"), 1))
        for x, y, nx, ny in self.toolpath:
            draw.drawLine(QPointF(cx + x * zoom, cy - y * zoom), QPointF(cx + nx * zoom, cy - ny * zoom))


def spin(value, low, high, step=1.0):
    field = QDoubleSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.setSingleStep(step)
    return field


class Preparation(QWidget):
    def __init__(self, jobs_dir, background, queue, notify, commission):
        super().__init__()
        self.setAcceptDrops(True)
        self.jobs_dir = jobs_dir
        self.background = background
        self.queue = queue
        self.notify = notify
        self.commission = commission
        self.model = None
        self.stem = ""
        self.toolpath_info = None
        self.preview = Preview()
        self.description = label("No model loaded", "subtle")
        self.description.setWordWrap(True)
        self.printer = QComboBox()
        self.profile = QComboBox()
        self.printer.currentIndexChanged.connect(self._bed_changed)
        self.scale = spin(100, 1, 1000)
        self.rotation = [spin(0, -360, 360) for _ in range(3)]
        self.offset = [spin(0, -1000, 1000) for _ in range(3)]
        self.center = QCheckBox("Center and place on plate")
        self.center.setChecked(True)
        self.layer = spin(0.20, 0.05, 0.8, 0.02)
        self.infill = QSpinBox()
        self.infill.setRange(0, 100)
        self.infill.setValue(20)
        self.pattern = QComboBox()
        self.pattern.addItems(("grid", "lines", "gyroid", "triangles"))
        self.walls = QSpinBox()
        self.walls.setRange(1, 12)
        self.walls.setValue(2)
        self.material = QComboBox()
        self.material.addItems(("PLA example", "PETG example", "Custom"))
        self.hot = QSpinBox()
        self.hot.setRange(100, 340)
        self.hot.setValue(195)
        self.speed = QSpinBox()
        self.speed.setRange(5, 300)
        self.speed.setValue(40)
        self.material.currentTextChanged.connect(self._material)
        self.support = QCheckBox("Generate supports")
        self.adhesion = QComboBox()
        self.adhesion.addItems(("none", "skirt", "brim", "raft"))
        self.cura = QLineEdit("CuraEngine")
        self.definition = QLineEdit()
        self.definition.setPlaceholderText("Cura machine definition JSON")
        self.extruder = QLineEdit()
        self.extruder.setPlaceholderText("Optional Cura extruder definition JSON")
        self.layer_view = QComboBox()
        self.layer_view.addItem("Model view", None)
        self.layer_view.currentIndexChanged.connect(self._show_layer)
        layout = QVBoxLayout(self)
        layout.addWidget(label("Model preparation", "title"))
        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(self.preview, 1)
        left.addWidget(self.description)
        left.addWidget(self.layer_view)
        body.addLayout(left, 6)
        settings = QWidget()
        form = QFormLayout(settings)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow(button("Import STL or OBJ", self.open_model, "primary"))
        form.addRow(label("Onboard slicing", "heading"))
        form.addRow("Target printer", self.printer)
        form.addRow("Onboard profile", self.profile)
        self.commission_note = label("Approve an onboard profile and verify the build volume for this printer.", "subtle")
        self.commission_note.setWordWrap(True)
        self.commission_button = button("Commission Printer", lambda: self.commission(self.printer.currentData()[0]))
        self.commission_note.hide()
        self.commission_button.hide()
        form.addRow(self.commission_note)
        form.addRow(self.commission_button)
        form.addRow("Scale (%)", self.scale)
        for axis, rotation, offset in zip("XYZ", self.rotation, self.offset):
            form.addRow(f"Rotate {axis} (°)", rotation)
            form.addRow(f"Offset {axis} (mm)", offset)
        form.addRow(self.center)
        form.addRow(button("Update model preview", self.refresh_preview))
        self.email = EmailOptIn()
        self.email.hide()
        form.addRow(self.email)
        form.addRow(button("Add onboard job to queue", self.stage_model, "primary"))
        form.addRow(label("Offline G-code export", "heading"))
        export_note = label("Uses the settings below. Output stays on this workstation.", "subtle")
        export_note.setWordWrap(True)
        form.addRow(export_note)
        for title, field in (("CuraEngine command", self.cura), ("Machine definition", self.definition),
                             ("Extruder definition", self.extruder),
                             ("Material preset", self.material), ("Layer height (mm)", self.layer),
                             ("Infill (%)", self.infill), ("Infill pattern", self.pattern),
                             ("Perimeters", self.walls), ("Extruder (°C)", self.hot),
                             ("Speed (mm/s)", self.speed), ("Adhesion", self.adhesion)):
            form.addRow(title, field)
        form.addRow(self.support)
        form.addRow(button("Choose machine definition", lambda: self.pick_definition(self.definition)))
        form.addRow(button("Choose extruder definition", lambda: self.pick_definition(self.extruder)))
        form.addRow(button("Slice and export G-code", self.export_gcode))
        panel = QScrollArea()
        panel.setWidgetResizable(True)
        panel.setWidget(settings)
        body.addWidget(panel, 5)
        layout.addLayout(body)

    def _material(self, value):
        if value == "PETG example":
            self.hot.setValue(225)
            self.speed.setValue(35)
        elif value == "PLA example":
            self.hot.setValue(195)
            self.speed.setValue(40)

    def set_printers(self, choices):
        selected = self.printer.currentData()
        current = [(self.printer.itemText(index), self.printer.itemData(index))
                   for index in range(self.printer.count())]
        approved = tuple(name for name in NATIVE_PROFILES if any(name in data[4] for _, data in choices))
        desired = [("Next compatible printer", ("", 0, 0, "", approved)), *choices]
        if current == desired:
            return
        self.printer.blockSignals(True)
        self.printer.clear()
        for name, value in desired:
            self.printer.addItem(name, value)
        previous = next((index for index, (_, data) in enumerate(desired)
                         if selected and selected[0] == data[0]), 0)
        self.printer.setCurrentIndex(previous)
        self.printer.blockSignals(False)
        self._bed_changed()

    def _bed_changed(self):
        data = self.printer.currentData()
        self.preview.diameter = data[1] if data else 0
        previous = self.profile.currentText()
        approved = data[4] if data else ()
        self.profile.clear()
        self.profile.addItems(approved)
        if data and data[3] in approved:
            self.profile.setCurrentText(data[3])
        elif previous in approved:
            self.profile.setCurrentText(previous)
        needs_commissioning = bool(data and data[0] and (not approved or not data[1] or not data[2]))
        self.commission_note.setVisible(needs_commissioning)
        self.commission_button.setVisible(needs_commissioning)
        self.preview.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if isinstance(url, QUrl) and url.isLocalFile():
                self.load_model(Path(url.toLocalFile()))
                event.acceptProposedAction()
                return

    def open_model(self):
        name, _ = QFileDialog.getOpenFileName(self, "Import model", "", "Mesh (*.stl *.STL *.obj *.OBJ)")
        if name:
            self.load_model(Path(name))

    def load_model(self, path):
        def ready(mesh):
            self.model, self.stem = mesh, path.stem
            self.toolpath_info = None
            self.layer_view.clear()
            self.layer_view.addItem("Model view", None)
            self.refresh_preview()
        self.background(lambda: read_mesh(path), ready, "Loading model")

    def _transform(self):
        if not self.model:
            raise ValueError("Import a model first")
        mesh = self.model
        inputs = (self.scale.value() / 100, tuple(field.value() for field in self.rotation),
                  tuple(field.value() for field in self.offset), self.center.isChecked())
        return lambda: mesh.transformed(*inputs)

    def refresh_preview(self):
        if not self.model:
            return
        transform = self._transform()
        bed = self.printer.currentData()
        def calculate():
            mesh = transform()
            result = ""
            if bed and bed[1] and bed[2]:
                try:
                    mesh.validate(bed[1], bed[2])
                    result = "Fits selected build volume"
                except ValueError as error:
                    result = str(error)
            return mesh.facets[::max(1, (len(mesh.facets) + 1999) // 2000)], mesh.dimensions, result
        def ready(data):
            faces, size, result = data
            self.preview.facets = faces
            self.layer_view.setCurrentIndex(0)
            self.preview.toolpath = ()
            self.preview.update()
            self.description.setText(f"{self.stem}  ·  {' × '.join(f'{value:.2f}' for value in size)} mm"
                                     + (f"  ·  {result}" if result else ""))
        self.background(calculate, ready, "Updating model preview")

    def stage_model(self):
        if not self.model:
            self.notify("Import a model first")
            return
        if not self.profile.currentText():
            self.notify("Select a printer with a commissioned onboard profile to queue this model")
            return
        try:
            recipient = self.email.recipient() if not self.email.isHidden() else None
        except ValueError as error:
            self.notify(str(error))
            self.email.address.setFocus()
            return
        transform = self._transform()
        target, diameter, height, _, _ = self.printer.currentData()
        job_id = uuid4().hex
        path = self.jobs_dir / staged_name(self.stem, job_id)
        profile = self.profile.currentText()
        def stage():
            mesh = transform()
            if diameter and height:
                mesh.validate(diameter, height)
            write_stl(path, mesh)
            return path
        self.background(stage, lambda output: self.queue(output, target, profile, job_id, email=recipient),
                        "Preparing onboard STL")
        self.email.reset()

    def pick_definition(self, field):
        name, _ = QFileDialog.getOpenFileName(self, "Choose Cura machine definition", "", "Machine definition (*.json)")
        if name:
            field.setText(name)

    def export_gcode(self):
        if not self.model:
            self.notify("Import a model first")
            return
        if not self.definition.text().strip() or not self.cura.text().strip():
            self.notify("Choose a CuraEngine executable and machine definition first")
            return
        output, _ = QFileDialog.getSaveFileName(self, "Export offline G-code", self.stem + ".gcode", "G-code (*.gcode)")
        if not output:
            return
        output = Path(output)
        if output.suffix.lower() != ".gcode":
            output = output.with_suffix(".gcode")
        transform = self._transform()
        definition, program = self.definition.text().strip(), self.cura.text().strip()
        extruder = self.extruder.text().strip()
        settings = SliceSettings(self.layer.value(), self.infill.value(), self.pattern.currentText(),
                                 self.walls.value(), self.hot.value(), self.speed.value(),
                                 self.support.isChecked(), self.adhesion.currentText())
        temporary = self.jobs_dir / staged_name("offline", uuid4().hex)
        def export():
            try:
                write_stl(temporary, transform())
                return run_cura(program, definition, temporary, output, settings, extruder)
            finally:
                temporary.unlink(missing_ok=True)
        def ready(result):
            self.toolpath_info = result
            self.layer_view.clear()
            self.layer_view.addItem("Model view", None)
            for layer in sorted(result.layers):
                self.layer_view.addItem(f"Toolpath layer {layer}", layer)
            if self.layer_view.count() > 1:
                self.layer_view.setCurrentIndex(1)
            material = f"{result.filament_mm:g} mm filament" if result.filament_mm is not None else "Filament unavailable"
            self.description.setText(f"Exported {output.name} · {duration(result.seconds)} estimated · {material}")
        self.background(export, ready, "Running CuraEngine")

    def _show_layer(self):
        layer = self.layer_view.currentData()
        self.preview.toolpath = self.toolpath_info.layers.get(layer, ()) if self.toolpath_info else ()
        self.preview.update()
