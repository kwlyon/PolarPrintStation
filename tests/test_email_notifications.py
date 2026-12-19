"""Email workflow tests. Microsoft requests and delivery are always mocked."""

from base64 import b64decode
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from importlib.util import find_spec
from ipaddress import IPv4Network
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import time
import unittest
from unittest.mock import Mock, patch

import requests

from polarprintstation import migrations
from polarprintstation.mail_transport import (
    DeliveryError, GraphTransport, MailSettings, SecretFile, central_time, make_message, validate_address,
)
from polarprintstation.notifications import Delivery
from polarprintstation.storage import Store
from test_debian_maintenance import maintenance

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ADDRESS = "student@school.example"
SECRET = "mock-token-value"
UUID = "00000000-0000-0000-0000-000000000001"
SETTINGS = MailSettings(enabled=True, tenant=UUID, client=UUID)


class OutboxTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "station.sqlite3"

    def job(self, store, email=ADDRESS):
        return store.add_job("part.stl", self.path.parent / "part.stl", "", "200 Center", email=email)

    def complete(self, store, job):
        self.assertTrue(store.transition(job.id, "Queued", "Printing"))
        self.assertTrue(store.transition(job.id, "Printing", "Completed", completion_printer="Polar2"))
        self.assertFalse(store.transition(job.id, "Printing", "Completed", completion_printer="Polar2"))

    def test_optional_submission_and_validation(self):
        self.assertEqual(validate_address("  Student+notice@SCHOOL.example "), "Student+notice@school.example")
        self.assertEqual(validate_address("student@exämple.edu"), "student@xn--exmple-cua.edu")
        for address in ("", "local", "a..b@example.edu", "a@localhost", "a@example.edu,b@example.edu",
                        "a@example.edu\nBcc: b@example.edu", "Name <a@example.edu>"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                validate_address(address)
        with closing(Store(self.path)) as store:
            ordinary = self.job(store, None)
            self.assertNotIn(ordinary.id, store.outbox.job_states())
            with self.assertRaisesRegex(ValueError, "valid email"):
                self.job(store, "bad address")
            self.assertEqual(store.jobs(), [ordinary])

    def test_success_is_atomic_unique_persistent_and_paused_when_disabled(self):
        with closing(Store(self.path)) as store:
            job = self.job(store)
            self.complete(store, job)
            store.outbox.configure(SETTINGS)
            self.assertIsNone(store.outbox.claim(MailSettings(), int(time())))
        with closing(Store(self.path)) as store:
            store.recover()
            settings = store.outbox.settings()
            self.assertEqual(settings, SETTINGS)
            now = int(time())
            item = store.outbox.claim(settings, now)
            self.assertEqual((item.recipient, item.filename, item.printer), (ADDRESS, "part.stl", "Polar2"))
            self.assertIsNone(store.outbox.claim(settings, now))
            store.outbox.finish(item, None, now)
            self.assertEqual(store.outbox.last_accepted(), now)
            self.assertEqual(store.outbox.job_states(), {job.id: "Accepted"})
            self.assertNotIn(ADDRESS, "\n".join(store.connection.iterdump()))
            self.assertEqual(store.job(job.id).state, "Completed")

    def test_failure_cancellation_review_and_manual_completion_do_not_send(self):
        with closing(Store(self.path)) as store:
            for status in ("Canceled", "Failed", "Needs review", "Completed", "Ended"):
                with self.subTest(status=status):
                    job = self.job(store)
                    store.transition(job.id, "Queued", status)
                    if status == "Needs review":
                        store.transition(job.id, status, "Completed")
                    self.assertEqual(store.outbox.job_states()[job.id], "Dismissed")
            interrupted = self.job(store)
            store.transition(interrupted.id, "Queued", "Printing")
            store.recover()
            self.assertEqual(store.outbox.job_states()[interrupted.id], "Dismissed")
            self.assertIsNone(store.outbox.claim(SETTINGS, int(time())))

    def test_backoff_manual_retry_and_ambiguous_restart(self):
        with closing(Store(self.path)) as store:
            job = self.job(store)
            self.complete(store, job)
            now = int(time())
            item = store.outbox.claim(SETTINGS, now)
            store.outbox.finish(item, DeliveryError("Service unavailable", "Pending", 45), now)
            self.assertIsNone(store.outbox.claim(SETTINGS, now + 44))
            retry = store.outbox.claim(SETTINGS, now + 45)
            self.assertEqual((retry.id, retry.attempts), (item.id, 2))
        with closing(Store(self.path)) as store:
            store.recover()
            self.assertEqual(store.outbox.job_states()[job.id], "Uncertain")
            self.assertIsNone(store.outbox.claim(SETTINGS, now + 3600))
            self.assertTrue(store.outbox.resolve(item.id, retry=True))
            retry = store.outbox.claim(SETTINGS, now + 3600)
            store.outbox.finish(retry, DeliveryError("Authorization refused"), now + 3600)
            self.assertEqual(store.job(job.id).state, "Completed")
            self.assertTrue(store.outbox.resolve(item.id, retry=False))
            self.assertNotIn(ADDRESS, "\n".join(store.connection.iterdump()))

    def test_job_deletion_and_retention_remove_addresses(self):
        with closing(Store(self.path)) as store:
            deleted = self.job(store)
            self.complete(store, deleted)
            store.delete_jobs([deleted.id], maintenance=True)
            self.assertEqual(store.outbox.job_states(), {})
            corrected = self.job(store)
            self.complete(store, corrected)
            store.transition(corrected.id, "Completed", "Failed")
            self.assertEqual(store.outbox.job_states()[corrected.id], "Dismissed")
            expired = self.job(store)
            tomorrow = int(time()) + 86401
            self.assertIsNone(store.outbox.claim(replace(SETTINGS, retention_days=1), tomorrow))
            self.assertEqual(store.outbox.job_states()[expired.id], "Expired")
            self.assertNotIn(ADDRESS, "\n".join(store.connection.iterdump()))

    def test_v1_upgrade_and_database_rollback_keep_existing_jobs(self):
        root = self.path.parent
        data, backup = root / "data", root / "backup"
        relative = maintenance.DATABASES[0]
        database = data / relative
        database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as db, patch.object(migrations, "SCHEMA_VERSION", 1):
            migrations.migrate(db)
            db.execute("INSERT INTO jobs(id,filename,local_path,target,profile,position) VALUES "
                       "('old','previous.stl','','p','200 Center',1)")
            db.commit()
        schemas = maintenance.backup_data(data, backup)
        with closing(Store(database)) as store:
            self.assertEqual(store.job("old").filename, "previous.stl")
            self.assertEqual(store.outbox.job_states(), {})
            self.job(store)
        selected = maintenance.rollback_databases({"schema": 1, "schemas": schemas}, {str(relative): 2})
        maintenance.restore_databases(backup, data, selected)
        with closing(sqlite3.connect(database)) as db:
            self.assertEqual(migrations.schema_version(db), 1)
            self.assertEqual(db.execute("SELECT id FROM jobs").fetchall(), [("old",)])

    def test_credentials_are_not_in_database_or_backup(self):
        root = self.path.parent
        data, backup = root / "data", root / "backup"
        profile = data / "live"
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(root / "config")):
            credential = SecretFile(profile)
        with closing(Store(profile / "station.sqlite3")) as store:
            credential.save(SECRET)
            self.assertEqual(credential.read(), SECRET)
            if os.name == "posix":
                self.assertEqual(credential.path.stat().st_mode & 0o777, 0o600)
                self.assertEqual((profile / "station.sqlite3").stat().st_mode & 0o777, 0o600)
            store.outbox.configure(SETTINGS)
            self.assertNotIn(SECRET, "\n".join(store.connection.iterdump()))
            maintenance.backup_data(data, backup)
        self.assertFalse(any(path.name.endswith(".secret") for path in backup.rglob("*")))
        self.assertEqual(credential.read(), SECRET)


