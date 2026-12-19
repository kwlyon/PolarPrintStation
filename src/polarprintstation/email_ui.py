"""Opt-in controls and the Maintenance mail console."""

from concurrent.futures import Future
from threading import Event, Thread
from time import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
    QPlainTextEdit, QScrollArea, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .mail_transport import DeliveryError, GraphTransport, MailSettings, central_time, validate_address
from .widgets import button, label


class EmailOptIn(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.opt_in = QCheckBox("Email me when my print is finished.")
        self.address = QLineEdit()
        self.address.setMaxLength(254)
        self.address.setPlaceholderText("Email address")
        self.address.setAccessibleName("Notification email address")
        self.address.hide()
        self.opt_in.toggled.connect(self.address.setVisible)
        layout.addWidget(self.opt_in)
        layout.addWidget(self.address)

    def recipient(self):
        return validate_address(self.address.text()) if self.opt_in.isChecked() else None

    def reset(self):
        self.opt_in.setChecked(False)
        self.address.clear()


class MailDelivery:
    """Claim and record on the GUI's SQLite connection, submit on one worker."""

    def __init__(self, outbox, credential, transport=None):
        self.outbox, self.credential = outbox, credential
        self.transport = transport or GraphTransport()
        self.active = None

    def poll(self):
        now = int(time())
        changed = False
        if self.active:
            item, result, _ = self.active
            if not result.done():
                return False
            self.outbox.finish(item, result.result(), now)
            self.active = None
            changed = True
        settings = self.outbox.settings()
        revision = self.outbox.db.total_changes
        item = self.outbox.claim(settings, now)
        if item:
            result = Future()
            canceled = Event()
            self.active = item, result, canceled
            Thread(target=self._deliver, args=(item, settings, result, canceled),
                   name="Email delivery", daemon=True).start()
        return changed or revision != self.outbox.db.total_changes

    def cancel_removed(self):
        if self.active and not self.outbox.is_sending(self.active[0].id):
            self.active[2].set()

    def _deliver(self, item, settings, result, canceled):
        try:
            secret = self.credential.read()
        except (OSError, ValueError):
            result.set_result(DeliveryError("The application credential could not be read."))
            return
        try:
            self.transport.send(item, settings, secret, canceled=canceled.is_set)
        except DeliveryError as error:
            result.set_result(error)
        except Exception:
            result.set_result(DeliveryError("Email submission could not be confirmed. Check Sent Items.", "Uncertain"))
        else:
            result.set_result(None)


class EmailSettingsDialog(QDialog):
    def __init__(self, parent, outbox, credential):
        super().__init__(parent)
        self.outbox, self.credential = outbox, credential
        self.setWindowTitle("Email Notifications")
        self.resize(740, 610)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        layout.addWidget(button("Close", self.accept))
        page = QWidget()
        form = QFormLayout(page)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        settings = outbox.settings()
        self.enabled = QCheckBox("Enable student completion emails")
        self.enabled.setChecked(settings.enabled)
        self.sender = self._line(settings.sender)
        self.name = self._line(settings.display_name, 100)
        self.tenant = self._line(settings.tenant, 36)
        self.client = self._line(settings.client, 36)
        self.secret = self._line("", 1024)
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setPlaceholderText("Leave blank to keep the current credential")
        self.remove_secret = QCheckBox("Remove stored credential")
        self.retention = QSpinBox()
        self.retention.setRange(1, 90)
        self.retention.setValue(settings.retention_days)
        self.message = self._message(settings.message)
        self.pickup = self._message(settings.pickup)
        form.addRow(self.enabled)
        form.addRow("Sender address", self.sender)
        form.addRow("Display name", self.name)
        form.addRow("Transport", label("Microsoft Graph over HTTPS (port 443)"))
        form.addRow("Directory (tenant) ID", self.tenant)
        form.addRow("Application (client) ID", self.client)
        form.addRow("New application secret", self.secret)
        form.addRow(self.remove_secret)
        form.addRow("Keep recipient addresses for up to (days)", self.retention)
        form.addRow("Completion message", self.message)
        form.addRow("Pickup instructions", self.pickup)
        form.addRow(button("Save email settings", self._save, "primary"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        tabs.addTab(scroll, "Settings")

        operations = QWidget()
        monitor = QVBoxLayout(operations)
        self.status = label()
        self.status.setWordWrap(True)
        monitor.addWidget(self.status)
        test_form = QFormLayout()
        self.test_address = self._line("")
        test_form.addRow("Test recipient", self.test_address)
        test_form.addRow(button("Send Test Email", self._test, "primary"))
        monitor.addLayout(test_form)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("Job", "Status", "Attempts", "Time (Central)", "Recent error"))
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        monitor.addWidget(self.table)
        actions = QHBoxLayout()
        actions.addWidget(button("Retry selected", lambda: self._resolve(True)))
        actions.addWidget(button("Dismiss selected", lambda: self._resolve(False)))
        actions.addStretch()
        monitor.addLayout(actions)
        tabs.addTab(operations, "Delivery and test")
        self.rows = None
        self.refresh()
        timer = QTimer(self)
        timer.timeout.connect(self.refresh)
        self.finished.connect(timer.stop)
        timer.start(1500)

    @staticmethod
    def _line(text, limit=254):
        field = QLineEdit(text)
        field.setMaxLength(limit)
        return field

    @staticmethod
    def _message(text):
        field = QPlainTextEdit(text)
        field.setFixedHeight(62)
        return field

    def _save(self):
        try:
            new = self.secret.text().strip()
            clear = self.remove_secret.isChecked()
            if clear and new:
                raise ValueError("Choose either a replacement secret or removal.")
            name = self.name.text().strip()
            message = self.message.toPlainText().strip()
            pickup = self.pickup.toPlainText().strip()
            if not name or len(message) > 1000 or len(pickup) > 1000:
                raise ValueError("Enter a display name and keep each message field within 1,000 characters.")
            settings = MailSettings(self.enabled.isChecked(), validate_address(self.sender.text()), name,
                                    self.tenant.text().strip(), self.client.text().strip(),
                                    self.retention.value(), message, pickup)
            if settings.enabled or new:
                settings.verify_auth()
            if settings.enabled and (clear or not (new or self.credential.read())):
                raise ValueError("Set a Microsoft Graph application secret before enabling email.")
            if clear or new:
                self.credential.save(new)
            self.outbox.configure(settings)
        except (ValueError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) else "The credential file could not be accessed."
            QMessageBox.warning(self, "Email settings", message)
            return
        self.secret.clear()
        self.remove_secret.setChecked(False)
        self.refresh()
        QMessageBox.information(self, "Email settings", "Saved. Use Send Test Email to verify authorization.")

    def _test(self):
        try:
            self.outbox.settings().verify_auth()
            if not self.credential.read():
                raise ValueError("Save the Microsoft Graph application secret first.")
            self.outbox.queue_test(self.test_address.text())
        except (ValueError, OSError) as error:
            message = str(error) if isinstance(error, ValueError) else "The credential file could not be read."
            QMessageBox.warning(self, "Test email", message)
            return
        self.test_address.clear()
        self.refresh()

    def _resolve(self, retry):
        selected = self.table.currentRow()
        if selected < 0:
            return
        entry = self.rows[selected]
        if retry and entry["state"] == "Uncertain":
            if QMessageBox.question(self, "Retry uncertain email",
                                   "Check Sent Items before retrying. Has the message been confirmed absent?",
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        if not self.outbox.resolve(entry["id"], retry=retry):
            QMessageBox.information(self, "Email delivery", "That notification is unavailable for this action.")
        self.refresh()

    def refresh(self):
        enabled = self.outbox.settings().enabled
        last = self.outbox.last_accepted()
        try:
            credential = "Credential stored" if self.credential.read() else "Credential needed"
        except (OSError, ValueError):
            credential = "Credential unavailable"
        rows = self.outbox.history()
        latest = next((row for row in rows if row["attempted"]), None)
        result = (latest["error"] or latest["state"]) if latest else "No delivery attempts"
        self.status.setText(f"Student emails {'enabled' if enabled else 'disabled'} · {credential}\n"
                            f"Last accepted by Microsoft Graph: {central_time(last) if last else 'None'}\n"
                            f"Latest attempt: {result}")
        if rows == self.rows:
            return
        selected = self.table.currentRow()
        selected_id = self.rows[selected]["id"] if self.rows is not None and selected >= 0 else None
        self.rows = rows
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        for index, entry in enumerate(rows):
            stamp = entry["accepted"] or entry["attempted"]
            for column, value in enumerate((entry["filename"] or "Test email", entry["state"], str(entry["attempts"]),
                                            central_time(stamp) if stamp else "", entry["error"])):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(index, column, item)
            if entry["id"] == selected_id:
                self.table.setCurrentCell(index, 0)
