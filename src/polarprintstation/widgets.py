"""Native Qt widgets for dashboard, diagnostics, configuration and queue."""

import json
from time import monotonic

from PyQt5.QtCore import QItemSelectionModel, QRectF, QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtCore import QPointF
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .protocol import NATIVE_PROFILES

STYLE = """
QWidget { font-size: 13px; color: #e4eaf2; background: #111923; }
QFrame#rail { background: #16212d; border-right: 1px solid #29394a; }
QFrame#card { background: #182432; border: 1px solid #324558; border-radius: 9px; }
QFrame#card QLabel { background: transparent; }
QLabel#title { font-size: 29px; font-weight: 700; }
QLabel#heading { font-size: 19px; font-weight: 650; }
QLabel#subtle { color: #9eb3c8; }
QLabel#banner { color: #f7ce7c; padding: 6px; background: #32291d; border-radius: 5px; }
QPushButton { padding: 7px 12px; background: #263b50; border: 1px solid #3a536d; border-radius: 5px; }
QPushButton:hover { background: #324f68; }
QPushButton:disabled { background: #1d2936; border-color: #2c3e51; color: #8a9caf; }
QPushButton#primary { background: #215e68; border-color: #328692; }
QPushButton#primary:hover { background: #2a7580; }
QPushButton#primary:disabled { background: #22353e; color: #8a9caf; }
QPushButton#stop { background: #682e39; border-color: #a24c5b; }
QPushButton#stop:hover { background: #884451; }
QPushButton#stop:disabled { background: #332631; border-color: #593e4a; color: #aa909c; }
QPushButton#nav { text-align: left; min-height: 22px; padding-left: 14px; }
QPushButton#nav:checked { border-color: #47a8b0; background: #204750; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QListWidget, QTableWidget {
    border: 1px solid #324558; border-radius: 4px; background: #172331; padding: 4px;
    selection-background-color: #286173; selection-color: #ffffff;
}
QHeaderView::section { background: #243649; color: #c7d7e7; padding: 5px; border: 0; }
QProgressBar { background: #111923; border: 1px solid #324558; border-radius: 4px;
               text-align: center; color: #ffffff; }
QProgressBar::chunk { background: #277783; }
QScrollArea { border: 0; }
"""


def label(text="", style=None):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    if style:
        result.setObjectName(style)
    return result


def button(title, action, style=None):
    result = QPushButton(title)
    result.clicked.connect(action)
    if style:
        result.setObjectName(style)
    return result


def duration(seconds):
    if seconds is None or seconds < 0:
        return "—"
    minutes, sec = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:d}:{minutes:02d}:{sec:02d}"


def temperature(value):
    return "—" if value is None else f"{value:.1f} °C"


class Feed(QLabel):
    def __init__(self, minimum=110):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setTextFormat(Qt.PlainText)
        self.setMinimumHeight(minimum)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: #0c141d; border-radius: 5px; color: #9eb3c8;")
        self.frame = None

    def show_image(self, frame, placeholder):
        self.frame = frame
        if frame is None:
            self.clear()
            self.setText(placeholder)
        else:
            self._scale()

    def _scale(self):
        if self.frame is not None and self.width() > 0 and self.height() > 0:
            pixmap = QPixmap.fromImage(self.frame).scaled(self.size(), Qt.KeepAspectRatio, Qt.FastTransformation)
            self.setPixmap(pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scale()


class ElidedLabel(QLabel):
    """Display long labels without letting them set their container's minimum width."""

    def __init__(self, text="", style=None):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        if style:
            self.setObjectName(style)
        self.setText(text)

    def setText(self, text):
        super().setText(text)
        self._update_tooltip()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_tooltip()

    def _update_tooltip(self):
        text = self.text()
        visible = self.fontMetrics().elidedText(text, Qt.ElideRight, self.contentsRect().width())
        self.setToolTip(text if visible != text else "")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, rect.width())
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, text)


class TemperaturePlot(QWidget):
    def __init__(self):
        super().__init__()
        self.history = ()
        self.setMinimumHeight(136)

    def set_history(self, history):
        if self.history != history:
            self.history = history
            self.update()

    def paintEvent(self, event):
        draw = QPainter(self)
        draw.setRenderHint(QPainter.Antialiasing)
        draw.fillRect(self.rect(), QColor("#0c141d"))
        if len(self.history) < 2:
            draw.setPen(QColor("#9eb3c8"))
            draw.drawText(self.rect(), Qt.AlignCenter, "Temperature history")
            return
        plot = QRectF(46, 18, max(1, self.width() - 61), max(1, self.height() - 43))
        now = self.history[-1][0]
        span = max(15, now - self.history[0][0])
        high = max(50, max(max(value, target or 0) for _, value, target in self.history))
        for fraction in (0, 0.5, 1):
            y = plot.bottom() - fraction * plot.height()
            draw.setPen(QColor("#324558"))
            draw.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            draw.setPen(QColor("#9eb3c8"))
            draw.drawText(QRectF(1, y - 9, 43, 18), Qt.AlignRight, f"{high * fraction:.0f} °C")
        draw.drawText(QRectF(46, plot.bottom() + 4, plot.width(), 18), Qt.AlignRight, "Now")
        for column, color in ((1, "#6de0d0"), (2, "#e8b477")):
            draw.setPen(QPen(QColor(color), 2))
            segment = QPolygonF()
            for record in self.history:
                elapsed, value = now - record[0], record[column]
                if value is None:
                    draw.drawPolyline(segment)
                    segment = QPolygonF()
                    continue
                x = plot.right() - elapsed * plot.width() / span
                y = plot.bottom() - max(0, min(value / high, 1)) * plot.height()
                segment.append(QPointF(x, y))
            draw.drawPolyline(segment)


