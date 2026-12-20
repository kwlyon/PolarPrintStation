"""Read-only discovery and supervised approval for one registered printer."""

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .commissioning import (
    DEFAULT_DIAMETER, DEFAULT_HEIGHT, PROFILE_ORDER, STATION_CONTROL_LABELS,
    VERIFICATION, commissioning_identity, idle_signatures, observed_idle,
)
from .firmware import adapter_for
from .protocol import BLANK_READY, SUPPORT_FIRMWARE, SUPPORT_MODES, SUPPORT_PROFILES, SUPPORT_VARIANTS
from .widgets import ElidedLabel, button, label, temperature


class CommissionDialog(QDialog):
    def __init__(self, parent, view, saved, probe, save, occupied, *, refresh_status=None, refresh_blocker=None):
        super().__init__(parent)
        self.view = view
        self.saved = saved
        self.probe = probe
        self.save = save
        self.occupied = occupied
        self.refresh_blocker = refresh_blocker
        self.identity = None
        self.evidence_unit = None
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
        self.heading = ElidedLabel("", "heading")
        layout.addWidget(self.heading)
        self.identity_text = label("", "subtle")
        self.identity_text.setWordWrap(True)
        layout.addWidget(self.identity_text)
        self.telemetry_text = label("")
        self.telemetry_text.setWordWrap(True)
        layout.addWidget(self.telemetry_text)
        self.status_refresh = button("Refresh printer status", refresh_status) if refresh_status else None
        if self.status_refresh:
            layout.addWidget(self.status_refresh)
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
        profile_fields = QWidget()
        grid = QGridLayout(profile_fields)
        ordered = [base + suffix for base in PROFILE_ORDER for suffix in SUPPORT_MODES.values()]
        for index, name in enumerate(ordered):
            text = name
            if name in SUPPORT_VARIANTS:
                base, everywhere = SUPPORT_VARIANTS[name]
                text = f"{base} — " + ("Everywhere" if everywhere else "Build Plate Only")
            approval = QCheckBox(text)
            state = ElidedLabel("Awaiting discovery", "subtle")
            view_button = button("Review file", lambda _, title=name: self._review(title))
            self.profile_boxes[name], self.profile_labels[name], self.profile_view[name] = approval, state, view_button
            grid.addWidget(approval, index, 0)
            grid.addWidget(state, index, 1)
            grid.addWidget(view_button, index, 2)
        profile_scroll = QScrollArea()
        profile_scroll.setWidgetResizable(True)
        profile_scroll.setWidget(profile_fields)
        profile_layout.addWidget(profile_scroll, 1)
        self.profile_text = QPlainTextEdit()
        self.profile_text.setReadOnly(True)
        self.profile_text.setPlaceholderText("Choose Review file to inspect a retrieved profile.")
        profile_layout.addWidget(self.profile_text, 1)
        tabs.addTab(profiles_page, "Onboard profiles")

        limits_page = QWidget()
        limits = QFormLayout(limits_page)
        self.diameter = self._measurement(1000, " mm")
        self.height = self._measurement(1000, " mm")
        limits.addRow("Printable diameter", self.diameter)
        limits.addRow("Printable height", self.height)
        self.complete_code = QSpinBox()
        self.complete_code.setRange(-1, 9999)
        self.complete_code.setSpecialValueText("Unset")
        self.complete_progress = QLineEdit()
        self.complete_progress.setPlaceholderText("Observed terminal progress")
        limits.addRow("Completion status code (optional)", self.complete_code)
        limits.addRow("Completion progress", self.complete_progress)
        self.complete_progress.textChanged.connect(lambda: self.checks["completion"].setChecked(False))
        self.complete_code.valueChanged.connect(lambda: self.checks["completion"].setChecked(False))
        dimensions_note = label("Confirm the proposed 190 x 140 mm print envelope at the printer.", "subtle")
        dimensions_note.setWordWrap(True)
        limits.addRow(dimensions_note)
        tabs.addTab(limits_page, "Printable limits")

        controls_page = QWidget()
        control_layout = QGridLayout(controls_page)
        self.control_boxes = {}
        for index, (control, title) in enumerate(STATION_CONTROL_LABELS.items()):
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
        for name, box in self.profile_boxes.items():
            check = "support_print" if name in SUPPORT_PROFILES else "native_print"
            box.toggled.connect(lambda _, key=check: self.checks[key].setChecked(False))
        for field in (self.diameter, self.height):
            field.valueChanged.connect(lambda: self.checks["dimensions"].setChecked(False))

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
            box.setChecked(bool(record and name in record.approved_profiles))
        adapter = adapter_for(record.firmware, simulated=True) if record else adapter_for("")
        for control, box in self.control_boxes.items():
            box.setChecked(bool(record and record.allows(control) and control in adapter.controls
                                and (control not in adapter.new_approvals or record.control_protocol == record.firmware)))
        for field, value in (
                (self.diameter, (record.diameter if record else None) or DEFAULT_DIAMETER),
                (self.height, (record.height if record else None) or DEFAULT_HEIGHT)):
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
            self.checks["idle"].setChecked(False)
            if identity and self.evidence_unit != (*identity[1:], view.printer.address):
                self.evidence_unit = (*identity[1:], view.printer.address)
                self.available = {}
                self.errors = {}
                self.pending = self.finished_probe = False
                self.profile_text.clear()
                self._load(record)
                self._retrieve()

        self.heading.setText(view.printer.name if view else "Printer unavailable")
        if view:
            self.identity_text.setText(
                f"{view.printer.address}  ·  Serial {view.serial or view.printer.serial or 'pending'}  ·  "
                f"Firmware {view.firmware or (record.firmware if record else 'pending')}  ·  "
                f"MAC {view.mac or 'unavailable'}" + ("  ·  Simulation" if view.simulated else ""))
        telemetry = view.telemetry if view and view.fresh() else None
        actual = temperature(view.actual_temperature()) if view else "—"
        if telemetry:
            active_file = "unknown" if telemetry.file is None else telemetry.file or "none"
            self.telemetry_text.setText(
                f"Status {telemetry.code} · Progress {telemetry.raw.get('progress')!r} · "
                f"Active file {active_file} · Extruder {actual}")
        else:
            self.telemetry_text.setText(f"Waiting for fresh job status. Extruder {actual}")
        adapter = view.adapter if view and view.firmware else adapter_for(record.firmware if record else "", simulated=True)
        self.checks["support_print"].setVisible(bool(view and view.firmware == SUPPORT_FIRMWARE))
        for control, box in self.control_boxes.items():
            supported = control in adapter.controls
            box.setEnabled(bool(identity and supported))
            box.setText(STATION_CONTROL_LABELS[control] + (" (unsupported)" if not supported else ""))
        if self.status_refresh:
            refresh = bool(view and view.adapter.reconnect_status)
            self.status_refresh.setVisible(refresh)
            reason = self.refresh_blocker() if refresh and self.refresh_blocker else ""
            self.status_refresh.setEnabled(refresh and not reason)
            self.status_refresh.setToolTip(reason or "Reconnect and wait for a new job-status packet")

        ready = observed_idle(view, record)
        if ready != self.ready:
            self.ready = ready
            self.checks["idle"].setChecked(False)
        self.refresh_button.setEnabled(bool(identity and not self.pending))
        for name, box in self.profile_boxes.items():
            saved = bool(record and name in record.approved_profiles)
            retrieved = name in self.available
            if name in SUPPORT_PROFILES:
                visible = bool(view and view.firmware == SUPPORT_FIRMWARE)
                for widget in (box, self.profile_labels[name], self.profile_view[name]):
                    widget.setVisible(visible)
            box.setEnabled(retrieved or (saved and (name not in SUPPORT_PROFILES or box.isChecked())))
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
        if view and view.firmware and not adapter.supported:
            status = "Unsupported firmware. Diagnostic access only."
        elif not identity:
            status = ("Printer identity conflicts with the registry." if view and view.identity_conflict
                      else "Connect the printer to verify its identity before saving.")
        elif reserved:
            status = f"Resolve the reserved job {reserved.filename!r} before changing commissioning."
        elif not ready:
            reasons = []
            if not telemetry:
                reasons.append("Fresh job status is required.")
                if adapter.reconnect_status:
                    reasons.append("Verify the printer is physically idle and use Refresh printer status.")
            else:
                if not telemetry.active_file_clear:
                    reasons.append("The controller must explicitly report an empty active file.")
                if telemetry.ready_signature not in idle_signatures(view, record):
                    reasons.append("The reported status and progress are not a recognized idle signature.")
                if view.print_disabled is True:
                    reasons.append("Native firmware has disabled print start.")
                elif view.print_disabled is None and telemetry.ready_signature == BLANK_READY:
                    reasons.append("Waiting for the firmware to enable print start on this connection.")
            status = " ".join(reasons) or "Wait for a verified idle controller state."
        elif self.pending:
            status = "Retrieving onboard profiles."
        elif not self.available and not (record and record.profiles):
            status = "No usable onboard profile was retrieved. Check the profile results before saving."
        else:
            status = f"Detected ready signature [{ready[0]}, {ready[1]!r}]. Complete supervised verification before saving."
        self.status.setText(status)
        self.save_button.setEnabled(bool(identity and ready and self.finished_probe and not reserved
                                         and (self.available or record and record.profiles)))

    def _retrieve(self):
        unit = self.evidence_unit
        if self.identity is None or self.pending:
            return
        self.pending = True
        self.finished_probe = False
        self.save_button.setEnabled(False)
        self.checks["native_print"].setChecked(False)
        self.checks["support_print"].setChecked(False)

        def discovered(profiles, errors):
            if self.closed or self.evidence_unit != unit:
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
        code, progress = self.complete_code.value(), self.complete_progress.text().strip()
        checked = {key for key, box in self.checks.items() if box.isChecked()}
        draft = {
            "ready": self.ready,
            "complete": [code, progress] if code >= 0 or progress else None,
            "diameter_mm": self.diameter.value() or None,
            "height_mm": self.height.value() or None,
            "max_temperature_c": record.max_temperature if record else None,
            "profiles": [name for name in PROFILE_ORDER if self.profile_boxes[name].isChecked()],
            "requested_support_profiles": [name for name in SUPPORT_PROFILES
                                           if self.profile_boxes[name].isChecked()],
            "controls": sorted(key for key, box in self.control_boxes.items()
                               if box.isEnabled() and box.isChecked()),
        }
        try:
            self.save(self.identity, self.available, draft, checked)
        except (KeyError, OSError, RuntimeError, ValueError) as error:
            QMessageBox.warning(self, "Commission Printer", str(error))
        else:
            self.accept()
