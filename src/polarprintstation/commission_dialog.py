"""Read-only discovery and supervised approval for one registered printer."""

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .commissioning import (
    CONTROL_LABELS, DEFAULT_DIAMETER, DEFAULT_HEIGHT, LEGACY_GROUPS, PROFILE_ORDER,
    VERIFICATION, commissioning_identity, observed_idle,
)
from .widgets import button, label


class CommissionDialog(QDialog):
    def __init__(self, parent, view, saved, probe, save, occupied):
        super().__init__(parent)
        self.view = view
        self.saved = saved
        self.probe = probe
        self.save = save
        self.occupied = occupied
        self.identity = None
        self.loaded_record = object()
        self.ready = None
        self.available = {}
        self.errors = {}
        self.pending = False
        self.finished_probe = False
        self.closed = False
        self.setWindowTitle("Commission Printer")
        self.resize(760, 655)
        layout = QVBoxLayout(self)
        self.heading = label("", "heading")
        layout.addWidget(self.heading)
        self.identity_text = label("", "subtle")
        self.identity_text.setWordWrap(True)
        layout.addWidget(self.identity_text)
        self.telemetry_text = label("")
        self.telemetry_text.setWordWrap(True)
        layout.addWidget(self.telemetry_text)
        self.saved_ready = label("", "subtle")
        layout.addWidget(self.saved_ready)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        profiles_page = QWidget()
        profile_layout = QVBoxLayout(profiles_page)
        controls = QHBoxLayout()
        controls.addWidget(label("Onboard slicing profiles", "heading"), 1)
        self.refresh_button = button("Retrieve profiles", self._retrieve)
        controls.addWidget(self.refresh_button)
        profile_layout.addLayout(controls)
        self.profile_boxes = {}
        self.profile_labels = {}
        self.profile_view = {}
        grid = QGridLayout()
        for index, name in enumerate(PROFILE_ORDER):
            approval = QCheckBox(name)
            state = label("Awaiting discovery", "subtle")
            view_button = button("Review file", lambda _, title=name: self._review(title))
            self.profile_boxes[name], self.profile_labels[name], self.profile_view[name] = approval, state, view_button
            grid.addWidget(approval, index, 0)
            grid.addWidget(state, index, 1)
            grid.addWidget(view_button, index, 2)
        profile_layout.addLayout(grid)
        self.profile_text = QPlainTextEdit()
        self.profile_text.setReadOnly(True)
        self.profile_text.setPlaceholderText("Choose Review file to inspect a retrieved profile.")
        profile_layout.addWidget(self.profile_text, 1)
        tabs.addTab(profiles_page, "Onboard profiles")

        limits_page = QWidget()
        limits = QFormLayout(limits_page)
        self.diameter = self._measurement(1000, " mm")
        self.height = self._measurement(1000, " mm")
        self.temperature = self._measurement(500, " °C")
        limits.addRow("Printable diameter", self.diameter)
        limits.addRow("Printable height", self.height)
        limits.addRow("Approved heater ceiling", self.temperature)
        self.complete_code = QSpinBox()
        self.complete_code.setRange(-1, 9999)
        self.complete_code.setSpecialValueText("Unset")
        self.complete_progress = QLineEdit()
        self.complete_progress.setPlaceholderText("Observed terminal progress")
        limits.addRow("Completion status code (optional)", self.complete_code)
        limits.addRow("Completion progress", self.complete_progress)
        self.complete_progress.textChanged.connect(lambda: self.checks["completion"].setChecked(False))
        self.complete_code.valueChanged.connect(lambda: self.checks["completion"].setChecked(False))
        dimensions_note = label("Confirm the measured envelope before saving. Unmeasured dimensions suggest 190 × 140 mm.", "subtle")
        dimensions_note.setWordWrap(True)
        limits.addRow(dimensions_note)
        tabs.addTab(limits_page, "Printable limits")

        controls_page = QWidget()
        control_layout = QGridLayout(controls_page)
        self.control_boxes = {}
        for index, (control, title) in enumerate(CONTROL_LABELS.items()):
            box = QCheckBox(title)
            box.toggled.connect(lambda: self.checks["controls"].setChecked(False))
            self.control_boxes[control] = box
            control_layout.addWidget(box, index // 2, index % 2)
        tabs.addTab(controls_page, "Approved controls")

        verification_page = QWidget()
        verification_layout = QVBoxLayout(verification_page)
        guidance = label("Use the original printer interface for supervised checks. This dialog retrieves status and files.")
        guidance.setWordWrap(True)
        verification_layout.addWidget(guidance)
        self.checks = {}
        for key, text in VERIFICATION.items():
            check = QCheckBox(text)
            self.checks[key] = check
            verification_layout.addWidget(check)
        verification_layout.addStretch()
        tabs.addTab(verification_page, "Verification checklist")
        for box in self.profile_boxes.values():
            box.toggled.connect(lambda: self.checks["native_print"].setChecked(False))
        for field in (self.diameter, self.height):
            field.valueChanged.connect(lambda: self.checks["dimensions"].setChecked(False))
        self.temperature.valueChanged.connect(lambda: self.checks["controls"].setChecked(False))

        self.status = label("", "subtle")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        timer = QTimer(self)
        timer.timeout.connect(self.refresh)
        timer.start(350)
        self.finished.connect(lambda _: timer.stop())
        self.finished.connect(lambda _: setattr(self, "closed", True))
        self.refresh()

    @staticmethod
    def _measurement(maximum, suffix):
        field = QDoubleSpinBox()
        field.setRange(0, maximum)
        field.setDecimals(2)
        field.setSuffix(suffix)
        field.setSpecialValueText("Unset")
        return field

    def _load(self, record):
        for name, box in self.profile_boxes.items():
            box.setChecked(bool(record and name in record.profiles))
        for control, box in self.control_boxes.items():
            box.setChecked(bool(record and record.allows(control)))
        for field, value in (
                (self.diameter, (record.diameter if record else None) or DEFAULT_DIAMETER),
                (self.height, (record.height if record else None) or DEFAULT_HEIGHT),
                (self.temperature, (record.max_temperature if record else None) or 0)):
            field.setMaximum(max(field.maximum(), value))
            field.setValue(value)
        complete = record.complete if record else None
        self.complete_code.setValue(complete[0] if complete else -1)
        self.complete_progress.setText(complete[1] if complete else "")
        for check in self.checks.values():
            check.setChecked(False)

    def refresh(self):
        view = self.view()
        record = self.saved(view)
        if record != self.loaded_record:
            self.loaded_record = record
            self._load(record)
        self.saved_ready.setText(f"Saved ready signature {record.ready!r}" if record else "No saved commissioning record.")
        identity = commissioning_identity(view)
        if identity != self.identity:
            self.identity = identity
            self.available = {}
            self.errors = {}
            self.pending = self.finished_probe = False
            self.profile_text.clear()
            for check in self.checks.values():
                check.setChecked(False)
            if identity:
                self._retrieve()

        self.heading.setText(view.printer.name if view else "Printer unavailable")
        if view:
            self.identity_text.setText(
                f"{view.printer.address}  ·  Serial {view.serial or view.printer.serial or 'pending'}  ·  "
                f"Firmware {view.firmware or (record.firmware if record else 'pending')}  ·  "
                f"MAC {view.mac or 'unavailable'}" + ("  ·  Simulation" if view.simulated else ""))
        telemetry = view.telemetry if view and view.fresh() else None
        if telemetry:
            active_file = "unknown" if telemetry.file is None else telemetry.file or "none"
            self.telemetry_text.setText(
                f"Status {telemetry.code} · Progress {telemetry.raw.get('progress')!r} · "
                f"Active file {active_file} · Extruder {telemetry.current if telemetry.current is not None else 'unknown'}")
        else:
            self.telemetry_text.setText("Waiting for fresh status telemetry.")

        ready = observed_idle(view, record)
        if ready != self.ready:
            self.ready = ready
            self.checks["idle"].setChecked(False)
        self.refresh_button.setEnabled(bool(identity and not self.pending))
        for name, box in self.profile_boxes.items():
            saved = bool(record and name in record.profiles)
            retrieved = name in self.available
            box.setEnabled(retrieved or saved)
            self.profile_view[name].setEnabled(retrieved)
            if retrieved:
                note = "Retrieved from printer"
            elif self.pending:
                note = "Retrieving"
            elif name in self.errors:
                note = self.errors[name]
            else:
                note = "Awaiting discovery"
            self.profile_labels[name].setText(f"{note} · saved approval" if saved else note)

        reserved = self.occupied()
        if not identity:
            status = ("Printer identity conflicts with the registry." if view and view.identity_conflict
                      else "Connect the printer to verify its identity before saving.")
        elif reserved:
            status = f"Resolve the reserved job {reserved.filename!r} before changing commissioning."
        elif not ready:
            status = "Wait for a verified idle status with an empty active file and native print permission."
        elif self.pending:
            status = "Retrieving onboard profiles."
        else:
            status = f"Detected ready signature [{ready[0]}, {ready[1]!r}]. Complete supervised verification before saving."
        self.status.setText(status)
        self.save_button.setEnabled(bool(identity and ready and self.finished_probe and not reserved))

    def _retrieve(self):
        identity = self.identity
        if identity is None or self.pending:
            return
        self.pending = True
        self.finished_probe = False
        self.save_button.setEnabled(False)
        self.checks["native_print"].setChecked(False)

        def discovered(profiles, errors):
            if self.closed or self.identity != identity or commissioning_identity(self.view()) != identity:
                return
            self.available, self.errors = profiles, errors
            self.pending = False
            self.finished_probe = True
            self.refresh()

        self.probe(discovered)

    def _review(self, name):
        self.profile_text.setPlainText(f"{name}\n\n{self.available[name]}")

    def _save(self):
        record = self.loaded_record
        extras = (record.settings - CONTROL_LABELS.keys() - LEGACY_GROUPS.keys()) if record else set()
        code, progress = self.complete_code.value(), self.complete_progress.text().strip()
        draft = {
            "ready": self.ready,
            "complete": [code, progress] if code >= 0 or progress else None,
            "diameter_mm": self.diameter.value() or None,
            "height_mm": self.height.value() or None,
            "max_temperature_c": self.temperature.value() or None,
            "profiles": [name for name, box in self.profile_boxes.items() if box.isChecked()],
            "controls": sorted(extras | {key for key, box in self.control_boxes.items() if box.isChecked()}),
        }
        checked = {key for key, box in self.checks.items() if box.isChecked()}
        try:
            self.save(self.identity, self.available, draft, checked)
        except (KeyError, OSError, RuntimeError, ValueError) as error:
            QMessageBox.warning(self, "Commission Printer", str(error))
        else:
            self.accept()