class PrinterCard(QFrame):
    def __init__(self, printer, open_detail):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        self.title = ElidedLabel(printer.name, "heading")
        self.identity = ElidedLabel(printer.address, "subtle")
        self.state = ElidedLabel()
        self.feed = Feed()
        self.measurements = ElidedLabel()
        self.activity = ElidedLabel()
        self.progress = QProgressBar()
        for widget in (self.title, self.identity, self.state, self.feed,
                       self.measurements, self.activity, self.progress):
            layout.addWidget(widget)
        self.feed.setFixedHeight(120)
        layout.addWidget(button("Open printer", lambda: open_detail(printer.id), "primary"))

    def set_compact(self, compact):
        margin = 9 if compact else 14
        self.layout().setContentsMargins(margin, margin, margin, margin)
        self.layout().setSpacing(4 if compact else -1)

    def render(self, view, image, caption):
        self.title.setText(view.printer.name + (" · SIM" if view.simulated else ""))
        self.identity.setText("  ·  ".join(filter(None, (
            view.printer.address, view.serial or view.printer.serial, view.firmware))))
        state = "Identity conflict" if view.identity_conflict else view.state
        self.state.setText(f"{'Online' if view.online else 'Offline'}  /  {state}")
        color = "#f2b880" if state in {"Fault", "Stale telemetry", "Identity conflict", "Disconnected"} else "#79d5ca"
        self.state.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.feed.show_image(image, caption)
        t = view.telemetry
        actual = view.actual_temperature()
        target = view.controller_target
        text = f"Extruder {temperature(actual)} / Controller target {temperature(target) if target is not None else 'unknown'}"
        if view.last_requested_target is not None:
            text += f" / Last requested {temperature(view.last_requested_target)}"
        self.measurements.setText(text)
        estimate_known = view.simulated or (view.commissioning and "estimate_seconds" in view.commissioning.settings)
        remaining = max(0, t.estimate - t.elapsed) if estimate_known and t and t.estimate and t.elapsed is not None else None
        self.activity.setText(f"{t.file or 'No reported file' if t else 'No reported file'}   ·   "
                              f"{duration(t.elapsed if t else None)} elapsed  /  {duration(remaining)} left")
        self.progress.setValue(round(100 * t.fraction) if t and t.fraction is not None else 0)
        self.progress.setFormat("%p%" if t and t.fraction is not None else "Progress unavailable")


