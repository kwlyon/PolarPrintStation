"""PolarPrintStation entry point and desktop application controller."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from ipaddress import IPv4Network
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
from sqlite3 import Error as DatabaseError
from subprocess import SubprocessError
import sys
from threading import Lock
from time import monotonic
from uuid import uuid4

from PyQt5.QtCore import QByteArray, QBuffer, QEvent, QIODevice, QLockFile, QSize, Qt, QTimer, QUrl, QObject, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QImageReader
from PyQt5.QtWidgets import (
    QApplication, QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QScrollArea, QSpacerItem, QStackedWidget, QTableWidget, QVBoxLayout, QWidget, QFileDialog,
)

from .cameras import Camera
from .build_info import build_info
from .commission_dialog import CommissionDialog
from .commissioning import (STATION_CONTROL_LABELS, commissioning_identity, read_commissioning, verified_commissioning,
                            write_commissioning)
from .desktop_launchers import migrate_temporary_launchers
from .email_ui import EmailOptIn, EmailSettingsDialog, MailDelivery
from .jobs import Dispatch
from .mail_transport import SecretFile
from .maintenance_check import BUSY_JOBS
from .maintenance_password import PASSWORD_FLAG, accepts_password, encode_password
from .mesh import read_mesh, staged_name, write_stl
from .model_profiles import checked_upload, native_profiles
from .preparation import Preparation
from .printers import Printer, PrinterWorker, Snapshot, validate_action
from .protocol import ACTIVE, SUPPORT_FIRMWARE
from .simulator import SCENARIOS, Simulator
from .storage import FINISHED, OCCUPIED, Store, TERMINAL, make_printers, printer_address
from .station_lock import station_lock
from .transport import NativeTransport, retrieve_onboard_profiles
from .updates import UpdateContext, check_update
from .widgets import Detail, PrinterCard, PrinterEditor, STYLE, button, label, render_jobs

logger = logging.getLogger(__name__)
SEEDED_DEMOS = ("demo-1", "demo-2", "demo-3")


class Bridge(QObject):
    state = pyqtSignal(object, object)
    future = pyqtSignal(object, object)
    frame = pyqtSignal(str, object, object)
    upload = pyqtSignal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self._gate = Lock()
        self._closed = False

    def send(self, name, *values):
        # Serialize shutdown against signal lookup and emission by a worker.
        with self._gate:
            if not self._closed:
                getattr(self, name).emit(*values)

    def stop(self):
        with self._gate:
            self._closed = True


def decode_jpeg(data):
    stream = QBuffer()
    stream.setData(QByteArray(data))
    stream.open(QIODevice.ReadOnly)
    reader = QImageReader(stream, b"JPEG")
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 8_000_000:
        raise ValueError("Invalid or oversized camera image")
    scaled = size.scaled(QSize(1040, 720), Qt.KeepAspectRatio)
    if scaled.width() < size.width():
        reader.setScaledSize(scaled)
    image = reader.read()
    if image.isNull():
        raise ValueError("Camera frame could not be decoded")
    return image


class Window(QMainWindow):
    def __init__(self, base, network, demo, application_lock, initial_registry=None, updates=None):
        super().__init__()
        self.demo, self.network, self.application_lock = demo, network, application_lock
        self.updates = updates
        self.store = Store(base / "station.sqlite3")
        self.store.recover()
        self.email_delivery = None if demo else MailDelivery(self.store.outbox, SecretFile(base))
        self.email_admin = SecretFile(base, "email-admin")
        if initial_registry and not demo:
            incoming = make_printers(json.loads(initial_registry.read_text(encoding="utf-8")), network)
            self.store.import_printers(incoming)
        self.commissioning_path = base / "commissioned.json"
        self.profile_records = read_commissioning(self.commissioning_path)
        self.jobs_dir = base / "models"
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="Preparation")
        self.bridge = Bridge(self)
        self.bridge.state.connect(self._snapshot, Qt.QueuedConnection)
        self.bridge.future.connect(self._future, Qt.QueuedConnection)
        self.bridge.frame.connect(self._image, Qt.QueuedConnection)
        self.bridge.upload.connect(self._upload_progress, Qt.QueuedConnection)
        self.identity_lock = Lock()
        self.identities = {}
        self.views = {}
        self.workers = {}
        self.cameras = {}
        self.images = {}
        self.retired = []
        self.cards = {}
        self.simulated = {}
        self.current = None
        self.maintenance = False
        self.closing = False
        self.job_dirty = True
        self.activity = 0
        self.last_notice = ""
        self.upload_checks = {}
        self.dispatch = Dispatch(self.store, self.views, self.issue, self.notice, self._jobs_changed)
        self.setWindowTitle("PolarPrintStation" + (" — Simulation" if demo else ""))
        self.resize(1270, 790)
        self.setMinimumSize(860, 600)
        self._layout()
        if demo and not self.store.get_flag("demo_seeded"):
            start = int(self.network.network_address)
            if self.network.num_addresses < 8:
                raise ValueError("Use a /29 or larger private subnet for the demo")
            from ipaddress import IPv4Address
            for index, name in enumerate(("Demo 01", "Demo 02", "Demo 03"), 1):
                address = str(IPv4Address(start + index))
                self.store.save_printer(Printer(f"demo-{index}", name, address, f"SIM{index:02}",
                                                "200 Center"), network)
            self.store.set_flag("demo_seeded", "1")
        records = self.store.printers()
        for record in records:
            printer_address(record.address, network)
        self._sync_printers(records)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._render)
        self.timer.start(450)
        self.email_timer = QTimer(self)
        self.email_timer.timeout.connect(self._poll_email)
        if self.email_delivery is not None:
            self.email_timer.start(2000)
        self._render()

    def _layout(self):
        root = QWidget()
        self.setCentralWidget(root)
        main = QHBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        self.navigation = QVBoxLayout(self.rail)
        self.station_name = label("PolarPrintStation", "heading")
        self.navigation.addWidget(self.station_name)
        subtitle = label("Physics Electronics Shop", "subtle")
        subtitle.setWordWrap(True)
        self.navigation.addWidget(subtitle)
        self.navigation_gap = QSpacerItem(0, 24)
        self.navigation.addItem(self.navigation_gap)
        self.nav = {}
        for index, title in enumerate(("Printers", "Model preparation", "Print queue")):
            widget = button(title, lambda checked=False, i=index: self._show(i), "nav")
            widget.setCheckable(True)
            self.navigation.addWidget(widget)
            self.nav[index] = widget
        self.navigation.addStretch()
        self.mode = button("Enter maintenance", self._toggle_mode)
        self.navigation.addWidget(self.mode)
        self.change_password = button("Change password", self._change_password)
        self.change_password.hide()
        self.navigation.addWidget(self.change_password)
        self.email_settings = button("Email Notifications", self._email_settings)
        self.email_settings.hide()
        self.navigation.addWidget(self.email_settings)
        self.update_check = button("Check for Updates", self._check_for_updates)
        self.update_check.hide()
        self.navigation.addWidget(self.update_check)
        self.navigation.addWidget(button("About", self._about))
        if self.demo:
            self.navigation.addWidget(label("Simulation active", "banner"))
        main.addWidget(self.rail)
        self.body = QVBoxLayout()
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        dashboard = QWidget()
        self.dashboard_layout = QVBoxLayout(dashboard)
        top = QHBoxLayout()
        top.addWidget(label("Printers", "title"))
        top.addStretch()
        self.manage = button("Manage printers", self._manage, "primary")
        self.manage.hide()
        top.addWidget(self.manage)
        top.addWidget(button("Show queue", lambda: self._show(2)))
        self.dashboard_layout.addLayout(top)
        self.overview = label("", "subtle")
        self.dashboard_layout.addWidget(self.overview)
        self.dashboard_scroll = QScrollArea()
        self.dashboard_scroll.setWidgetResizable(True)
        container = QWidget()
        self.grid = QGridLayout(container)
        self.grid.setAlignment(Qt.AlignTop)
        self.dashboard_scroll.setWidget(container)
        self.dashboard_layout.addWidget(self.dashboard_scroll, 1)
        self.dashboard_reflow = QTimer(self)
        self.dashboard_reflow.setSingleShot(True)
        self.dashboard_reflow.timeout.connect(self._fit_dashboard)
        self.dashboard_scroll.viewport().installEventFilter(self)
        self.dashboard_columns = 0
        self.stack.addWidget(dashboard)
        self.prep = Preparation(self.jobs_dir, self.background, self._add_staged, self.notice,
                                self._commission_printer, self._legacy_cura_stock)
        self.stack.addWidget(self.prep)
        queue = QWidget()
        queue_layout = QVBoxLayout(queue)
        queue_layout.addWidget(label("Print queue", "title"))
        self.queue_caption = label("The operator confirms a clear build plate before each start.", "subtle")
        queue_layout.addWidget(self.queue_caption)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(("Model", "Printer", "Profile", "Status",
                                              "Estimate", "Filament¹", "Details", "Added (UTC)"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.currentItemChanged.connect(self._queue_control_states)
        self.table.itemSelectionChanged.connect(self._queue_control_states)
        queue_layout.addWidget(self.table)
        self.queue_controls = QGridLayout()
        self.queue_buttons = {}
        for title, callback, style in (
                ("Confirm plate & start", self._start_job, "primary"),
                ("Move up", lambda: self._move(-1), None),
                ("Move down", lambda: self._move(1), None),
                ("Cancel pending", self._cancel_job, None),
                ("Retry", self._retry, None),
                ("Reconcile", self._reconcile, None)):
            control = button(title, callback, style)
            self.queue_buttons[title] = control
        self.queue_commission = button("Commission Printer", self._commission_queue_printer)
        self.queue_commission.hide()
        queue_layout.addLayout(self.queue_controls)
        removal = QHBoxLayout()
        self.delete_selected = button("Delete Permanently", self._delete_queue_jobs, "stop")
        self.delete_finished = button("Clear Finished Jobs", lambda: self._delete_queue_jobs(finished=True))
        self.force_start = button("Print Anyway", lambda: self._start_job(force=True))
        self.force_start.setToolTip("Use only when the printer reports an unrecognized idle label and the build plate is clear.")
        for control in (self.delete_selected, self.delete_finished, self.force_start):
            control.hide()
            removal.addWidget(control)
        removal.addStretch()
        queue_layout.addLayout(removal)
        self.start_reasons = QPlainTextEdit()
        self.start_reasons.setReadOnly(True)
        self.start_reasons.setAccessibleName("Print start requirements")
        self.start_reasons.setMaximumHeight(108)
        queue_layout.addWidget(self.start_reasons)
        queue_layout.addWidget(label("¹ Filament uses the value reported by the printer.", "subtle"))
        self.stack.addWidget(queue)
        detail_page = QWidget()
        detail_layout = QVBoxLayout(detail_page)
        bar = QHBoxLayout()
        bar.addWidget(button("Back to printers", lambda: self._show(0)))
        bar.addStretch()
        self.demo_controls = button("Simulation controls", self._scenario)
        bar.addWidget(self.demo_controls)
        self.demo_controls.setVisible(self.demo)
        detail_layout.addLayout(bar)
        self.detail = Detail()
        self.detail.request.connect(self._detail_request)
        detail_layout.addWidget(self.detail, 1)
        self.stack.addWidget(detail_page)
        footer = QHBoxLayout()
        self.footer = label("Ready", "subtle")
        self.footer.setWordWrap(True)
        footer.addWidget(self.footer, 1)
        self.upload_bar = QProgressBar()
        self.upload_bar.setFixedWidth(150)
        self.upload_bar.hide()
        footer.addWidget(self.upload_bar)
        self.body.addLayout(footer)
        main.addLayout(self.body, 1)
        self.compact_window = None
        self._fit_window()
        self._show(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "compact_window"):
            self._fit_window()

    def _fit_window(self):
        compact = self.width() < 1120
        if compact == self.compact_window:
            return
        self.compact_window = compact
        self.rail.setFixedWidth(172 if compact else 192)
        self.navigation.setContentsMargins(*((7, 14, 7, 12) if compact else (14, 22, 14, 18)))
        self.navigation_gap.changeSize(0, 12 if compact else 24)
        self.navigation.invalidate()
        self.station_name.setStyleSheet("font-size: 17px;" if compact else "")
        self.body.setContentsMargins(*((8, 8, 8, 8) if compact else (19, 16, 19, 12)))
        margin = 4 if compact else 9
        self.dashboard_layout.setContentsMargins(margin, margin, margin, margin)
        self.dashboard_layout.setSpacing(4 if compact else -1)
        columns = 4 if compact else len(self.queue_buttons) + 1
        for index, control in enumerate((*self.queue_buttons.values(), self.queue_commission)):
            self.queue_controls.removeWidget(control)
            self.queue_controls.addWidget(control, index // columns, index % columns)
        self.queue_controls.setAlignment(Qt.AlignLeft)
        self._mode_label()

    def _mode_label(self):
        self.mode.setText(("Student mode" if self.compact_window else "Return to student mode")
                          if self.maintenance else "Enter maintenance")

    def eventFilter(self, watched, event):
        if not self.closing and event.type() == QEvent.Resize and watched is self.dashboard_scroll.viewport():
            self.dashboard_reflow.start(0)
        return super().eventFilter(watched, event)

    def _fit_dashboard(self):
        if not self.cards:
            return
        # Use the viewport before scrollbars so an overflow bar cannot change the column count.
        space = self.dashboard_scroll.maximumViewportSize()
        compact = space.width() < 924 or space.height() < 670
        gap = 6 if compact else 12
        columns = min(3, len(self.cards), max(1, (space.width() + gap) // (300 + gap)))
        if columns != self.dashboard_columns:
            self.dashboard_columns = columns
            for index, card in enumerate(self.cards.values()):
                self.grid.removeWidget(card)
                self.grid.addWidget(card, index // columns, index % columns)
        self.grid.setContentsMargins(0, 2 if compact else 4, 0, 2)
        self.grid.setSpacing(gap)
        for card in self.cards.values():
            card.set_compact(compact)
        chrome = max(card.sizeHint().height() - card.feed.minimumHeight() for card in self.cards.values())
        rows = min(2, (len(self.cards) + columns - 1) // columns)
        margins = self.grid.contentsMargins()
        # Leave room for Qt style metrics and layout rounding across desktop environments.
        vertical_headroom = 16
        available_height = space.height() - margins.top() - margins.bottom() - vertical_headroom
        card_height = (available_height - (rows - 1) * gap) // rows
        card_width = (space.width() - (columns - 1) * gap) // columns
        preview_height = max(64, min(120, card_height - chrome, card_width * 3 // 8))
        for card in self.cards.values():
            card.feed.setFixedHeight(preview_height)

    def _show(self, index):
        if index == 1:
            self._refresh_preparation_printers()
        else:
            self.prep.email.reset()
        self.stack.setCurrentIndex(index)
        for i, widget in self.nav.items():
            widget.setChecked(i == (0 if index == 3 else index))
        if index == 2:
            self._jobs_changed()
        self._render_detail()

    def _open_printer(self, key):
        if key in self.views:
            if self.current != key:
                self.detail.file_names = ()
                self.detail.files.clear()
            self.current = key
            self._show(3)

    def notice(self, message):
        self.last_notice = str(message)[:1300]
        logger.info("%s", self.last_notice.replace("\n", " "))
        self.footer.setText(self.last_notice)

    def _upload_progress(self, percent):
        if self.closing:
            return
        self.upload_bar.show()
        self.upload_bar.setValue(percent)

    def _future(self, future, callback):
        if not self.closing:
            callback(future)

    def _relay_future(self, future, callback):
        self.bridge.send("future", future, callback)

    def background(self, operation, success, description):
        self.activity += 1
        self.notice(description + "…")
        future = self.pool.submit(operation)
        def done(result):
            self.activity -= 1
            try:
                value = result.result()
                self.notice(description + " finished")
                success(value)
            except Exception as error:
                self.notice(str(error))
        future.add_done_callback(lambda value: self._relay_future(value, done))

    def issue(self, key, action, data=None, maintenance=False, result=None):
        if (action not in {"start", "stop", "pause", "resume", "cold_pause", "filament", "upload",
                           "refresh", "identify", "refresh_status", "scenario", "demo_clear",
                           "force_upload", "force_start"}
                or action in {"filament", "refresh_status", "force_upload", "force_start"}
                and not (maintenance and self.maintenance)):
            error = RuntimeError("This operation is unavailable in the station.")
            if result:
                result(error)
            else:
                self.notice(str(error))
            return
        worker = self.workers.get(key)
        if worker is None:
            if result:
                result(RuntimeError("Printer no longer configured"))
            return
        explicit_upload = action in {"upload", "force_upload"}
        if explicit_upload:
            payload, override = data if action == "force_upload" else (data, None)
            path, progress = payload
            def emit_progress(percent):
                self.bridge.send("upload", percent)
                progress(percent)
            data = ((path, emit_progress), override) if action == "force_upload" else (path, emit_progress)
        future = worker.submit(action, data, maintenance)
        def done(value):
            if explicit_upload:
                self.upload_bar.hide()
            error = None
            try:
                value.result()
            except Exception as failure:
                error = failure
            if result:
                result(error)
            elif error:
                self.notice(str(error))
            else:
                message = ("Request sent. Check printer telemetry and diagnostics."
                           if action not in {"refresh", "identify", "scenario", "demo_clear"} else "Printer view updated")
                self.notice(message)
        future.add_done_callback(lambda value: self._relay_future(value, done))

    def _serial_conflict(self, key, serial):
        with self.identity_lock:
            return any(other != key and serial.casefold() == value
                       for other, value in self.identities.items())

    def _sync_printers(self, records):
        keys = {record.id for record in records}
        for key in self.views.keys() - keys:
            self._retire_printer(key)
            del self.views[key]
            self.simulated.pop(key, None)
        with self.identity_lock:
            self.identities = {record.id: record.serial.casefold() for record in records if record.serial}
        for record in records:
            previous = self.views.get(record.id)
            if previous and (record.address, record.enabled, record.serial) == (
                    previous.printer.address, previous.printer.enabled, previous.printer.serial):
                self.views[record.id] = replace(previous, printer=record)
                self._sync_camera(record.id)
                continue
            self._retire_printer(record.id)
            self.views[record.id] = Snapshot(record, simulated=self.demo)
            if record.enabled:
                token = object()
                if self.demo:
                    progress = "Demo ready" if record.id in SEEDED_DEMOS else "Idle"
                    simulation = self.simulated.setdefault(
                        record.id, Simulator(record.serial or ("SIM" + record.id[:6]), idle_progress=progress))
                    factory = lambda sim=simulation: sim
                else:
                    factory = lambda address=record.address: NativeTransport(address)
                worker = PrinterWorker(record, factory, lambda view, t=token: self.bridge.send("state", t, view),
                                       self.profile_records, self._serial_conflict, self.demo,
                                       demo_default=record.id in SEEDED_DEMOS)
                worker.generation_token = token
                self.workers[record.id] = worker
                worker.start()
        for card in self.cards.values():
            self.grid.removeWidget(card)
            card.deleteLater()
        self.cards.clear()
        for record in records:
            widget = PrinterCard(record, self._open_printer)
            self.cards[record.id] = widget
        self.dashboard_columns = 0
        self._fit_dashboard()
        if self.current not in self.views:
            self.current = None
            if self.stack.currentIndex() == 3:
                self._show(0)
        self._jobs_changed()

    def _retire_printer(self, key):
        self._retire_camera(key)
        worker = self.workers.pop(key, None)
        if worker:
            worker.stop.set()
            self.retired.append(worker.thread)

    def _retire_camera(self, key):
        entry = self.cameras.pop(key, None)
        if entry:
            entry[1].stop.set()
            self.retired.append(entry[1].thread)
        self.images.pop(key, None)

    def _snapshot(self, token, snapshot):
        key = snapshot.printer.id
        worker = self.workers.get(key)
        if self.closing or not worker or worker.generation_token is not token:
            return
        record = self.views[key].printer
        if (not record.serial and snapshot.serial and not snapshot.identity_conflict
                and not self.store.occupied(key)):
            record = replace(record, serial=snapshot.serial)
            try:
                self.store.save_printer(record, self.network)
            except ValueError:
                record = self.views[key].printer
                snapshot = replace(snapshot, identity_conflict=True, commissioning=None)
            else:
                with self.identity_lock:
                    self.identities[key] = record.serial.casefold()
        previous = self.views[key]
        self.views[key] = replace(snapshot, printer=record)
        if (snapshot.status_at != previous.status_at or snapshot.telemetry is not previous.telemetry
                or snapshot.print_disabled != previous.print_disabled or snapshot.print_reenabled != previous.print_reenabled
                or snapshot.session is not previous.session):
            self.dispatch.observe(self.views[key])
        self._sync_camera(key)

    def _sync_camera(self, key):
        view = self.views[key]
        want = (not self.demo and view.online and view.printer.camera and view.adapter.camera
                and not view.identity_conflict and (not view.adapter.camera_toggle or view.camera_on is not False))
        if not want:
            self._retire_camera(key)
        elif key not in self.cameras:
            token = object()
            def received(data):
                self.bridge.send("frame", key, token, decode_jpeg(data))
            camera = Camera(view.printer.address, received,
                            lambda reason: self.bridge.send("frame", key, token, reason),
                            snapshot_fallback=view.adapter.camera_snapshot)
            self.cameras[key] = token, camera
            camera.start()

    def _image(self, key, token, data):
        entry = self.cameras.get(key)
        if entry and entry[0] is token and not self.closing:
            self.images[key] = data

    def _feed(self, view):
        if not view.printer.camera:
            return None, "Camera preview disabled"
        if self.demo:
            return None, ("Simulated camera unavailable" if view.scenario == "Camera unavailable"
                          or view.camera_on is False else "Simulated printer · no live camera")
        if view.firmware and not view.adapter.camera:
            return None, "Camera unsupported on this firmware"
        if not view.online or (view.adapter.camera_toggle and view.camera_on is False):
            return None, "Camera offline"
        image = self.images.get(view.printer.id)
        return (None, f"Camera unavailable · {image}") if isinstance(image, str) else (image, "Waiting for camera")

    def _refresh_preparation_printers(self):
        email_enabled = self._email_enabled()
        self.prep.email.setVisible(email_enabled)
        if not email_enabled:
            self.prep.email.reset()
        self.prep.set_printers([
            (view.printer.name, (view.printer.id,
                                 (view.commissioning.diameter or 0) if view.commissioning else 0,
                                 (view.commissioning.height or 0) if view.commissioning else 0,
                                 view.printer.profile,
                                 native_profiles(view)))
            for view in self.views.values() if view.printer.enabled])

    def _legacy_cura_stock(self, profile):
        view = self.views.get(profile.printer)
        if not view or not view.online or profile not in native_profiles(view):
            raise ValueError("Connect the commissioned legacy printer to retrieve its stock slicing preset")
        transport = NativeTransport(view.printer.address)
        return lambda: transport.read_onboard_config(profile.name)

    def _render(self):
        if self.closing:
            return
        self.retired = [thread for thread in self.retired if thread.is_alive()]
        for view in list(self.views.values()):
            self.dispatch.observe(view)
        for key, (name, revision, deadline) in list(self.upload_checks.items()):
            view = self.views.get(key)
            if view and view.files_revision > revision and name in view.files:
                self.upload_checks.pop(key)
                self.notice(f"Verified {name} in the printer file list")
            elif not view or monotonic() >= deadline:
                self.upload_checks.pop(key)
                self.notice(f"Upload returned but {name} has not appeared in the printer file list")
        self.overview.setText(
            f"{len(self.views)} configured  ·  {sum(view.online for view in self.views.values())} online"
            if self.views else "No printers configured. Add one in maintenance mode.")
        if self.stack.currentIndex() == 0:
            for key, card in self.cards.items():
                view = self.views[key]
                card.render(view, *self._feed(view))
        if self.stack.currentIndex() == 1:
            self._refresh_preparation_printers()
        if self.job_dirty and self.stack.currentIndex() == 2:
            self.job_dirty = False
            render_jobs(self.table, self.store.jobs(), {key: view.printer.name for key, view in self.views.items()},
                        self.store.outbox.job_states())
        self._queue_control_states()
        self._render_detail()

    def _can(self, view, action, payload=None, maintenance=False):
        try:
            validate_action(view, action, payload, maintenance)
        except (RuntimeError, ValueError):
            return False
        return True

    def _render_detail(self):
        if self.stack.currentIndex() != 3 or self.current not in self.views:
            return
        view = self.views[self.current]
        present = view.online and bool(view.serial) and not view.identity_conflict
        stored_allowed = self.maintenance or self.demo
        available = {"refresh": view.online, "upload": present and stored_allowed and view.start_ready,
                     "queue": present and stored_allowed and view.adapter.supported,
                     "commission": not view.commissioning or not view.commissioning.profiles,
                     "web_control": self.maintenance and not self.demo}
        self.detail.controls["filament"].setVisible(self.maintenance)
        available["filament"] = self.maintenance and self._can(view, "filament", maintenance=True)
        self.detail.controls["filament"].setToolTip(
            "Requires an active print and an approved filament change on a verified printer.")
        status_refresh = self.maintenance and view.adapter.reconnect_status
        self.detail.controls["refresh_status"].setVisible(status_refresh)
        blocker = self._status_refresh_blocker(view.printer.id) if status_refresh else ""
        self.detail.controls["refresh_status"].setToolTip(blocker or "Reconnect and wait for reported job status")
        available["refresh_status"] = status_refresh and not blocker
        for action in ("pause", "resume", "cold_pause", "stop"):
            available[action] = self._can(view, action)
        self.detail.render(view, *self._feed(view), available)

    def _toggle_mode(self):
        if not self.maintenance:
            record = self.store.get_flag(PASSWORD_FLAG)
            if record is None:
                if not self._set_password("Set up Maintenance password"):
                    return
            else:
                password, ok = QInputDialog.getText(self, "Enter maintenance", "Password", QLineEdit.Password)
                if not ok:
                    return
                if not accepts_password(password, record):
                    QMessageBox.warning(self, "Enter maintenance", "Incorrect Maintenance password.")
                    return
        self.maintenance = not self.maintenance
        self.prep.set_maintenance(self.maintenance)
        self._mode_label()
        self.manage.setVisible(self.maintenance)
        self.change_password.setVisible(self.maintenance)
        self.email_settings.setVisible(self.maintenance and self.email_delivery is not None)
        self.update_check.setVisible(self.maintenance and self.updates is not None)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection if self.maintenance
                                    else QAbstractItemView.SingleSelection)
        if not self.maintenance and len(self._selected_job_ids()) > 1:
            self.table.clearSelection()
        self._queue_control_states()
        self.notice("Maintenance mode active" if self.maintenance else "Student mode active")
        self._render_detail()

    def _email_enabled(self):
        return self.email_delivery is not None and self.store.outbox.settings().enabled

    def _email_settings(self):
        if not self.maintenance or self.email_delivery is None:
            return
        try:
            record = self.email_admin.read()
        except (OSError, ValueError):
            record = ""
        if not record:
            QMessageBox.information(self, "Email Notifications",
                                    "Set the email administration password from the station account first. "
                                    "See the Pi email setup guide.")
            return
        password, accepted = QInputDialog.getText(self, "Email Notifications", "Email administration password",
                                                   QLineEdit.Password)
        if not accepted:
            return
        if not accepts_password(password, record, allow_master=False):
            QMessageBox.warning(self, "Email Notifications", "Incorrect email administration password.")
            return
        dialog = EmailSettingsDialog(self, self.store.outbox, self.email_delivery.credential)
        dialog.exec_()
        dialog.deleteLater()

    def _poll_email(self):
        if not self.closing and self.email_delivery.poll():
            self._jobs_changed()

    def _stored_job_email(self):
        if not self._email_enabled():
            return None, True
        dialog = QDialog(self)
        dialog.setWindowTitle("Queue stored STL")
        layout = QVBoxLayout(dialog)
        opt_in = EmailOptIn()
        layout.addWidget(opt_in)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        recipient = None

        def submit():
            nonlocal recipient
            try:
                recipient = opt_in.recipient()
            except ValueError as error:
                QMessageBox.warning(dialog, "Notification email", str(error))
                opt_in.address.setFocus()
            else:
                dialog.accept()

        buttons.accepted.connect(submit)
        buttons.rejected.connect(dialog.reject)
        accepted = dialog.exec_() == QDialog.Accepted
        dialog.deleteLater()
        return recipient, accepted

    def _set_password(self, title):
        password, ok = QInputDialog.getText(self, title, "New password", QLineEdit.Password)
        if not ok:
            return False
        if not password.strip():
            QMessageBox.warning(self, title, "Enter a nonempty password.")
            return False
        confirmation, ok = QInputDialog.getText(self, title, "Confirm new password", QLineEdit.Password)
        if not ok:
            return False
        if password != confirmation:
            QMessageBox.warning(self, title, "The passwords do not match.")
            return False
        try:
            self.store.set_flag(PASSWORD_FLAG, encode_password(password))
        except DatabaseError as error:
            QMessageBox.warning(self, title, f"Could not save the password. {error}")
            return False
        return True

    def _change_password(self):
        if self.maintenance and self._set_password("Change Maintenance password"):
            self.notice("Maintenance password changed.")

    def _saved_commissioning(self, view):
        if view is None:
            return None
        serial = (view.serial or view.printer.serial).casefold()
        if view.firmware:
            return self.profile_records.get((serial, view.firmware)) or view.commissioning
        records = [entry for (unit, _), entry in self.profile_records.items() if unit == serial]
        return records[0] if len(records) == 1 else None

    def _commissioning_status(self, view):
        if view.identity_conflict:
            return "Identity conflict"
        saved = self._saved_commissioning(view)
        if not (view.online and view.serial and view.firmware):
            return "Saved · identity pending" if saved else "Awaiting identity"
        if not view.adapter.supported:
            return "Unsupported firmware · diagnostics only"
        if not saved:
            return "Not commissioned"
        if not saved.profiles:
            return "Needs onboard profiles"
        if not saved.diameter or not saved.height:
            return "Needs measured dimensions"
        return f"Commissioned · {len(saved.approved_profiles)} profiles"

    def _commission_printer(self, key, parent=None):
        if key not in self.views:
            return
        if not self.maintenance:
            self._toggle_mode()
        if not self.maintenance:
            return

        def probe(done):
            view = self.views[key]
            transport = self.simulated[key] if self.demo else NativeTransport(view.printer.address)
            self.background(lambda: retrieve_onboard_profiles(transport, supports=view.firmware == SUPPORT_FIRMWARE),
                            lambda result: done(*result),
                            "Retrieving onboard profiles")

        dialog = CommissionDialog(
            parent or self, lambda: self.views.get(key), self._saved_commissioning, probe,
            lambda identity, available, draft, checked: self._save_commissioning(
                key, identity, available, draft, checked),
            lambda: self.store.occupied(key),
            refresh_status=lambda: self._request_status_refresh(key, dialog),
            refresh_blocker=lambda: self._status_refresh_blocker(key),
        )
        dialog.exec_()
        dialog.deleteLater()

    def _save_commissioning(self, key, identity, available, draft, checked):
        if not self.maintenance:
            raise RuntimeError("Enter maintenance mode before saving commissioning.")
        if self.store.occupied(key):
            raise RuntimeError("Resolve the printer's assigned job before saving commissioning.")
        view = self.views.get(key)
        if not view or not self.workers.get(key):
            raise RuntimeError("Connect the registered printer before saving commissioning.")
        worker_view = self.workers[key].snapshot
        if commissioning_identity(worker_view) != identity or self._serial_conflict(key, view.serial):
            raise RuntimeError("Printer identity or connection changed. Refresh and verify it again.")
        saved = self._saved_commissioning(view)
        record = verified_commissioning(worker_view, identity, available, saved, draft, checked)
        if saved:
            record["controls"] = sorted(set(record["controls"]) | (saved.settings - STATION_CONTROL_LABELS.keys()))
        new = write_commissioning(self.commissioning_path, record)
        self.profile_records[(new.serial.casefold(), new.firmware)] = new
        self.views[key] = replace(view, commissioning=new)
        self.notice(f"Commissioning saved for {view.printer.name}")
        self._render()

    def _manage(self):
        if not self.maintenance:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Manage printers")
        layout = QVBoxLayout(dialog)
        controls = QGridLayout()
        entries = QTableWidget(0, 6)
        entries.setHorizontalHeaderLabels(("Name", "IPv4 address", "Serial", "Firmware", "Connection", "Commissioning"))
        entries.setSelectionBehavior(QAbstractItemView.SelectRows)
        entries.setEditTriggers(QAbstractItemView.NoEditTriggers)
        entries.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(entries)
        from PyQt5.QtWidgets import QTableWidgetItem
        def reload():
            selection = chosen()
            entries.setRowCount(len(self.views))
            for row, (key, view) in enumerate(self.views.items()):
                for column, value in enumerate((view.printer.name, view.printer.address, view.serial or view.printer.serial,
                                                view.firmware, view.state, self._commissioning_status(view))):
                    item = entries.item(row, column)
                    if item is None:
                        item = QTableWidgetItem()
                        entries.setItem(row, column, item)
                    item.setText(value)
                    item.setData(Qt.UserRole, key)
                if key == selection and entries.currentRow() != row:
                    entries.setCurrentCell(row, 0)
        def chosen():
            item = entries.currentItem()
            return item.data(Qt.UserRole) if item else None
        def edit(existing=None):
            entry = self.views[existing].printer if existing else None
            editor = PrinterEditor(entry, self.network, dialog)
            if editor.exec_() != QDialog.Accepted:
                return
            record = Printer(existing or uuid4().hex, editor.name.text(), editor.address.text(),
                             editor.serial.text(), editor.profile.currentData(), editor.enabled.isChecked(),
                             editor.camera.isChecked())
            try:
                self.store.save_printer(record, self.network)
                self._sync_printers(self.store.printers())
                reload()
            except (ValueError, RuntimeError) as error:
                QMessageBox.warning(dialog, "Printer settings", str(error))
        def remove():
            key = chosen()
            if key and QMessageBox.question(dialog, "Remove printer", "Remove the selected printer?") == QMessageBox.Yes:
                try:
                    self.store.remove_printer(key)
                    self._sync_printers(self.store.printers())
                    reload()
                except ValueError as error:
                    QMessageBox.warning(dialog, "Remove printer", str(error))
        def test_connection():
            key = chosen()
            if not key:
                return
            view = self.views[key]
            if not view.printer.enabled:
                QMessageBox.information(dialog, "Connection", "Enable the printer to test its connection.")
                return
            if view.online:
                self.issue(key, "identify")
            current = f"{view.state} · {view.serial or 'Identity pending'} · {view.firmware or 'Firmware pending'}"
            if view.messages:
                current += "\n" + view.messages[-1]
            QMessageBox.information(dialog, "Connection status", current)
            reload()
        for index, (title, callback) in enumerate((
                ("Add printer", lambda: edit()), ("Edit printer", lambda: edit(chosen()) if chosen() else None),
                ("Commission Printer", lambda: self._commission_printer(chosen(), dialog) if chosen() else None),
                ("Remove printer", remove), ("Test connection", test_connection), ("Refresh status", reload),
                ("Close", dialog.accept))):
            controls.addWidget(button(title, callback), index // 3, index % 3)
        layout.addLayout(controls)
        dialog.resize(920, 345)
        reload()
        timer = QTimer(dialog)
        timer.timeout.connect(reload)
        timer.start(500)
        dialog.finished.connect(lambda _: timer.stop())
        dialog.exec_()
        dialog.deleteLater()

    def _detail_request(self, action):
        key = self.current
        if key not in self.views:
            return
        view = self.views[key]
        item = self.detail.files.currentItem()
        name = item.text() if item else None
        if action == "commission":
            self._commission_printer(key)
        elif action == "web_control":
            if not self.maintenance or self.demo:
                return
            try:
                address = printer_address(view.printer.address, self.network)
            except ValueError as error:
                self.notice(str(error))
                return
            if not QDesktopServices.openUrl(QUrl(f"http://{address}/")):
                self.notice(f"Could not open the browser for {view.printer.name}.")
        elif action == "refresh_status":
            self._request_status_refresh(key)
        elif action == "filament":
            if self.maintenance and self._can(view, action, maintenance=True):
                if QMessageBox.question(self, "Change Filament",
                        f"Request a filament change on {view.printer.name}?",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    self.issue(key, action, maintenance=True)
        elif action == "upload" and (self.maintenance or self.demo):
            chosen, _ = QFileDialog.getOpenFileName(self, "Upload an STL", "", "STL (*.stl *.STL)")
            if chosen:
                path = Path(chosen)
                def verify(error):
                    if error:
                        self.notice(str(error))
                    else:
                        self.upload_checks[key] = path.name, view.files_revision, monotonic() + 15
                        self.notice("Upload returned. Waiting for the refreshed file list.")
                self.issue(key, "upload", (path, lambda percent: None), result=verify)
        elif action == "queue" and (self.maintenance or self.demo):
            if not name:
                self.notice("Select an STL from the stored files")
                return
            approved = view.commissioning.approved_profiles if view.commissioning else ()
            if not approved:
                self._commission_printer(key)
                return
            initial = approved.index(view.printer.profile) if view.printer.profile in approved else 0
            profile, ok = QInputDialog.getItem(self, "Queue stored STL", "Native profile", approved, initial, False)
            if ok:
                recipient, accepted = self._stored_job_email()
                if not accepted:
                    return
                try:
                    self.store.add_job(name, None, key, profile, email=recipient)
                    self._jobs_changed()
                    self._show(2)
                except ValueError as error:
                    self.notice(str(error))
        elif action == "stop":
            if QMessageBox.question(self, "Stop print", f"Request that {view.printer.name} stop its active print?") == QMessageBox.Yes:
                try:
                    self.dispatch.stop(key)
                except RuntimeError as error:
                    self.notice(str(error))
        elif action in {"refresh", "pause", "resume", "cold_pause"}:
            self.issue(key, action)

    def _status_refresh_blocker(self, key):
        if not self.maintenance:
            return "Enter maintenance mode before requesting a status reconnect."
        view = self.views.get(key)
        if view is None:
            return "Select a registered printer."
        if self.store.occupied(key) or key in self.upload_checks:
            return "Resolve the assigned or uploading job before reconnecting."
        return view.status_refresh_blocker()

    def _request_status_refresh(self, key, parent=None):
        blocker = self._status_refresh_blocker(key)
        if blocker:
            self.notice(blocker)
            return
        view = self.views[key]
        prompt = (f"Reconnect to {view.printer.name} and wait for a new status packet?\n\n"
                  "Physically verify it is idle and that nobody is printing from its original interface.")
        if QMessageBox.question(parent or self, "Refresh printer status", prompt,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        blocker = self._status_refresh_blocker(key)
        if blocker:
            self.notice(blocker)
        elif self.views[key].session is view.session:
            self.issue(key, "refresh_status", view.session, maintenance=True)
        else:
            self.notice("The printer connection changed. Check its status before retrying.")

    def _scenario(self):
        if not self.demo or self.current not in self.views:
            return
        view = self.views[self.current]
        options = [*SCENARIOS, "Clear completed demo plate"]
        option, ok = QInputDialog.getItem(self, "Simulated printer", "Scenario or action", options,
                                          options.index(view.scenario), False)
        if ok:
            self.issue(self.current, "demo_clear" if option == options[-1] else "scenario", option)

    def _jobs_changed(self):
        self.job_dirty = True
        if self.email_delivery is not None:
            self.email_delivery.cancel_removed()

    def _add_staged(self, path, target, profile, job_id, *, email=None, prepared=None):
        self.store.add_job(path.name, path, target, profile, job_id, email=email, prepared=prepared)
        self._jobs_changed()
        self.notice(f"Queued {path.name}")
        self._show(2)

    def _selected_job_ids(self):
        return tuple(self.table.item(index.row(), 0).data(Qt.UserRole)
                     for index in self.table.selectionModel().selectedRows() if self.table.item(index.row(), 0))

    def _selected_job(self):
        ids = self._selected_job_ids()
        return self.store.job(ids[0]) if len(ids) == 1 else None

    def _queue_control_states(self, *args):
        if self.stack.currentIndex() != 2:
            return
        for button in (self.delete_selected, self.delete_finished, self.force_start):
            button.setVisible(self.maintenance)
        if self.maintenance:
            self.delete_selected.setEnabled(bool(self._selected_job_ids()))
            self.delete_finished.setEnabled(any(job.state in FINISHED for job in self.store.jobs()))
        job = self._selected_job()
        pending = bool(job and job.state == "Queued")
        self.force_start.setEnabled(bool(self.maintenance and pending and self.dispatch.override_options(job)))
        for title in ("Move up", "Move down", "Cancel pending"):
            self.queue_buttons[title].setEnabled(pending)
        options = self.dispatch.start_options(job) if pending else {}
        can_start = pending and any(not reasons for reasons in options.values())
        if can_start:
            details = ""
        elif not job:
            details = "Select a queued job to start."
        elif not pending:
            details = f"This job is {job.state.lower()}. Only queued jobs can start."
        elif not options:
            details = "The assigned printer is unavailable." if job.target else "There are no configured printers."
        else:
            details = "\n".join(f"{self.views[key].printer.name} — {'. '.join(reasons)}."
                                for key, reasons in options.items())
        if details != self.start_reasons.toPlainText():
            self.start_reasons.setPlainText(details)
        self.start_reasons.setVisible(bool(details))
        self.queue_commission.setVisible(bool(pending and not can_start and any(
            not self.views[key].commissioning or job.profile not in self.views[key].commissioning.approved_profiles
            or job.local_path and not (self.views[key].commissioning.diameter and self.views[key].commissioning.height)
            for key in options)))
        self.queue_buttons["Retry"].setEnabled(bool(job and (self.maintenance or job.state in {"Failed", "Canceled"})))
        self.queue_buttons["Reconcile"].setEnabled(bool(job and (self.maintenance or job.state == "Needs review")))

    def _commission_queue_printer(self):
        job = self._selected_job()
        if not job:
            return
        if job.target:
            self._commission_printer(job.target)
        elif len(self.views) == 1:
            self._commission_printer(next(iter(self.views)))
        else:
            if not self.maintenance:
                self._toggle_mode()
            self._manage()

    def _move(self, delta):
        job = self._selected_job()
        if job and job.state == "Queued":
            self.store.move(job.id, delta)
            self._jobs_changed()

    def _cancel_job(self):
        job = self._selected_job()
        if job and self.store.transition(job.id, "Queued", "Canceled", "Canceled before dispatch"):
            self._jobs_changed()

    def _delete_queue_jobs(self, *, finished=False):
        if not self.maintenance:
            self.notice("Enter maintenance mode to delete print history.")
            return
        if finished:
            ids = tuple(job.id for job in self.store.jobs() if job.state in FINISHED)
        else:
            ids = self._selected_job_ids()
        if not ids:
            return
        prompt = (f"Permanently delete {len(ids)} job record(s) from the queue and history?\n\n"
                  "Any physical print will continue. The files on this station and on the printers will be kept.")
        if QMessageBox.question(self, "Delete job records", prompt,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            count = self.dispatch.delete(ids, maintenance=self.maintenance, finished_only=finished)
        except (DatabaseError, PermissionError, ValueError) as error:
            self.notice(str(error))
        else:
            self.notice(f"Deleted {count} job record(s).")
        self._jobs_changed()
        self._render()

    def _retry(self):
        job = self._selected_job()
        if not job or not (self.maintenance or job.state in {"Failed", "Canceled"}):
            return
        if QMessageBox.question(self, "Queue retry", f"Create a new queue entry for {job.filename}?") != QMessageBox.Yes:
            return
        try:
            if job.local_path:
                job_id = uuid4().hex
                path = self.jobs_dir / staged_name(Path(job.filename).stem.split("-", 1)[-1], job_id)
                prepared = self.store.prepared_model(job.id)
                def stage():
                    if prepared is not None:
                        with checked_upload(job.local_path, prepared, self.jobs_dir) as directory:
                            (Path(directory) / job.filename).replace(path)
                    else:
                        write_stl(path, read_mesh(job.local_path))
                    return path
                self.background(stage, lambda output: self._add_staged(
                    output, job.target, job.profile, job_id, prepared=prepared),
                                "Preparing retry")
            else:
                self.store.add_job(job.filename, None, job.target, job.profile)
                self._jobs_changed()
        except ValueError as error:
            self.notice(str(error))

    def _reconcile(self):
        job = self._selected_job()
        if not job or not (self.maintenance or job.state == "Needs review"):
            return
        outcomes = TERMINAL
        note = "Inspect the physical printer and choose the observed outcome."
        if self.maintenance:
            note = f"Record an outcome for {job.filename}. Any physical print will continue."
        if not self.maintenance or job.state in OCCUPIED and self.dispatch.matches_active_print(job):
            outcomes += ("Printing",)
        result, ok = QInputDialog.getItem(self, "Reconcile print",
                                           note, outcomes, 0, False)
        if ok:
            try:
                self.dispatch.reconcile(job, result, maintenance=self.maintenance)
            except (DatabaseError, RuntimeError) as error:
                self.notice(str(error))
            self._render()

    def _start_job(self, *, force=False):
        if force and not self.maintenance:
            return
        job = self._selected_job()
        pending = job and job.state == "Queued"
        overrides = self.dispatch.override_options(job) if force and pending else {}
        candidates = self.dispatch.candidates(job) if pending and not force else list(overrides)
        if not candidates:
            self._queue_control_states()
            QMessageBox.information(self, "Print queue", self.start_reasons.toPlainText())
            return
        if job.local_path:
            prepared = self.store.prepared_model(job.id)
            volumes = [(key, self.views[key].commissioning.diameter, self.views[key].commissioning.height)
                       for key in candidates]
            def check():
                path = Path(job.local_path).resolve()
                if not path.is_relative_to(self.jobs_dir.resolve()):
                    raise ValueError("Queued model must be stored inside this station's models directory")
                if prepared is not None:
                    prepared.verify(path)
                mesh = read_mesh(path)
                for key, diameter, height in volumes:
                    try:
                        mesh.validate(diameter, height)
                    except ValueError:
                        continue
                    return key
                raise ValueError("Model exceeds the build volume of the ready printers with that approved profile")
            self.background(check, lambda key: self._confirm_start(job, key, overrides.get(key)),
                            "Checking selected build volume")
        else:
            key = candidates[0]
            self._confirm_start(job, key, overrides.get(key))

    def _confirm_start(self, job, key, override=None):
        if override is not None and not self.maintenance:
            self.notice("Print Anyway requires Maintenance mode")
            return
        if key not in self.views:
            self.notice("The selected printer was removed")
            return
        view = self.views[key]
        question = (f"Start {job.filename} on {view.printer.name} with {job.profile}?\n\n"
                    "Confirm you have inspected and cleared the build plate, verified the model and profile, "
                    "and prepared the printer.")
        title = "Confirm clear build plate"
        if override is not None:
            title = "Print Anyway"
            question += (f"\n\nThe controller reports status 0 with progress {override[1][1]!r}. "
                         "Verify at the printer that it is idle before overriding this progress label for one job.")
        if QMessageBox.question(self, title, question,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            def begin(snapshot_dir=None):
                try:
                    self.dispatch.begin(job, key, override=override, maintenance=self.maintenance,
                                        snapshot_dir=snapshot_dir)
                except (RuntimeError, ValueError) as error:
                    if snapshot_dir is not None:
                        snapshot_dir.cleanup()
                    self.notice(str(error))
            prepared = self.store.prepared_model(job.id)
            if prepared is not None:
                self.background(lambda: checked_upload(job.local_path, prepared, self.jobs_dir), begin,
                                "Verifying queued model for upload")
            else:
                begin()

    def _check_for_updates(self):
        if not self.maintenance or self.updates is None:
            return
        version, installed = build_info()
        self.update_check.setEnabled(False)
        self.activity += 1
        self.notice("Checking GitHub for updates.")
        future = self.pool.submit(check_update, self.updates.project, installed)
        future.add_done_callback(lambda result: self._relay_future(
            result, lambda completed: self._show_update_result(completed, version, installed)))

    def _show_update_result(self, future, version, installed):
        self.activity -= 1
        self.update_check.setEnabled(True)
        try:
            candidate = future.result()
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            self.notice("Could not check for updates.")
            QMessageBox.warning(self, "Check for Updates", str(error))
            return
        installed_text = f"Installed {version} ({installed[:7]})"
        if candidate is None:
            self.notice("PolarPrintStation is up to date.")
            QMessageBox.information(self, "Check for Updates", installed_text + "\nPolarPrintStation is up to date.")
            return
        self.notice(f"Update available for PolarPrintStation ({candidate.commit[:7]}).")
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Check for Updates")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(f"{installed_text}\nAvailable {candidate.version} ({candidate.commit[:7]})")
        dialog.setInformativeText(self._update_blocker() or
                                  "The station will close, validate the release, then reopen.")
        install = dialog.addButton("Update && Restart", QMessageBox.AcceptRole)
        install.setEnabled(self.maintenance and not self._update_blocker())
        cancel = dialog.addButton(QMessageBox.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.exec_()
        if dialog.clickedButton() is install:
            self._begin_update(candidate)

    def _update_blocker(self):
        if self.activity:
            return "Wait for the current background operation to finish."
        if self.dispatch.pending_starts or any(job.state in BUSY_JOBS for job in self.store.jobs()) or any(
                view.fresh() and view.telemetry.state() in ACTIVE for view in self.views.values()):
            return "Finish active prints before updating."
        return ""

    def _begin_update(self, candidate):
        if not self.maintenance or self.updates is None:
            return
        blocked = self._update_blocker()
        if blocked:
            QMessageBox.warning(self, "Update PolarPrintStation", blocked)
            return
        try:
            self.updates.handoff(candidate)
        except OSError as error:
            QMessageBox.warning(self, "Update PolarPrintStation", f"Could not start the updater. {error}")
            return
        self.close()

    def _about(self):
        version, commit = build_info()
        dialog = QMessageBox(self)
        dialog.setWindowTitle("About PolarPrintStation")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dialog.setText(f"PolarPrintStation {version}\nGit commit {commit}")
        dialog.exec_()

    def closeEvent(self, event):
        if self.closing:
            event.accept()
            return
        if self.activity:
            self.notice("Wait for the current background operation to finish before closing.")
            event.ignore()
            return
        self.closing = True
        self.bridge.stop()
        self.timer.stop()
        self.email_timer.stop()
        self.dashboard_reflow.stop()
        for key in list(self.views):
            self._retire_printer(key)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.store.close()
        event.accept()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Run the network-free printer simulator")
    parser.add_argument("--data-dir", type=Path, help="Parent for separate live and demo data directories")
    parser.add_argument("--printer-network", default="192.168.10.0/24", help="Isolated private IPv4 subnet")
    parser.add_argument("--import-printers", type=Path, metavar="JSON",
                        help="Add missing printers from this disabled-by-default registry")
    args = parser.parse_args(argv)
    if args.demo and args.import_printers:
        parser.error("--import-printers is for the live registry")
    try:
        network = IPv4Network(args.printer_network)
        if network.num_addresses < 4:
            raise ValueError("A printer subnet needs at least two usable host addresses")
        from ipaddress import IPv4Address
        printer_address(str(IPv4Address(int(network.network_address) + 1)), network)
    except ValueError as error:
        parser.error(str(error))
    app = QApplication([sys.argv[0]])
    app.setApplicationName("PolarPrintStation")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    config_home = Path(os.environ.get("LOCALAPPDATA", Path.home())) if os.name == "nt" else Path(
        os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    data = (args.data_dir or config_home / "polarprintstation").expanduser().resolve()
    data.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with station_lock(data):
            return run_station(app, data, args, network)
    except RuntimeError as error:
        QMessageBox.critical(None, "Station in use", str(error))
        return 2


def run_station(app, data, args, network):
    base = data / ("demo" if args.demo else "live")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = QLockFile(str(base / "station.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.critical(None, "Station in use", "Another PolarPrintStation instance owns this data directory.")
        return 2
    log = RotatingFileHandler(base / "station.log", maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
    log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(log)
    logger.setLevel(logging.INFO)
    try:
        try:
            updates = UpdateContext.installed(data, network, args.demo)
            window = Window(base, network, args.demo, lock, args.import_printers,
                            updates=updates)
        except Exception as error:
            logger.exception("Unable to start PolarPrintStation")
            QMessageBox.critical(None, "Unable to start PolarPrintStation", str(error))
            return 2
        if updates and not args.demo:
            try:
                migrated = migrate_temporary_launchers(updates.project, Path(sys.prefix), data, network)
                if migrated:
                    logger.info("Migrated %d desktop launchers to the installed station", len(migrated))
            except (OSError, SubprocessError) as error:
                logger.warning("Unable to finish desktop launcher migration: %s", error)
        window.setAttribute(Qt.WA_DeleteOnClose)
        window.show()
        return app.exec_()
    finally:
        logger.removeHandler(log)
        log.close()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