class GraphTransportTest(unittest.TestCase):
    def setUp(self):
        completed = int(datetime(2026, 12, 18, 20, 35, tzinfo=timezone.utc).timestamp())
        self.item = Delivery("job-123", ADDRESS, "Model & cover.stl", "Polar2", completed, 1, False)
        self.session = Mock()
        self.token = Mock(status_code=200)
        self.token.json.return_value = {"access_token": "opaque-mock"}

    @contextmanager
    def responses(self, *items):
        self.session.post.side_effect = items
        with patch("polarprintstation.mail_transport.requests.Session") as session:
            session.return_value.__enter__.return_value = self.session
            yield

    def test_single_recipient_multipart_and_central_timezone(self):
        with self.responses(self.token, Mock(status_code=202)):
            GraphTransport().send(self.item, SETTINGS, SECRET)
        sent = self.session.post.call_args
        message = BytesParser(policy=policy.default).parsebytes(b64decode(sent.kwargs["data"]))
        self.assertEqual([address.addr_spec for address in message["To"].addresses], [ADDRESS])
        self.assertEqual(message["From"].addresses[0].display_name, SETTINGS.display_name)
        self.assertEqual(message["Subject"], "Your 3D print is ready for pickup!")
        self.assertIn("at 2:35 PM CST", message.get_body(preferencelist=("plain",)).get_content())
        self.assertIn("Model &amp; cover.stl", message.get_body(preferencelist=("html",)).get_content())
        summer = datetime(2026, 7, 1, 19, tzinfo=timezone.utc).timestamp()
        self.assertIn("at 2:00 PM CDT", central_time(summer))
        self.assertNotIn(self.item.filename, make_message(replace(self.item, test=True), SETTINGS).as_string())
        self.assertFalse(sent.kwargs["allow_redirects"])

    def test_auth_network_throttle_and_uncertain_results(self):
        for responses, state, delay in (
                ((Mock(status_code=401),), "Failed", 0),
                ((requests.ConnectionError("fixture could include private data"),), "Pending", 0),
                ((self.token, Mock(status_code=403)), "Failed", 0),
                ((self.token, Mock(status_code=429, headers={"Retry-After": "75"})), "Pending", 75),
                ((self.token, requests.ConnectTimeout()), "Pending", 0),
                ((self.token, requests.ReadTimeout(ADDRESS)), "Uncertain", 0),
                ((self.token, Mock(status_code=503)), "Uncertain", 0)):
            with self.subTest(state=state, count=len(responses)), self.responses(*responses):
                with self.assertRaises(DeliveryError) as raised:
                    GraphTransport().send(self.item, SETTINGS, SECRET)
                self.assertEqual((raised.exception.state, raised.exception.delay), (state, delay))
                self.assertNotIn(ADDRESS, str(raised.exception))
                self.assertNotIn(SECRET, str(raised.exception))

    def test_deleted_job_is_not_submitted_after_token_acquisition(self):
        with self.responses(self.token):
            with self.assertRaises(DeliveryError) as raised:
                GraphTransport().send(self.item, SETTINGS, SECRET, canceled=lambda: True)
            self.assertEqual(raised.exception.state, "Dismissed")
        self.assertEqual(self.session.post.call_count, 1)


