"""Qt model preparation and offline slicing workspace."""

from pathlib import Path
from uuid import uuid4

from PyQt5.QtCore import QTimer, QUrl
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QLineEdit, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from .mesh import read_mesh, staged_name, write_stl
from .model_scene import CameraView, ModelScene
from .email_ui import EmailOptIn
from .protocol import NATIVE_PROFILES
from .slicing import SliceSettings, run_cura
from .viewport import Preview
from .widgets import button, duration, label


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
        self.load_revision = 0
        self.preview_revision = 0
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh_preview)
        self.preview = Preview()
        self.description = label("No model loaded", "subtle")
        self.description.setWordWrap(True)
        self.printer = QComboBox()
        self.profile = QComboBox()
        self.printer.currentIndexChanged.connect(self._bed_changed)
        self.scale = spin(100, 1, 1000)
        self.rotation = [spin(0, -360, 360) for _ in range(3)]
        self.offset = [spin(0, -1000, 1000) for _ in range(3)]
        self.center = QCheckBox("Center XY")
        self.center.setChecked(True)
        self.drop = QCheckBox("Drop onto plate")
        self.drop.setChecked(True)
        self.axis_scale = [spin(100, 1, 1000) for _ in range(3)]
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
        view_bar = QHBoxLayout()
        self.camera_view = QComboBox()
        self.camera_view.addItems(CameraView.views)
        self.camera_view.currentTextChanged.connect(self.preview.set_view)
        view_bar.addWidget(self.camera_view)
        view_bar.addWidget(button("Fit view", self.preview.fit))
        view_bar.addWidget(button("Reset view", self._reset_view))
        view_bar.addStretch()
        left.addLayout(view_bar)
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
        transforms = QGridLayout()
        for column, axis in enumerate("XYZ", 1):
            transforms.addWidget(label(axis, "subtle"), 0, column)
            transforms.setColumnStretch(column, 1)
        for row, (title, fields) in enumerate((("Rotate (°)", self.rotation), ("Offset (mm)", self.offset),
                                               ("Axis scale (%)", self.axis_scale)), 1):
            transforms.addWidget(label(title), row, 0)
            for column, field in enumerate(fields, 1):
                field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                transforms.addWidget(field, row, column)
        form.addRow(transforms)
        placement = QHBoxLayout()
        placement.addWidget(self.center)
        placement.addWidget(self.drop)
        form.addRow(placement)
        form.addRow(button("Reset model transforms", self._reset_transform))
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
        for field in (self.scale, *self.axis_scale, *self.rotation, *self.offset):
            field.valueChanged.connect(self._transform_changed)
        self.center.toggled.connect(self._transform_changed)
        self.drop.toggled.connect(self._transform_changed)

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
        self.preview.set_plate(data[1] if data else 0)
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
        self._transform_changed()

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
        self.load_revision += 1
        revision = self.load_revision
        self.model = None
        self.preview.set_model(None)
        self._transform_changed()
        def ready(mesh):
            if revision != self.load_revision:
                return
            self.model, self.stem = mesh, path.stem
            self.toolpath_info = None
            self.layer_view.clear()
            self.layer_view.addItem("Model view", None)
            self.refresh_preview(fit=True)
        self.background(lambda: read_mesh(path), ready, "Loading model")

    def _transform(self):
        if not self.model:
            raise ValueError("Import a model first")
        mesh = self.model
        scale = tuple(self.scale.value() * field.value() / 10_000 for field in self.axis_scale)
        inputs = (scale, tuple(field.value() for field in self.rotation),
                  tuple(field.value() for field in self.offset), self.center.isChecked(),
                  self.drop.isChecked())
        return lambda: mesh.transformed(*inputs)

    def _reset_transform(self):
        self.scale.setValue(100)
        for field in self.axis_scale:
            field.setValue(100)
        for field in (*self.rotation, *self.offset):
            field.setValue(0)
        self.center.setChecked(True)
        self.drop.setChecked(True)

    def _transform_changed(self):
        self.preview_revision += 1
        self.toolpath_info = None
        self.layer_view.clear()
        self.layer_view.addItem("Model view", None)
        if self.model:
            self.refresh_timer.start(120)

    def _reset_view(self):
        self.camera_view.setCurrentText("Isometric")
        self.preview.set_view("Isometric")

    def refresh_preview(self, checked=False, *, fit=False):
        if not self.model:
            return
        self.refresh_timer.stop()
        self.preview_revision += 1
        revision = self.preview_revision
        transform = self._transform()
        bed = self.printer.currentData()
        def calculate():
            mesh = transform()
            result = ""
            warning = False
            if bed and bed[1] and bed[2]:
                try:
                    mesh.validate(bed[1], bed[2])
                    result = "Fits selected build volume"
                except ValueError as error:
                    result = str(error)
                    warning = True
            return ModelScene.from_mesh(mesh), mesh.dimensions, result, warning
        def ready(data):
            if revision != self.preview_revision:
                return
            scene, size, result, warning = data
            self.preview.set_model(scene, warning, fit=fit)
            self.layer_view.setCurrentIndex(0)
            self.preview.set_toolpath(())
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
        self.preview.set_toolpath(self.toolpath_info.layers.get(layer, ()) if self.toolpath_info else ())
