"""Qt model preparation and offline slicing workspace."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QScrollArea, QSizePolicy, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from .cura_profiles import automatic_cura_profile
from .mesh import read_mesh, staged_name, write_stl
from .model_profiles import PreparedModel, model_digest
from .model_scene import CameraView, ModelScene
from .email_ui import EmailOptIn
from .protocol import NATIVE_PROFILES, SUPPORT_MODES, SUPPORT_VARIANTS
from .slicing import SliceSettings, cura_diagnostics, run_cura
from .viewport import Preview
from .widgets import button, duration, label


def spin(value, low, high, step=1.0):
    field = QDoubleSpinBox()
    field.setRange(low, high)
    field.setValue(value)
    field.setSingleStep(step)
    return field


class Preparation(QWidget):
    def __init__(self, jobs_dir, background, queue, notify, commission, legacy_stock=None):
        super().__init__()
        self.setAcceptDrops(True)
        self.jobs_dir = jobs_dir
        self.background = background
        self.queue = queue
        self.notify = notify
        self.commission = commission
        self.legacy_stock = legacy_stock
        self.cura_target = None
        self.model = None
        self.stem = ""
        self.toolpath_info = None
        self.toolpath_revision = 0
        self.slice_cancel = None
        self.load_revision = 0
        self.preview_revision = 0
        self.preview_active = False
        self.preview_requested = None
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self.refresh_preview)
        self.preview = Preview()
        self.description = label("No model loaded", "subtle")
        self.description.setWordWrap(True)
        self.printer = QComboBox()
        self.profile = QComboBox()
        self.supports = QComboBox()
        self.supports.setPlaceholderText("Select support mode")
        self.printer.currentIndexChanged.connect(self._bed_changed)
        self.profile.currentIndexChanged.connect(self._refresh_supports)
        self.supports.currentIndexChanged.connect(self._profile_changed)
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
        self.hot.setValue(185)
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
        self.custom_cura = QCheckBox("Use custom Cura definitions")
        self.cura_override = QWidget()
        self.layers = QWidget()
        layer_bar = QHBoxLayout(self.layers)
        layer_bar.setContentsMargins(0, 0, 0, 0)
        layer_bar.addWidget(button("Model view", lambda: self.layer_view.setValue(0)))
        self.layer_view = QSlider(Qt.Horizontal)
        self.layer_view.valueChanged.connect(self._show_layer)
        self.layer_status = label("", "subtle")
        layer_bar.addWidget(self.layer_view, 1)
        layer_bar.addWidget(self.layer_status)
        self.layers.hide()
        self.slice_summary = label("", "subtle")
        self.slice_summary.setWordWrap(True)
        self.slice_summary.hide()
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
        left.addWidget(self.layers)
        left.addWidget(self.slice_summary)
        body.addLayout(left, 6)
        settings = QWidget()
        form = QFormLayout(settings)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow(button("Import STL or OBJ", self.open_model, "primary"))
        form.addRow(label("Onboard slicing", "heading"))
        form.addRow("Target printer", self.printer)
        form.addRow("Onboard Profile", self.profile)
        form.addRow("Supports", self.supports)
        native_note = label("The printer slices your model using its commissioned profile.", "subtle")
        native_note.setWordWrap(True)
        form.addRow(native_note)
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
        self.experimental = QWidget()
        export_form = QFormLayout(self.experimental)
        export_form.setContentsMargins(0, 8, 0, 0)
        export_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        export_form.addRow(label("Experimental offline slicing", "heading"))
        export_note = label("Export and inspect G-code locally. Polar3D compatibility is unverified.", "subtle")
        export_note.setWordWrap(True)
        export_form.addRow(export_note)
        self.cura_source = label("Select a specific commissioned printer for automatic definitions.", "subtle")
        self.cura_source.setWordWrap(True)
        export_form.addRow(self.cura_source)
        for title, field in (("Material preset", self.material), ("Layer height (mm)", self.layer),
                             ("Infill (%)", self.infill), ("Infill pattern", self.pattern),
                             ("Perimeters", self.walls), ("Extruder (°C)", self.hot),
                             ("Speed (mm/s)", self.speed), ("Adhesion", self.adhesion)):
            export_form.addRow(title, field)
        export_form.addRow(self.support)
        export_form.addRow(self.custom_cura)
        override_form = QFormLayout(self.cura_override)
        override_form.setContentsMargins(0, 0, 0, 0)
        override_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        override_form.addRow("CuraEngine command", self.cura)
        override_form.addRow("Machine definition", self.definition)
        override_form.addRow(button("Choose machine definition", lambda: self.pick_definition(self.definition)))
        override_form.addRow("Extruder definition", self.extruder)
        override_form.addRow(button("Choose extruder definition", lambda: self.pick_definition(self.extruder)))
        export_form.addRow(self.cura_override)
        self.cura_override.hide()
        export_form.addRow(button("Check CuraEngine and resources", self._check_cura))
        export_form.addRow(button("Preview and profile diagnostics", self._preview_details))
        self.export_button = button("Slice and export G-code", self.export_gcode)
        self.cancel_button = button("Cancel slicing", self._cancel_slice)
        self.cancel_button.hide()
        export_form.addRow(self.export_button)
        export_form.addRow(self.cancel_button)
        form.addRow(self.experimental)
        self.experimental.hide()
        panel = QScrollArea()
        panel.setWidgetResizable(True)
        panel.setWidget(settings)
        body.addWidget(panel, 5)
        layout.addLayout(body)
        for field in (self.scale, *self.axis_scale, *self.rotation, *self.offset):
            field.valueChanged.connect(self._transform_changed)
        self.center.toggled.connect(self._transform_changed)
        self.drop.toggled.connect(self._transform_changed)
        for control in (self.cura, self.definition, self.extruder):
            control.textChanged.connect(self._invalidate_slice)
        for control in (self.infill, self.layer, self.walls, self.hot, self.speed):
            control.valueChanged.connect(self._invalidate_slice)
        for control in (self.pattern, self.material, self.adhesion):
            control.currentIndexChanged.connect(self._invalidate_slice)
        self.support.toggled.connect(self._invalidate_slice)
        self.custom_cura.toggled.connect(self._cura_mode_changed)

    def _material(self, value):
        if value == "PETG example":
            self.hot.setValue(225)
            self.speed.setValue(35)
        elif value == "PLA example":
            self.hot.setValue(185)
            self.speed.setValue(40)

    def set_printers(self, choices):
        selected = self.printer.currentData()
        current = [(self.printer.itemText(index), self.printer.itemData(index))
                   for index in range(self.printer.count())]
        approved = tuple(profile for _, data in choices for profile in data[4])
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
        previous = self.profile.currentText()
        names = {profile.name for profile in data[4]} if data else set()
        approved = tuple(name for name in NATIVE_PROFILES if name in names)
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItems(approved)
        if previous in approved:
            self.profile.setCurrentText(previous)
        elif data and data[3] in approved:
            self.profile.setCurrentText(data[3])
        self.profile.blockSignals(False)
        needs_commissioning = bool(data and data[0] and (not approved or not data[1] or not data[2]))
        self.commission_note.setVisible(needs_commissioning)
        self.commission_button.setVisible(needs_commissioning)
        self._refresh_supports()

    def _refresh_supports(self):
        data = self.printer.currentData()
        available = {profile.name for profile in data[4]} if data else set()
        previous = self.supports.currentText() if self.supports.count() else "None"
        base = self.profile.currentText()
        self.supports.blockSignals(True)
        self.supports.clear()
        for mode, suffix in SUPPORT_MODES.items():
            if base + suffix in available:
                self.supports.addItem(mode, base + suffix)
        self.supports.setCurrentIndex(self.supports.findText(previous))
        self.supports.setEnabled(bool(self.supports.count()))
        self.supports.blockSignals(False)
        self._profile_changed()

    def _selected_profiles(self):
        data = self.printer.currentData()
        chosen = self.supports.currentData()
        return tuple(profile for profile in data[4] if profile.name == chosen) if data else ()

    def _profile_changed(self):
        data = self.printer.currentData()
        choices = self._selected_profiles()
        representative = max(choices, key=lambda profile: (profile.diameter, profile.height), default=None)
        self.preview.set_plate(representative.diameter if representative else data[1] if data else 0)
        automatic = choices[0] if data and data[0] and choices else None
        if automatic != self.cura_target:
            self.cura_target = automatic
            if automatic and not self.custom_cura.isChecked():
                if automatic.firmware != "1.4.01":
                    self.layer.setValue(automatic_cura_profile(automatic).layer)
                self.support.setChecked(bool(automatic.support_digest))
        self._cura_mode_changed(self.custom_cura.isChecked())
        self._transform_changed()

    def _cura_mode_changed(self, custom):
        self.cura_override.setVisible(custom)
        target = self.cura_target
        if custom:
            status = "Using the custom definitions below."
        elif target:
            status = (f"Automatic definitions · {target.firmware} · "
                      f"⌀{target.diameter:g} × {target.height:g} mm")
            if target.firmware == "1.4.01":
                status += " · Reads stock settings from the printer"
        else:
            status = "Select a specific commissioned printer for automatic definitions."
        self.cura_source.setText(status)
        self._invalidate_slice()

    def set_maintenance(self, enabled):
        self.experimental.setVisible(enabled)
        if not enabled:
            self._invalidate_slice()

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
            self.refresh_preview(fit=True)
        self.background(lambda: read_mesh(path), ready, "Loading model")

    def _transform_inputs(self):
        scale = tuple(self.scale.value() * field.value() / 10_000 for field in self.axis_scale)
        return (scale, tuple(field.value() for field in self.rotation),
                tuple(field.value() for field in self.offset), self.center.isChecked(), self.drop.isChecked())

    def _transform(self):
        mesh, inputs = self.model, self._transform_inputs()
        if mesh is None:
            raise ValueError("Import a model first")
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
        self._invalidate_slice()
        if self.model:
            self.refresh_timer.start(120)

    def _reset_view(self):
        self.camera_view.setCurrentText("Isometric")
        self.preview.set_view("Isometric")

    def refresh_preview(self, checked=False, *, fit=False):
        if not self.model:
            return
        self.refresh_timer.stop()
        if self.preview_active:
            self.preview_requested = fit or bool(self.preview_requested)
            return
        self.preview_active = True
        self.preview_revision += 1
        revision = self.preview_revision
        transform = self._transform()
        choices = self._selected_profiles()
        bed = self.printer.currentData()
        def calculate_scene():
            mesh = transform()
            result = ""
            warning = False
            if choices:
                fitted, reasons = self._fit_profiles(mesh, choices)
                warning = not fitted
                result = ("Fits selected build volume" if len(choices) == 1 else
                          f"Fits {len(fitted)} of {len(choices)} approved printers") if fitted else reasons[0]
            elif bed and bed[1] and bed[2]:
                try:
                    mesh.validate(bed[1], bed[2])
                    result = "Fits selected build volume"
                except ValueError as error:
                    result = str(error)
                    warning = True
            return ModelScene.from_mesh(mesh), mesh.dimensions, result, warning
        def apply_preview(data):
            if revision != self.preview_revision:
                return
            scene, size, result, warning = data
            self.preview.set_model(scene, warning, fit=fit)
            self.description.setText(f"{self.stem}  ·  {' × '.join(f'{value:.2f}' for value in size)} mm"
                                     + (f"  ·  {result}" if result else ""))
        def calculate():
            try:
                return calculate_scene(), ""
            except Exception as error:
                return None, str(error)

        def ready(reply):
            self.preview_active = False
            requested, self.preview_requested = self.preview_requested, None
            data, error = reply
            if not error:
                apply_preview(data)
            elif revision == self.preview_revision:
                self.notify(error)
            if requested is not None:
                self.refresh_preview(fit=requested)

        self.background(calculate, ready, "Updating model preview")

    def stage_model(self):
        if not self.model:
            self.notify("Import a model first")
            return
        choices = self._selected_profiles()
        if not choices:
            self.notify("Select an available support mode" if self.supports.count() else
                        "Select a printer with a commissioned onboard profile to queue this model")
            return
        try:
            recipient = self.email.recipient() if not self.email.isHidden() else None
        except ValueError as error:
            self.notify(str(error))
            self.email.address.setFocus()
            return
        model, inputs = self.model, self._transform_inputs()
        target = self.printer.currentData()[0]
        job_id = uuid4().hex
        path = self.jobs_dir / staged_name(self.stem, job_id)
        profile = choices[0].name
        def stage():
            mesh = model.transformed(*inputs)
            fitted, reasons = self._fit_profiles(mesh, choices)
            if not fitted:
                raise ValueError(reasons[0] if len(choices) == 1 else
                                 "Model does not fit any approved printer with the selected profile")
            write_stl(path, mesh)
            try:
                return PreparedModel(model_digest(path), fitted, inputs)
            except OSError:
                path.unlink(missing_ok=True)
                raise
        def ready(prepared):
            try:
                self.queue(path, target, profile, job_id, email=recipient, prepared=prepared)
            except Exception:
                path.unlink(missing_ok=True)
                raise
            self.email.reset()
        self.background(stage, ready, "Preparing onboard STL")

    @staticmethod
    def _fit_profiles(mesh, choices):
        volumes = {}
        for profile in choices:
            volume = profile.diameter, profile.height
            if volume not in volumes:
                try:
                    mesh.validate(*volume)
                except ValueError as error:
                    volumes[volume] = str(error)
                else:
                    volumes[volume] = ""
        return (tuple(profile for profile in choices if not volumes[profile.diameter, profile.height]),
                tuple(reason for reason in volumes.values() if reason))

    def pick_definition(self, field):
        name, _ = QFileDialog.getOpenFileName(self, "Choose Cura machine definition", "", "Machine definition (*.json)")
        if name:
            field.setText(name)

    def _check_cura(self):
        if not self.experimental.isHidden():
            program = self.cura.text().strip() if self.custom_cura.isChecked() else "CuraEngine"
            self.background(lambda: cura_diagnostics(program),
                            lambda result: self._diagnostics("CuraEngine diagnostics", result),
                            "Checking CuraEngine")

    def _preview_details(self):
        if self.experimental.isHidden():
            return
        scene = self.preview.scene
        profiles = self._selected_profiles()
        details = [f"Software depth rendering · Last scene frame {self.preview.frame_ms:.1f} ms"]
        if scene:
            details.append(f"{len(scene.fallback.faces):,} displayed faces · {len(scene.full.faces):,} total")
        details.extend(f"{profile.firmware} · {profile.resource} · ⌀{profile.diameter:g} × {profile.height:g} mm"
                       for profile in profiles)
        self._diagnostics("Preview and profile diagnostics", "\n".join(dict.fromkeys(details)))

    def _diagnostics(self, title, details):
        if self.experimental.isHidden():
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.PlainText)
        dialog.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dialog.setText(details)
        dialog.exec_()

    def _cancel_slice(self):
        if self.slice_cancel is not None:
            self.slice_cancel.set()
            self.cancel_button.setEnabled(False)

    def _invalidate_slice(self):
        self.toolpath_revision += 1
        self._cancel_slice()
        if self.toolpath_info is not None:
            self.toolpath_info = None
            self.layers.hide()
            self.slice_summary.hide()
            self.preview.set_toolpath(())

    def export_gcode(self):
        if self.experimental.isHidden() or self.slice_cancel is not None:
            return
        if not self.model:
            self.notify("Import a model first")
            return
        custom = self.custom_cura.isChecked()
        definition, extruder, program = "", "", "CuraEngine"
        automatic = self.cura_target
        read_legacy = None
        if custom:
            definition, extruder, program = (field.text().strip() for field in
                                            (self.definition, self.extruder, self.cura))
            if not definition or not program:
                self.notify("Choose a CuraEngine executable and machine definition first")
                return
        elif automatic is None:
            self.notify("Select a specific commissioned printer and preset for Cura preview")
            return
        elif automatic.firmware == "1.4.01":
            try:
                if self.legacy_stock is None:
                    raise ValueError("Connect the legacy printer to retrieve its stock slicing preset")
                read_legacy = self.legacy_stock(automatic)
            except ValueError as error:
                self.notify(str(error))
                return
        output, _ = QFileDialog.getSaveFileName(self, "Export offline G-code", self.stem + ".gcode", "G-code (*.gcode)")
        if not output:
            return
        output = Path(output)
        if output.suffix.lower() != ".gcode":
            output = output.with_suffix(".gcode")
        transform = self._transform()
        variant = SUPPORT_VARIANTS.get(automatic.name) if automatic and not custom else None
        settings = SliceSettings(self.layer.value(), self.infill.value(), self.pattern.currentText(),
                                 self.walls.value(), self.hot.value(), self.speed.value(),
                                 self.support.isChecked(), self.adhesion.currentText(),
                                 support_type="buildplate" if variant and not variant[1] else "everywhere")
        self._invalidate_slice()
        revision = self.toolpath_revision
        cancel = Event()
        self.slice_cancel = cancel
        self.export_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        def export():
            try:
                if cancel.is_set():
                    return None, "Slicing canceled"
                with TemporaryDirectory(prefix="pps-cura-") as directory:
                    scratch = Path(directory)
                    model = transform()
                    machine, nozzle = definition, extruder
                    if not custom:
                        profile = automatic_cura_profile(automatic, read_legacy() if read_legacy else None)
                        model = model.transformed(offset=profile.offset, center=False, drop=False)
                        model.validate(profile.diameter, profile.height)
                        machine, nozzle = profile.write_definitions(scratch)
                    if cancel.is_set():
                        return None, "Slicing canceled"
                    temporary = scratch / "model.stl"
                    write_stl(temporary, model)
                    return run_cura(program, machine, temporary, output, settings, nozzle, cancel=cancel), ""
            except Exception as error:
                return None, str(error)
        def ready(reply):
            self.slice_cancel = None
            self.cancel_button.hide()
            self.export_button.setEnabled(True)
            result, error = reply
            if error:
                self.notify(error)
                return
            if revision != self.toolpath_revision:
                return
            self.toolpath_info = result
            self.layer_view.setRange(0, len(result.layer_numbers))
            self.layer_view.setValue(1 if result.layer_numbers else 0)
            self._show_layer()
            self.layers.setVisible(bool(result.layer_numbers))
            material = f"{result.filament_mm:g} mm filament" if result.filament_mm is not None else "Filament unavailable"
            estimate = f"{duration(result.seconds)} estimated" if result.seconds is not None else "Duration unavailable"
            self.slice_summary.setText(f"{output.name} · {estimate} · {material}"
                                       + (" · Preview limited" if result.truncated else ""))
            self.slice_summary.show()
        self.background(export, ready, "Running CuraEngine")

    def _show_layer(self, *_):
        result, index = self.toolpath_info, self.layer_view.value()
        if not result or not index:
            self.preview.set_toolpath(())
            self.layer_status.setText("Model")
            return
        layer = result.layer_numbers[index - 1]
        extrusion, travel = result.layers.get(layer, ()), result.travel.get(layer, ())
        self.preview.set_toolpath(extrusion, travel)
        self.layer_status.setText(f"Layer {index} / {len(result.layer_numbers)}"
                                  + ("" if extrusion or travel else " · Preview unavailable"))