class Detail(QWidget):
    request = pyqtSignal(str)
    chosen_file = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.file_names = ()
        self.controls = {}
        layout = QVBoxLayout(self)
        self.title = label("", "title")
        self.banner = label("", "subtle")
        self.title.setWordWrap(True)
        self.banner.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.banner)
        content = QHBoxLayout()
        left = QVBoxLayout()
        self.feed = Feed(175)
        left.addWidget(self.feed, 3)
        legend = label("Temperature history  ·  Extruder (teal)  /  Target (amber)", "subtle")
        legend.setWordWrap(True)
        left.addWidget(legend)
        self.plot = TemperaturePlot()
        left.addWidget(self.plot, 1)
        content.addLayout(left, 6)
        right = QVBoxLayout()
        right.addWidget(label("Stored files", "heading"))
        self.files = QListWidget()
        self.files.currentTextChanged.connect(self.chosen_file)
        right.addWidget(self.files, 2)
        panel = QGridLayout()
        for row, actions in enumerate((
            (("refresh", "Refresh files"), ("upload", "Upload STL"), ("queue", "Queue STL")),
            (("pause", "Pause"), ("resume", "Resume"), ("cold_pause", "Cold pause")),
            (("stop", "Stop print"), ("filament", "Change Filament")),
            (("commission", "Commission Printer"), ("refresh_status", "Refresh printer status")),
            (("web_control", "Open printer web controls"),),
        )):
            for column, (action, title) in enumerate(actions):
                widget = button(title, lambda checked=False, key=action: self.request.emit(key),
                                "stop" if action == "stop" else "primary" if action == "queue" else None)
                self.controls[action] = widget
                width = 3 if len(actions) == 1 else 1
                panel.addWidget(widget, row, column, 1, width)
        right.addLayout(panel)
        self.commission_notice = label("Approve an onboard profile in maintenance mode before queueing prints here.", "subtle")
        self.commission_notice.setWordWrap(True)
        right.addWidget(self.commission_notice)
        right.addWidget(label("Printer diagnostics", "heading"))
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setMaximumBlockCount(180)
        right.addWidget(self.raw, 2)
        content.addLayout(right, 5)
        layout.addLayout(content, 1)

    def render(self, view, image, caption, allowed):
        self.title.setText(view.printer.name + (" · SIMULATED" if view.simulated else ""))
        self.banner.setText(f"{view.printer.address}  ·  {view.serial or 'Serial pending'}  ·  "
                            f"{view.firmware or 'Firmware pending'}  ·  "
                            f"{'Identity conflict' if view.identity_conflict else view.state}")
        self.feed.show_image(image, caption)
        self.plot.set_history(view.history)
        if self.file_names != view.files:
            item = self.files.currentItem()
            selected = item.text() if item else ""
            self.file_names = view.files
            self.files.clear()
            self.files.addItems(view.files)
            if selected in view.files:
                self.files.setCurrentRow(view.files.index(selected))
        for key, widget in self.controls.items():
            if key in {"commission", "web_control"}:
                widget.setVisible(allowed.get(key, False))
            widget.setEnabled(allowed.get(key, False))
        self.commission_notice.setVisible(allowed.get("commission", False))
        data = dict(view.telemetry.raw) if view.telemetry else {}
        age = monotonic() - view.status_at
        data["Connection"] = "Connected" if view.online else "Disconnected"
        data["Status age (s)"] = int(age) if age < 86400 else None
        data["Controller state"] = view.state
        data["Measured extruder (°C)"] = view.actual_temperature()
        data["Controller target (°C)"] = view.controller_target
        data["Last requested target (°C)"] = view.last_requested_target
        data["Reported bed (°C)"] = view.telemetry.bed if view.fresh() else None
        diagnostics = json.dumps(data, indent=2, ensure_ascii=False)
        if view.messages:
            diagnostics += "\n\n" + "\n".join(view.messages)
        if diagnostics != self.raw.toPlainText():
            bar = self.raw.verticalScrollBar()
            position = bar.value()
            self.raw.setPlainText(diagnostics)
            bar.setValue(position)


class PrinterEditor(QDialog):
    def __init__(self, printer, network, parent):
        super().__init__(parent)
        self.setWindowTitle("Printer settings")
        form = QFormLayout(self)
        self.name = QLineEdit(printer.name if printer else "")
        self.address = QLineEdit(printer.address if printer else "")
        self.address.setPlaceholderText(str(network))
        self.serial = QLineEdit(printer.serial if printer else "")
        self.serial.setPlaceholderText("Learn when connected")
        self.profile = QComboBox()
        self.profile.addItem("Choose when submitting", "")
        for title in NATIVE_PROFILES:
            self.profile.addItem(title, title)
        if printer:
            self.profile.setCurrentIndex(max(0, self.profile.findData(printer.profile)))
        self.enabled = QCheckBox("Connect to this printer")
        self.enabled.setChecked(printer.enabled if printer else True)
        self.camera = QCheckBox("Show camera feed")
        self.camera.setChecked(printer.camera if printer else True)
        for name, field in (("Name", self.name), ("IPv4 address", self.address),
                            ("Expected serial", self.serial), ("Default profile", self.profile),
                            ("", self.enabled), ("", self.camera)):
            form.addRow(name, field)
        commands = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        commands.accepted.connect(self.accept)
        commands.rejected.connect(self.reject)
        form.addRow(commands)


def render_jobs(table, jobs, printer_names, email_states):
    selection = table.selectionModel()
    keys = {table.item(index.row(), 0).data(Qt.UserRole) for index in selection.selectedRows()}
    selected = table.currentItem()
    key = selected.data(Qt.UserRole) if selected else None
    blocked = QSignalBlocker(table)
    table.clearSelection()
    table.setRowCount(len(jobs))
    for row, job in enumerate(jobs):
        destination = job.assigned or job.target
        email = email_states.get(job.id)
        email_status = f"Email: {email or 'off'}"
        if email == "Waiting":
            email_status = "Email requested"
        detail = f"{email_status} · {job.detail}" if job.detail else email_status
        values = (job.filename, printer_names.get(destination, "Next available" if not destination else "Removed printer"),
                  job.profile, job.state, duration(job.estimate),
                  f"{job.filament:g}" if job.filament is not None else "-", detail, job.created)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setData(Qt.UserRole, job.id)
            item.setToolTip(value)
            table.setItem(row, column, item)
        if job.id in keys:
            selection.select(table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
        if job.id == key:
            table.setCurrentCell(row, 0, QItemSelectionModel.NoUpdate)
    del blocked