@unittest.skipUnless(find_spec("PyQt5"), "PyQt5 is required for the offscreen GUI test")
class EmailGuiTest(unittest.TestCase):
    def test_delivery_worker_is_separate_and_preserves_disabled_student_jobs(self):
        from polarprintstation.email_ui import MailDelivery

        with TemporaryDirectory() as directory, closing(Store(Path(directory) / "station.sqlite3")) as store:
            job = store.add_job("part.stl", "local.stl", "", "200 Center", email=ADDRESS)
            store.transition(job.id, "Queued", "Printing")
            store.transition(job.id, "Printing", "Completed", completion_printer="Polar1")
            done = Event()
            worker_threads = []
            def send(*args, **kwargs):
                worker_threads.append(get_ident())
                done.set()

            delivery = MailDelivery(store.outbox, Mock(), Mock(send=send))
            self.assertFalse(delivery.poll())
            self.assertEqual(store.outbox.job_states()[job.id], "Pending")
            store.outbox.queue_test("operator@example.invalid")
            self.assertTrue(delivery.poll())
            self.assertTrue(done.wait(2))
            delivery.active[1].result(timeout=2)
            delivery.poll()
            self.assertNotEqual(worker_threads, [get_ident()])
            self.assertEqual(next(row for row in store.outbox.history() if row["filename"] is None)["state"],
                             "Accepted")
            self.assertEqual(store.outbox.job_states()[job.id], "Pending")

    def test_compact_opt_in_and_maintenance_authorization(self):
        from PyQt5.QtCore import QLockFile, QPoint
        from PyQt5.QtGui import QFont, QFontDatabase
        from PyQt5.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox, QPushButton, QScrollArea, QTabWidget
        from polarprintstation.app import Window
        from polarprintstation.email_ui import EmailSettingsDialog
        from polarprintstation.maintenance_password import MASTER_PASSWORD, PASSWORD_FLAG, encode_password
        from polarprintstation.mesh import Mesh
        from polarprintstation.widgets import STYLE

        application = QApplication.instance() or QApplication([])
        self.addCleanup(application.setStyleSheet, application.styleSheet())
        self.addCleanup(application.setFont, application.font())
        if os.name == "nt" and not QFontDatabase().families():
            identifier = QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts/segoeui.ttf"))
            if identifier >= 0:
                self.addCleanup(QFontDatabase.removeApplicationFont, identifier)
            application.setFont(QFont("Segoe UI"))
        application.setStyle("Fusion")
        application.setStyleSheet(STYLE)
        with TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            path = Path(directory)
            lock = QLockFile(str(path / "test.lock"))
            self.assertTrue(lock.tryLock(0))
            window = Window(path, IPv4Network("192.168.10.0/24"), False, lock)
            window.email_timer.stop()
            window.resize(1008, 700)
            window.show()
            try:
                opened = []
                def inspect_console(dialog):
                    opened.append(True)
                    dialog.show()
                    application.processEvents()
                    self.assertLessEqual(dialog.width(), window.width())
                    self.assertLessEqual(dialog.height(), window.height())
                    scroll = dialog.findChild(QScrollArea)
                    save = next(control for control in scroll.findChildren(QPushButton)
                                if control.text() == "Save email settings")
                    scroll.ensureWidgetVisible(save)
                    self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                    self.assertTrue(scroll.viewport().rect().contains(save.mapTo(scroll.viewport(), QPoint())))
                    dialog.findChild(QTabWidget).setCurrentIndex(1)
                    application.processEvents()
                    test = next(control for control in dialog.findChildren(QPushButton)
                                if control.text() == "Send Test Email")
                    self.assertTrue(test.isVisible())
                    self.assertTrue(dialog.rect().contains(test.mapTo(dialog, QPoint())))
                    return QDialog.Rejected

                with patch.object(EmailSettingsDialog, "exec_", inspect_console):
                    window._email_settings()
                    self.assertEqual(opened, [])
                    self.assertTrue(window.email_settings.isHidden())
                    window.store.set_flag(PASSWORD_FLAG, encode_password("fixture maintenance password"))
                    window.email_admin.save(encode_password("fixture email password"))
                    with patch.object(QInputDialog, "getText", return_value=(MASTER_PASSWORD, True)):
                        window.mode.click()
                        with patch.object(QMessageBox, "warning"):
                            window.email_settings.click()
                    self.assertEqual(opened, [])
                    with patch.object(QInputDialog, "getText", return_value=("fixture email password", True)):
                        window._email_settings()
                    self.assertEqual(opened, [True])
                self.assertTrue(window.email_settings.isVisible())
                self.assertTrue(window.rail.rect().contains(window.email_settings.mapTo(window.rail, QPoint())))
                window.store.outbox.configure(SETTINGS)
                window._show(1)
                application.processEvents()
                opt_in = window.prep.email
                self.assertFalse(opt_in.isHidden())
                self.assertIsNone(opt_in.recipient())
                opt_in.opt_in.click()
                self.assertFalse(opt_in.address.isHidden())
                opt_in.address.setText("bad value")
                window.prep.model = Mesh((((0, 0, 0), (1, 0, 0), (0, 1, 0)),))
                window.prep.stem = "part"
                window.prep.profile.addItem("200 Center")
                window.prep.stage_model()
                self.assertEqual(window.store.jobs(), [])
                opt_in.address.setText(ADDRESS)
                self.assertEqual(opt_in.recipient(), ADDRESS)
                with patch.object(window.prep, "background", side_effect=lambda work, complete, _: complete(work())):
                    window.prep.stage_model()
                window._render()
                self.assertEqual(window.table.item(0, 6).text(), "Email requested")
                self.assertNotIn(ADDRESS, window.table.item(0, 6).toolTip())
                self.assertEqual(opt_in.address.text(), "")
            finally:
                window.close()
                lock.unlock()
                application.processEvents()
